from flask import Blueprint, flash, redirect, render_template, request, url_for
from datetime import date
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app.models import UserRole
from app.models.exam import ExamModel, exam_slot, session_code
from app.models.exam_group import ExamGroup, ExamGroupModel
from app.models.exam_audit import log_action
from app.models.user import UserModel
from app.permissions.pages import permission_required
from app.utils.email import _send
from app.utils.push import send_to_user
from app.utils.security import current_user

exam_cell_bp = Blueprint('exam_cell', __name__, url_prefix='/exam-cell')


def _group_locked(group):
    """A group is locked once every exam in it is finalized."""
    exams = group.exams()
    return bool(exams) and all(e.status == 'finalized' for e in exams)


def _exam_form_context():
    from app.models.firestore import store
    seen = {}
    for row in store.documents('section_courses'):
        code = (row.get('course_code') or '').strip()
        name = (row.get('course_name') or '').strip()
        if name and code and code not in seen:
            seen[code] = name
    subjects = [{'code': c, 'name': n} for c, n in sorted(seen.items(), key=lambda x: x[1])]

    term = store.get('settings', 'current_term') or {}
    academic_year = term.get('academic_year') or ''
    semester = term.get('semester') or ''
    if not academic_year:
        years = [r.get('academic_year') for r in store.documents('class_groups')
                 if r.get('academic_year')]
        academic_year = max(years) if years else ''
    return subjects, academic_year, semester


def _group_form_context():
    """Shared context for the create-group dialog on the dashboard and exams page."""
    subjects, academic_year, semester = _exam_form_context()
    from app.models.exam_bhavan import BhavanModel
    from app.models.exam_room import RoomModel
    BhavanModel.ensure_defaults()
    room_list = RoomModel.list_all()
    grid = []
    for bhavan in BhavanModel.list_all(active_only=True):
        floors = []
        for floor in range(1, bhavan.floors + 1):
            rooms = [r for r in room_list
                     if r.is_active and r.building_code == bhavan.code and r.floor == floor]
            floors.append({'number': floor, 'rooms': rooms})
        grid.append({'bhavan': bhavan, 'floors': floors})
    return {
        'subjects': subjects,
        'academic_year': academic_year,
        'semester': semester,
        'rooms': [r for r in room_list if r.is_active],
        'grid': grid,
    }


@exam_cell_bp.route('/')
@permission_required('exam_cell.dashboard')
def dashboard():
    from app.models.exam_room import RoomModel
    ExamGroupModel.ensure_legacy()
    all_exams = ExamModel.list_all()
    q = (request.args.get('q') or '').strip().lower()
    status_filter = request.args.get('status') or 'all'
    exams = all_exams
    if q:
        exams = [e for e in exams
                 if q in (e.name or '').lower() or q in (e.subject or '').lower()]
    if status_filter != 'all':
        exams = [e for e in exams if e.status == status_filter]
    today = date.today().isoformat()
    rooms = RoomModel.list_all()
    assigned = set()
    duties = 0
    for group in ExamGroupModel.list_all():
        for slot_rooms in (group.assignments or {}).values():
            for ids in (slot_rooms or {}).values():
                for fid in ids or []:
                    assigned.add(fid)
                    duties += 1
    stats = {
        'total': len(all_exams),
        'draft': sum(1 for e in all_exams if e.status == 'draft'),
        'finalized': sum(1 for e in all_exams if e.status == 'finalized'),
        'today': sum(1 for e in all_exams if str(e.exam_date) == today),
        'rooms': sum(1 for r in rooms if r.is_available),
        'faculty': len(assigned),
        'duties': duties,
        'students': len(UserModel.get_students()),
    }
    todays = [e for e in all_exams if str(e.exam_date) == today]
    form_ctx = _group_form_context()
    return render_template('exam_cell/dashboard.html', exams=exams, stats=stats,
                           todays=todays, q=q, status_filter=status_filter,
                           **form_ctx)


@exam_cell_bp.route('/exams/create', methods=['GET', 'POST'])
@permission_required('exam_cell.create_group')
def create_group():
    if request.method == 'GET':
        return render_template('exam_cell/create_group.html', **_group_form_context())
    from app.models.exam_room import RoomModel
    name = (request.form.get('name') or '').strip()
    exam_type = (request.form.get('exam_type') or 'Internal').strip()
    semester = (request.form.get('semester') or '').strip()
    academic_year = (request.form.get('academic_year') or '').strip()

    room_ids = []
    for rid in request.form.getlist('room_ids'):
        room = RoomModel.find(rid)
        if room and room.is_active:
            room_ids.append(room.name)

    subjects = request.form.getlist('subject')
    days = request.form.getlist('exam_date')
    starts = request.form.getlist('start_time')
    ends = request.form.getlist('end_time')
    rows = []
    for i, subject in enumerate(subjects):
        subject = (subject or '').strip()
        day = (days[i] if i < len(days) else '').strip()
        start = (starts[i] if i < len(starts) else '').strip()
        end = (ends[i] if i < len(ends) else '').strip()
        if not subject or not day or not start or not end:
            continue
        rows.append((subject, day, start, end))

    if not name or not rows or not room_ids:
        flash('Group name, at least one subject with date and time, and rooms are required.', 'danger')
        return redirect(url_for('exam_cell.create_group'))

    seen = set()
    for subject, day, start, end in rows:
        session = 'FN' if start < '12:00' else 'AN'
        key = (subject.lower(), day, session)
        if key in seen:
            flash(f'{subject} already appears twice in this group for {day} {session}.', 'danger')
            return redirect(url_for('exam_cell.create_group'))
        seen.add(key)

    group_id = ExamGroupModel.create(name, exam_type, semester, academic_year,
                                     room_ids, created_by=current_user().id)
    for subject, day, start, end in rows:
        session = 'FN' if start < '12:00' else 'AN'
        ExamModel.create(subject, exam_type, day, session, semester, academic_year,
                         name=name, group_id=group_id,
                         start_time=start, end_time=end)
    flash(f'Exam group "{name}" created with {len(rows)} subject(s). Select invigilators next.', 'success')
    log_action(current_user(), 'create_group', group_id, name)
    return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))


@exam_cell_bp.route('/exams/<int:exam_id>')
@permission_required('exam_cell.dashboard')
def exam_detail(exam_id):
    exam = ExamModel.find_by_id(exam_id)
    if not exam:
        flash('Exam not found.', 'danger')
        return redirect(url_for('exam_cell.dashboard'))
    lecturers = UserModel.get_lecturers()
    ranges = ExamModel.room_ranges(exam)
    from app.models.exam_audit import list_for_exam
    from app.models.exam_room import RoomModel
    from app.models.exam_bhavan import BhavanModel
    BhavanModel.ensure_defaults()
    room_list = RoomModel.list_all()
    grid = []
    for bhavan in BhavanModel.list_all(active_only=True):
        floors = []
        for floor in range(1, bhavan.floors + 1):
            rooms = [r for r in room_list
                     if r.is_active and r.building_code == bhavan.code and r.floor == floor]
            floors.append({'number': floor, 'rooms': rooms})
        grid.append({'bhavan': bhavan, 'floors': floors})
    group = ExamGroupModel.find(exam.group_id) if exam.group_id else None
    group_duty = {}
    if group:
        for room, ids in ((group.assignments or {}).get(exam_slot(exam)) or {}).items():
            group_duty[room] = [u.name for u in
                                (UserModel.find_by_id(fid) for fid in ids) if u]
    return render_template('exam_cell/exam_detail.html', exam=exam,
                           group=group, group_duty=group_duty,
                           ranges=ranges, lecturers=lecturers,
                           rooms=room_list, grid=grid,
                           used_faculty=set(exam.invigilators.values()),
                           audit=list_for_exam(exam_id))


@exam_cell_bp.route('/exams/<int:exam_id>/allocate', methods=['POST'])
@permission_required('exam_cell.create_exam')
def allocate(exam_id):
    exam = ExamModel.find_by_id(exam_id)
    if not exam:
        return redirect(url_for('exam_cell.dashboard'))
    if exam.status == 'finalized':
        flash('This exam is finalized. Allocation is locked.', 'warning')
        return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))
    specs = []
    group = ExamGroupModel.find(exam.group_id) if exam.group_id else None
    if group and group.room_ids:
        from app.models.exam_room import RoomModel
        by_name = {r.name: r for r in RoomModel.list_all()}
        for name in group.room_ids:
            room = by_name.get(name)
            if room:
                specs.append({'name': room.name, 'capacity': room.capacity})
    else:
        room_ids = request.form.getlist('room_ids')
        if room_ids:
            from app.models.exam_room import RoomModel
            for rid in room_ids:
                room = RoomModel.find(rid)
                if room and room.is_active:
                    specs.append({'name': room.name, 'capacity': room.capacity})
        else:
            for line in (request.form.get('rooms') or '').splitlines():
                if ',' not in line:
                    continue
                name, cap = line.split(',', 1)
                if name.strip() and cap.strip().isdigit() and int(cap) > 0:
                    specs.append({'name': name.strip(), 'capacity': int(cap)})
    if not specs:
        flash('Select at least one room.', 'danger')
        return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))
    ExamModel.allocate(exam, specs)
    total_capacity = sum(s['capacity'] for s in specs)
    unallocated = max(0, len(UserModel.get_students()) - total_capacity)
    if unallocated:
        flash(f'Allocated {total_capacity} students. {unallocated} students could not fit in the selected rooms.', 'warning')
    else:
        flash('Students allocated by roll order.', 'success')
    log_action(current_user(), 'allocate', exam_id, str(len(specs)) + ' rooms')
    return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))


@exam_cell_bp.route('/exams/<int:exam_id>/invigilator', methods=['POST'])
@permission_required('exam_cell.assign_invigilator')
def assign_invigilator(exam_id):
    exam = ExamModel.find_by_id(exam_id)
    if not exam:
        return redirect(url_for('exam_cell.dashboard'))
    room = request.form.get('room', '')
    faculty_id = request.form.get('faculty_id', '')
    if room and faculty_id.isdigit():
        fid = int(faculty_id)
        for other in ExamModel.list_all():
            if other.id == exam.id:
                continue
            if (other.exam_date == exam.exam_date
                    and other.session == exam.session
                    and fid in other.invigilators.values()):
                flash('That faculty is already invigilating this session.', 'danger')
                return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))
        exam.invigilators[room] = fid
        ExamModel.save(exam)
        faculty = UserModel.find_by_id(fid)
        if faculty:
            subject = f'Invigilation Duty - {exam.name or exam.subject}'
            body = (f'Hello {faculty.name},\n\nYou are assigned as invigilator.\n\n'
                    f'Exam: {exam.name or exam.subject}\nSubject: {exam.subject}\n'
                    f'Date: {exam.exam_date}\nSession: {exam.session}\nRoom: {room}\n\n--\nExam Cell')
            _send(subject, [faculty.email] if faculty.email else [], body)
            send_to_user(faculty.id, subject,
                         f'{exam.subject} at {exam.exam_date}, {exam.session}, room {room}',
                         '/faculty/invigilation')
        flash('Invigilator assigned and notified.', 'success')
        log_action(current_user(), 'assign', exam_id, f'{room}:{fid}')
    return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))


@exam_cell_bp.route('/exams/<int:exam_id>/finalize', methods=['POST'])
@permission_required('exam_cell.finalize_exam')
def finalize(exam_id):
    exam = ExamModel.find_by_id(exam_id)
    if not exam:
        return redirect(url_for('exam_cell.dashboard'))
    missing = [r['name'] for r in exam.rooms if not exam.invigilators.get(r['name'])]
    if missing:
        flash('Assign an invigilator for: ' + ', '.join(missing), 'danger')
        return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))
    sent = 0
    for room, faculty_id in exam.invigilators.items():
        faculty = UserModel.find_by_id(faculty_id)
        if not faculty:
            continue
        subject = f'Invigilation Duty - {exam.subject}'
        body = (f'Hello {faculty.name},\n\n'
                f'You are assigned as invigilator.\n\n'
                f'Subject: {exam.subject}\nDate: {exam.exam_date}\n'
                f'Session: {exam.session}\nRoom: {room}\n\n'
                f'--\nExam Cell')
        if _send(subject, [faculty.email], body):
            sent += 1
        send_to_user(faculty.id, subject,
                     f'{exam.subject} at {exam.exam_date}, {exam.session}, room {room}')
    exam.status = 'finalized'
    exam.email_log.append({'sent': sent})
    ExamModel.save(exam)
    student_pushes = 0
    for alloc in exam.allocations:
        student_pushes += send_to_user(
            alloc.get('student_id'), f'{exam.name or exam.subject} scheduled',
            f'{exam.exam_date}, {exam.session}, room {alloc.get("room")}, seat {alloc.get("seat")}',
            '/exams')
    flash(f'Exam finalized. {sent} faculty email(s), {student_pushes} student push(es).', 'success')
    log_action(current_user(), 'finalize', exam_id, f'{sent} emails')
    return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))

@exam_cell_bp.route('/exams/<int:exam_id>/seating.xlsx')
@permission_required('exam_cell.exam_detail')
def seating_export(exam_id):
    exam = ExamModel.find_by_id(exam_id)
    if not exam:
        return redirect(url_for('exam_cell.dashboard'))
    wb = Workbook()
    ws = wb.active
    ws.title = 'Seating'
    thin = Side(style='thin', color='000000')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill('solid', fgColor='1F4E79')
    head_font = Font(name='Times New Roman', bold=True, color='FFFFFF')
    ws.merge_cells('A1:E1')
    ws['A1'] = 'ADITYA UNIVERSITY'
    ws['A1'].font = Font(name='Times New Roman', bold=True, size=14)
    ws['A1'].alignment = Alignment(horizontal='center')
    ws.merge_cells('A2:E2')
    ws['A2'] = f'{exam.subject} - {exam.exam_type} - {exam.exam_date} - {exam.session}'
    ws['A2'].font = Font(name='Times New Roman', bold=True, size=11)
    ws['A2'].alignment = Alignment(horizontal='center')
    headers = ['S.No', 'Roll Numbers From', 'Roll Numbers To', 'Room No', 'Total']
    for col, h in enumerate(headers, 1):
        c = ws.cell(row=4, column=col, value=h)
        c.font = head_font
        c.fill = head_fill
        c.border = border
        c.alignment = Alignment(horizontal='center', vertical='center')
    for i, r in enumerate(ExamModel.room_ranges(exam), 1):
        row = 4 + i
        vals = [i, r['from'], r['to'], r['room'], r['total']]
        for col, v in enumerate(vals, 1):
            c = ws.cell(row=row, column=col, value=v)
            c.font = Font(name='Times New Roman', size=11)
            c.border = border
            c.alignment = Alignment(horizontal='center' if col != 2 else 'left')
    widths = [6, 22, 22, 14, 8]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w
    out = BytesIO()
    wb.save(out)
    out.seek(0)
    from flask import send_file
    return send_file(out, as_attachment=True,
                     download_name=f'seating-{exam.id}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

@exam_cell_bp.route('/rooms', methods=['GET', 'POST'])
@permission_required('exam_cell.rooms')
def rooms():
    from app.models.exam_room import RoomModel
    from app.models.exam_bhavan import BhavanModel
    BhavanModel.ensure_defaults()
    if request.method == 'POST':
        action = request.form.get('action', 'create')
        try:
            if action == 'create':
                RoomModel.create_from_parts(request.form.get('building_code'),
                                            request.form.get('floor'),
                                            request.form.get('room_number'),
                                            request.form.get('capacity'))
                flash('Room added.', 'success')
            elif action == 'update':
                RoomModel.update(request.form.get('room_id'), request.form.get('name'),
                                 request.form.get('capacity'),
                                 request.form.get('is_active') == 'on')
                flash('Room updated.', 'success')
            elif action == 'delete':
                RoomModel.delete(request.form.get('room_id'))
                flash('Room deleted.', 'success')
            elif action == 'toggle':
                RoomModel.toggle(request.form.get('room_id'))
                flash('Room availability changed.', 'success')
        except ValueError as exc:
            flash(str(exc), 'danger')
        return redirect(url_for('exam_cell.rooms'))
    q = (request.args.get('q') or '').strip().lower()
    bhavan_filter = (request.args.get('bhavan') or '').strip().upper()
    status_filter = request.args.get('status') or 'all'
    rows = RoomModel.list_all()
    if q:
        rows = [r for r in rows
                if q in r.name.lower() or q in r.building_name.lower()]
    if bhavan_filter:
        rows = [r for r in rows if r.building_code == bhavan_filter]
    if status_filter == 'active':
        rows = [r for r in rows if r.is_available]
    elif status_filter == 'off':
        rows = [r for r in rows if not r.is_available]
    return render_template('exam_cell/rooms.html', rooms=rows,
                           bhavans=BhavanModel.list_all(active_only=True),
                           all_bhavans=BhavanModel.list_all(),
                           q=q, bhavan_filter=bhavan_filter,
                           status_filter=status_filter)


@exam_cell_bp.route('/faculty')
@permission_required('exam_cell.faculty')
def faculty_directory():
    q = (request.args.get('q') or '').strip().lower()
    only_assigned = request.args.get('assigned', '1') == '1'
    duties = {}
    for exam in ExamModel.list_all():
        for room, fid in (exam.invigilators or {}).items():
            duties.setdefault(fid, []).append({'exam': exam, 'room': room})
    people = []
    for user in UserModel.get_lecturers():
        count = len(duties.get(user.id, []))
        haystack = ' '.join(filter(None, [user.name, user.email,
                                          user.employee_code, user.phone])).lower()
        if q and q not in haystack:
            continue
        if only_assigned and not count:
            continue
        people.append({'user': user, 'duties': count})
    people.sort(key=lambda p: (-p['duties'], p['user'].name or ''))
    return render_template('exam_cell/faculty.html', people=people, q=q,
                           only_assigned=only_assigned)

@exam_cell_bp.route('/exams')
@permission_required('exam_cell.exams')
def exams():
    ExamGroupModel.ensure_legacy()
    q = (request.args.get('q') or '').strip().lower()
    type_filter = request.args.get('type') or 'all'
    rows = []
    for group in ExamGroupModel.list_all():
        group_exams = group.exams()
        subjects = [e.subject for e in group_exams]
        haystack = ' '.join([group.name] + subjects).lower()
        if q and q not in haystack:
            continue
        if type_filter != 'all' and (group.exam_type or '') != type_filter:
            continue
        rows.append({
            'group': group,
            'exams': group_exams,
            'subjects': subjects,
            'slots': group.slots(),
            'dates': sorted({s.split('|')[0] for s in group.slots()}),
            'rooms': len(group.room_ids),
            'faculty': len(group.duty or {}),
            'assigned': sum(len(ids or []) for slot_rooms in (group.assignments or {}).values()
                            for ids in (slot_rooms or {}).values()),
        })
    form_ctx = _group_form_context()
    return render_template('exam_cell/exams.html', rows=rows, q=q,
                           type_filter=type_filter, **form_ctx)


@exam_cell_bp.route('/invigilation')
@permission_required('exam_cell.invigilation')
def invigilation():
    ExamGroupModel.ensure_legacy()
    q = (request.args.get('q') or '').strip().lower()
    rows = []
    for group in ExamGroupModel.list_all():
        group_exams = group.exams()
        if q and q not in ' '.join([group.name] + [e.subject for e in group_exams]).lower():
            continue
        slots = group.slots()
        required = sum(group.required(slot, room)
                       for slot in slots for room in group.room_ids)
        filled = sum(len(ids or []) for slot_rooms in (group.assignments or {}).values()
                     for ids in (slot_rooms or {}).values())
        rows.append({
            'group': group,
            'exams': group_exams,
            'subjects': len(group_exams),
            'days': len({s.split('|')[0] for s in slots}),
            'sessions': len(slots),
            'rooms': len(group.room_ids),
            'faculty': len(group.duty or {}),
            'required': required,
            'filled': filled,
        })
    stats = {
        'groups': len(rows),
        'exams': sum(r['subjects'] for r in rows),
        'rooms': sum(r['rooms'] for r in rows),
        'faculty': sum(r['faculty'] for r in rows),
        'required': sum(r['required'] for r in rows),
        'filled': sum(r['filled'] for r in rows),
    }
    return render_template('exam_cell/invigilation.html', rows=rows, stats=stats, q=q)


@exam_cell_bp.route('/invigilation/<int:group_id>')
@permission_required('exam_cell.invigilation_detail')
def invigilation_detail(group_id):
    group = ExamGroupModel.find(group_id)
    if not group:
        flash('Exam group not found.', 'danger')
        return redirect(url_for('exam_cell.invigilation'))
    from app.models.exam_room import RoomModel
    rooms_by_name = {r.name: r for r in RoomModel.list_all()}
    slots = group.slots()
    exams = group.exams()
    faculty_rows = []
    for key in sorted((group.duty or {}).keys(), key=lambda k: int(k) if str(k).isdigit() else 0):
        try:
            person = UserModel.find_by_id(int(key))
        except (TypeError, ValueError):
            person = None
        if not person:
            continue
        faculty_rows.append({
            'user': person,
            'slots': set(group.faculty_slots(key)),
        })
    available = ExamGroupModel.available(group, UserModel.get_lecturers())
    duty_rows = []
    for slot in slots:
        room_rows = []
        for name in group.room_ids:
            room = rooms_by_name.get(name)
            assigned = [UserModel.find_by_id(fid) for fid in group.assigned(slot, name)]
            room_rows.append({
                'name': name,
                'capacity': room.capacity if room else 0,
                'students': group.students_in(slot, name),
                'required': group.required(slot, name),
                'assigned': [u for u in assigned if u],
            })
        duty_rows.append({'slot': slot, 'rooms': room_rows})
    required_total = sum(group.required(s, r) for s in slots for r in group.room_ids)
    filled_total = sum(len(group.assigned(s, r)) for s in slots for r in group.room_ids)
    stats = {
        'subjects': len(exams),
        'days': len({s.split('|')[0] for s in slots}),
        'sessions': len(slots),
        'rooms': len(group.room_ids),
        'faculty': len(faculty_rows),
        'required': required_total,
        'filled': filled_total,
    }
    room_choices = RoomModel.list_all()
    return render_template('exam_cell/invigilation_detail.html', group=group,
                           exams=exams, slots=slots, faculty_rows=faculty_rows,
                           available=available, duty_rows=duty_rows, stats=stats,
                           rooms=room_choices, rooms_by_name=rooms_by_name,
                           locked=_group_locked(group))


@exam_cell_bp.route('/invigilation/<int:group_id>/faculty', methods=['POST'])
@permission_required('exam_cell.group_faculty')
def group_faculty(group_id):
    group = ExamGroupModel.find(group_id)
    if not group:
        flash('Exam group not found.', 'danger')
        return redirect(url_for('exam_cell.invigilation'))
    if _group_locked(group):
        flash('This group is finalized. Its invigilation is locked.', 'warning')
        return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))
    action = request.form.get('action', 'add')
    if action == 'remove':
        key = (request.form.get('faculty_id') or '').strip()
        group.duty.pop(key, None)
        for slot_rooms in (group.assignments or {}).values():
            for room, ids in list((slot_rooms or {}).items()):
                slot_rooms[room] = [fid for fid in (ids or []) if str(fid) != key]
        ExamGroupModel.save(group)
        flash('Faculty removed from the invigilation pool.', 'success')
    else:
        added = 0
        for key in request.form.getlist('faculty_ids'):
            key = (key or '').strip()
            if key.isdigit() and key not in (group.duty or {}):
                group.duty[key] = []
                added += 1
        ExamGroupModel.save(group)
        flash(f'{added} faculty added. Tick their sessions below.', 'success' if added else 'info')
    return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))


@exam_cell_bp.route('/invigilation/<int:group_id>/duty', methods=['POST'])
@permission_required('exam_cell.group_duty')
def group_duty(group_id):
    group = ExamGroupModel.find(group_id)
    if not group:
        flash('Exam group not found.', 'danger')
        return redirect(url_for('exam_cell.invigilation'))
    if _group_locked(group):
        flash('This group is finalized. Its invigilation is locked.', 'warning')
        return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))
    valid = set(group.slots())
    new_duty = {}
    clashes = []
    for key in list((group.duty or {}).keys()):
        marked = [s for s in request.form.getlist(f'duty_{key}') if s in valid]
        try:
            fid = int(key)
        except (TypeError, ValueError):
            continue
        busy = ExamGroupModel.clashing_slots(group, fid, marked)
        if busy:
            person = UserModel.find_by_id(fid)
            clashes.append(f'{person.name if person else key} ({len(busy)} session(s))')
            marked = [s for s in marked if s not in busy]
        new_duty[key] = marked
    group.duty = new_duty
    for slot in list((group.assignments or {}).keys()):
        if not any(slot in marks for marks in new_duty.values()):
            group.assignments.pop(slot, None)
    ExamGroupModel.save(group)
    if clashes:
        flash('Already invigilating that session elsewhere: ' + ', '.join(clashes) + '.', 'warning')
    else:
        flash('Sessions saved.', 'success')
    return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))


@exam_cell_bp.route('/invigilation/<int:group_id>/assign', methods=['POST'])
@permission_required('exam_cell.group_assign')
def group_assign(group_id):
    group = ExamGroupModel.find(group_id)
    if not group:
        flash('Exam group not found.', 'danger')
        return redirect(url_for('exam_cell.invigilation'))
    if _group_locked(group):
        flash('This group is finalized. Its invigilation is locked.', 'warning')
        return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))
    warnings = ExamGroupModel.assign(group)
    ExamGroupModel.save(group)
    log_action(current_user(), 'assign_group', group_id, f'{len(warnings)} shortfall(s)')
    if warnings:
        flash('Rooms assigned with shortfalls: ' + '; '.join(warnings[:6]), 'warning')
    else:
        flash('Rooms assigned. No faculty repeats a room inside this group.', 'success')
    return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))


@exam_cell_bp.route('/invigilation/<int:group_id>/rooms', methods=['POST'])
@permission_required('exam_cell.group_rooms')
def group_rooms(group_id):
    group = ExamGroupModel.find(group_id)
    if not group:
        flash('Exam group not found.', 'danger')
        return redirect(url_for('exam_cell.invigilation'))
    if _group_locked(group):
        flash('This group is finalized. Its invigilation is locked.', 'warning')
        return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))
    from app.models.exam_room import RoomModel
    names = []
    for rid in request.form.getlist('room_ids'):
        room = RoomModel.find(rid)
        if room and room.is_active:
            names.append(room.name)
    if not names:
        flash('Keep at least one room in the group.', 'danger')
        return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))
    group.room_ids = names
    group.assignments = {}
    ExamGroupModel.save(group)
    flash('Group rooms updated. Assign rooms again.', 'success')
    return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))


@exam_cell_bp.route('/invigilation/<int:group_id>/finalize', methods=['POST'])
@permission_required('exam_cell.finalize_exam')
def finalize_group(group_id):
    group = ExamGroupModel.find(group_id)
    if not group:
        flash('Exam group not found.', 'danger')
        return redirect(url_for('exam_cell.invigilation'))
    if _group_locked(group):
        flash('This group is finalized. Its invigilation is locked.', 'warning')
        return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))
    missing = []
    for slot in group.slots():
        for room in group.room_ids:
            if len(group.assigned(slot, room)) < group.required(slot, room):
                missing.append(f'{ExamGroup.slot_label(slot)} {room}')
    if missing:
        flash('Assign invigilators for: ' + ', '.join(missing[:6])
              + (' and more.' if len(missing) > 6 else '.'), 'danger')
        return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))

    duties = {}
    for slot, slot_rooms in (group.assignments or {}).items():
        for room, ids in (slot_rooms or {}).items():
            for fid in ids or []:
                duties.setdefault(fid, []).append((slot, room))
    sent = 0
    for fid, items in duties.items():
        person = UserModel.find_by_id(fid)
        if not person:
            continue
        lines = [f'{ExamGroup.slot_label(slot)} - room {room}' for slot, room in items]
        subject = f'Invigilation Duty - {group.name}'
        body = (f'Hello {person.name},\n\nYou are assigned for {group.name}.\n\n'
                + '\n'.join(lines)
                + '\n\n--\nExam Cell')
        if person.email and _send(subject, [person.email], body):
            sent += 1
        send_to_user(person.id, subject,
                     f'{len(items)} session(s) for {group.name}', '/faculty/invigilation')

    student_pushes = 0
    for exam in group.exams():
        exam.status = 'finalized'
        exam.email_log.append({'sent': sent})
        ExamModel.save(exam)
        for alloc in exam.allocations:
            student_pushes += send_to_user(
                alloc.get('student_id'), f'{exam.subject} scheduled',
                f'{exam.exam_date}, {exam.session}, room {alloc.get("room")}, seat {alloc.get("seat")}',
                '/exams')
    flash(f'Group finalized. {sent} faculty email(s), {student_pushes} student push(es).', 'success')
    log_action(current_user(), 'finalize_group', group_id, f'{sent} emails')
    return redirect(url_for('exam_cell.invigilation_detail', group_id=group_id))


@exam_cell_bp.route('/invigilation/<int:group_id>/delete', methods=['POST'])
@permission_required('exam_cell.group_delete')
def group_delete(group_id):
    group = ExamGroupModel.find(group_id)
    if group:
        ExamGroupModel.delete(group)
        flash('Exam group and its exams deleted.', 'success')
    return redirect(url_for('exam_cell.invigilation'))


@exam_cell_bp.route('/bhavans', methods=['GET', 'POST'])
@permission_required('exam_cell.bhavans')
def bhavans():
    from app.models.exam_bhavan import BhavanModel
    BhavanModel.ensure_defaults()
    if request.method == 'POST':
        action = request.form.get('action', 'create')
        try:
            if action == 'create':
                BhavanModel.create(request.form.get('name'), request.form.get('code'),
                                   request.form.get('floors'))
                flash('Bhavan added.', 'success')
            elif action == 'update':
                BhavanModel.update(request.form.get('bhavan_id'), request.form.get('name'),
                                   request.form.get('code'), request.form.get('floors'),
                                   request.form.get('is_active') == 'on')
                flash('Bhavan updated.', 'success')
            elif action == 'toggle':
                BhavanModel.toggle(request.form.get('bhavan_id'))
                flash('Bhavan availability changed.', 'success')
            elif action == 'delete':
                BhavanModel.delete(request.form.get('bhavan_id'))
                flash('Bhavan deleted.', 'success')
        except ValueError as exc:
            flash(str(exc), 'danger')
        return redirect(url_for('exam_cell.bhavans'))
    q = (request.args.get('q') or '').strip().lower()
    status_filter = request.args.get('status') or 'all'
    rows = BhavanModel.list_all()
    if q:
        rows = [b for b in rows if q in b.name.lower() or q in b.code.lower()]
    if status_filter == 'active':
        rows = [b for b in rows if b.is_active]
    elif status_filter == 'off':
        rows = [b for b in rows if not b.is_active]
    return render_template('exam_cell/bhavans.html', bhavans=rows,
                           q=q, status_filter=status_filter)


@exam_cell_bp.route('/notifications/<notification_id>/delete', methods=['POST'])
@permission_required('exam_cell.delete_notification')
def delete_notification(notification_id):
    from app.models.firestore import store
    store.delete('exam_notifications', notification_id)
    flash('Notification removed from history.', 'success')
    return redirect(url_for('exam_cell.notifications'))


@exam_cell_bp.route('/notifications', methods=['GET', 'POST'])
@permission_required('exam_cell.notifications')
def notifications():
    from app.models.exam_room import RoomModel
    from app.utils.push import send_to_user
    from app.utils.email import _send
    exams_list = ExamModel.list_all()
    today = date.today().isoformat()
    sent = None
    from app.models.firestore import store
    history = list(store.documents('exam_notifications'))
    qh = (request.args.get('hq') or '').strip().lower()
    audience_filter = request.args.get('audience_filter') or 'all'
    if qh:
        history = [h for h in history if qh in (h.get('title') or '').lower()
                   or qh in (h.get('body') or '').lower()]
    if audience_filter != 'all':
        history = [h for h in history if h.get('audience') == audience_filter]
    history.sort(key=lambda h: str(h.get('created_at') or h.get('id') or ''), reverse=True)
    if request.method == 'POST':
        title = (request.form.get('title') or '').strip()
        body = (request.form.get('body') or '').strip()
        audience = request.form.get('audience') or 'all_students'
        room = request.form.get('room') or ''
        exam_id = request.form.get('exam_id') or ''
        also_email = request.form.get('email') == 'on'
        if not title or not body:
            flash('Title and message are required.', 'danger')
            return redirect(url_for('exam_cell.notifications'))

        recipients = {}
        if audience == 'all_students':
            for u in UserModel.get_students():
                recipients[u.id] = u
        elif audience == 'all_faculty':
            for u in UserModel.get_lecturers():
                recipients[u.id] = u
        elif audience == 'assigned':
            ids = {fid for e in exams_list for fid in (e.invigilators or {}).values()}
            for u in UserModel.get_lecturers():
                if u.id in ids:
                    recipients[u.id] = u
        elif audience == 'today_students':
            today_exams = [e for e in exams_list if str(e.exam_date) == today]
            ids = {a.get('student_id') for e in today_exams for a in (e.allocations or [])}
            for u in UserModel.get_students():
                if u.id in ids:
                    recipients[u.id] = u
        elif audience == 'room_students':
            ids = {a.get('student_id') for e in exams_list for a in (e.allocations or [])
                   if a.get('room') == room}
            for u in UserModel.get_students():
                if u.id in ids:
                    recipients[u.id] = u
        elif audience == 'exam_students':
            match = next((e for e in exams_list if str(e.id) == str(exam_id)), None)
            ids = {a.get('student_id') for a in (match.allocations if match else [])}
            for u in UserModel.get_students():
                if u.id in ids:
                    recipients[u.id] = u
        elif audience == 'student':
            sid = request.form.get('student_id', '')
            u = UserModel.find_by_id(int(sid)) if sid.isdigit() else None
            if u:
                recipients[u.id] = u
        elif audience == 'faculty':
            fid = request.form.get('faculty_id', '')
            u = UserModel.find_by_id(int(fid)) if fid.isdigit() else None
            if u:
                recipients[u.id] = u

        if audience in ('student', 'faculty') and not recipients:
            flash('Choose a specific person before sending.', 'danger')
            return redirect(url_for('exam_cell.notifications'))

        pushed = 0
        emailed = 0
        for uid in recipients:
            pushed += send_to_user(uid, title, body, '/exams')
        if also_email:
            targets = [u.email for u in recipients.values() if u.email]
            if targets:
                emailed = len(targets) if _send(title, targets, body) else 0
        from app.models.firestore import store
        store.insert('exam_notifications', {
            'title': title, 'body': body, 'audience': audience,
            'room': room, 'exam_id': exam_id, 'recipients': len(recipients),
            'pushed': pushed, 'emailed': emailed,
            'sent_by': current_user().name if current_user() else '',
        })
        sent = {'recipients': len(recipients), 'pushed': pushed, 'emailed': emailed}
        flash(f'Notification sent to {len(recipients)} people.', 'success')
    return render_template('exam_cell/notifications.html', exams=exams_list,
                           rooms=RoomModel.list_all(), sent=sent,
                           students=UserModel.get_students(),
                           lecturers=UserModel.get_lecturers(),
                           history=history, hq=qh, audience_filter=audience_filter)
