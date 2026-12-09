import io
import mimetypes
import re

from contextlib import contextmanager
from datetime import date, datetime, timedelta

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from app.models import (
    ApprovalAction, LEAVE_TYPE_CHOICES, LeaveStatus, LeaveType, PermissionType,
    RequestStatus, UserRole,
)
from app.models.classes import (
    ClassModel, MemberModel, ProctorModel,
    KIND_CLASS, KIND_PROCTOR,
)
from app.models.certificate import (
    AUDIENCE_CLASS, AUDIENCE_CUSTOM, AUDIENCE_DEPARTMENT, AUDIENCE_PROCTOR,
    AUDIENCE_SECTION, BROAD_AUDIENCES, CertificateModel, SEMESTERS,
)
from app.models.classwork import (
    ClassworkModel, ObjectionModel, attach_classwork_context,
)
from app.models.leave import (
    AdjustmentModel, LeaveModel, LeaveSummary, TimetableModel,
)
from app.models.permission import (
    ApprovalModel, PermissionModel, ProofModel, attach_members,
    classify_route,
)
from app.models.user import UserModel
from app.permissions.leave_service import (
    LeaveError, MAX_LEAVE_DAYS,
    apply_leave_edit as apply_leave_edit_service,
    preview_leave_edit,
    # The four below are aliased because the route that calls each one has the
    # same name. Without the alias the name inside the view body resolved to the
    # view itself, not the imported service function, and every one of those
    # buttons raised TypeError and returned a 500. Only reachable by posting the
    # form, which is why the unit tests missed it and an HTTP walk caught it.
    cancel_leave as cancel_leave_service,
    candidate_periods_for,
    confirm_affected,
    create_leave,
    letter_context,
    mark_uncovered as mark_uncovered_service,
    request_substitution as request_substitution_service,
    respond_to_substitution,
    submit_to_hod,
    suggest_faculty,
    withdraw_substitution as withdraw_substitution_service,
)
from app.permissions.classwork_edit_service import (
    delete_classwork, update_classwork,
)
from app.permissions.classwork_service import (
    # Aliased for the same reason as the leave service above: the routes below
    # are called `create_classwork` and `respond_to_objection`, so importing
    # the service under its own name would rebind it to the view at import time.
    classwork_for_request,
    create_classwork as create_classwork_service,
    fast_reply_presets,
    importance_choices,
    respond_to_objection as respond_to_objection_service,
    timetable_options,
)
from app.permissions.pages import permission_required
from app.permissions.service import (
    ValidationError, act_on_request, parse_date, student_can_view,
)
from app.utils.changes import diff_fields, summarise
from app.utils.certificate_export import (
    build_certificate_units_workbook, build_certificate_workbook,
    build_overall_certificate_workbook,
)
from app.utils.files import UploadError, fetch_proof
from app.utils.qr import letter_qr
from app.utils.roster import RosterError, parse_roster
from app.utils.security import current_user, csrf_token


def _parse_date(value, default):
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return default


def annotate_routes(requests):
    """Stamp the review queue each request arrived through.

    New rows carry it; older rows are classified from the reason text, so the
    register reads the same value for both.
    """
    for record in requests:
        record.route_display = (
            getattr(record, 'route_category', None)
            or classify_route(getattr(record, 'reason', ''))
        )
    return requests


def annotate_events(requests):
    """Stamp the HOD-managed event each request names, if any.

    One read of the small events collection for the whole list, never one per
    row. A failure leaves every name unset rather than breaking the register:
    the event is context on the row, not the row itself.
    """
    from app.models.events import EventModel

    wanted = {getattr(record, 'event_id', None) for record in requests}
    wanted.discard(None)
    names = {}
    if wanted:
        try:
            for event in EventModel.list_all():
                if event.id in wanted:
                    names[event.id] = event.name
        except Exception:
            names = {}
    for record in requests:
        record.event_name = names.get(getattr(record, 'event_id', None))
    return requests


faculty_bp = Blueprint('faculty', __name__, url_prefix='/faculty')

APP_ROOT = 'https://cse-permission.adityauniversity.in'


@faculty_bp.route('/dashboard')
@permission_required('faculty.dashboard')
def dashboard():
    user = current_user()
    pending = PermissionModel.find_pending_for_faculty(user.id)
    attach_members(pending)
    annotate_routes(pending)

    # Why is each request here at all?
    #
    # Routing sends a request to the student's proctor, but only if the college
    # has actually loaded the proctor lists -- and when it has not, the request
    # falls through to the least-loaded lecturer in the department. From inside
    # the queue those two look identical: the same list, the same buttons. A
    # lecturer cannot tell which students are theirs to mentor and which landed
    # on them by arithmetic, and that difference decides whether they are the
    # right person to be answering.
    #
    # So each entry is tagged rather than filtered. Hiding the fallback requests
    # would be worse: an HOD who named a lecturer as the hackathon coordinator
    # would find that lecturer unable to see the hackathon requests.
    proctored = ProctorModel.student_ids_for_faculty(user.id)
    for record in pending:
        record.from_proctor_list = bool(proctored & set(record.members))
    proctor_queue = sum(1 for r in pending if r.from_proctor_list)

    # Their OWN decided requests, not the department's. This used to be
    # `find_all_for_hod(limit=50)`, which is every request in the department --
    # so every lecturer could read every other student's roll number, reason and
    # outcome on what is meant to be their own queue, while being unable to see
    # the requests they had personally signed.
    history = PermissionModel.find_touching_faculty(user.id, limit=50)
    annotate_routes(history)

    return render_template(
        'faculty/dashboard.html',
        user=user,
        pending=pending,
        recent=history,
        pending_count=len(pending),
        proctor_queue=proctor_queue,
    )


@faculty_bp.route('/requests/<int:request_id>')
@permission_required('faculty.request_detail')
def request_detail(request_id: int):
    user = current_user()
    record = PermissionModel.find_by_id(request_id)
    if record is None:
        abort(404)

    if user.is_lecturer and record.assigned_faculty_id != user.id:
        abort(403)

    # The group list on this page reads member_details; without it a group
    # renders as a solo request and the reviewer decides half-blind.
    attach_members([record])
    annotate_routes([record])
    annotate_events([record])
    student = UserModel.find_by_id(record.student_id)
    proofs = ProofModel.find_by_request(request_id)
    history = ApprovalModel.find_by_request(request_id)

    # What the section has scheduled across the dates this request covers, worst
    # first. This is the whole reason the module exists: the reviewer decides
    # with the classwork in front of them rather than from memory. Guarded
    # because a failure here must not hide the request itself -- losing the
    # ability to approve is worse than approving without the panel.
    try:
        scheduled = classwork_for_request(record)
    except Exception:
        current_app.logger.exception(
            'Classwork panel failed for request %s', request_id)
        scheduled = []

    objections = ObjectionModel.find_by_request(request_id)

    return render_template(
        'faculty/request_detail.html',
        user=user,
        request=record,
        student=student,
        proofs=proofs,
        history=history,
        classwork=scheduled,
        objections=objections,
        fast_replies=fast_reply_presets(),
    )


@faculty_bp.route('/requests/<int:request_id>/action', methods=['POST'])
@permission_required('faculty.action')
def action(request_id: int):
    """The lecturer's decision: grant it, forward it, or refuse it.

    Approving grants the permission outright -- the HOD never sees it. A
    lecturer who has verified the request but cannot permit it forwards it
    instead, which is the only path that reaches the HOD. Rejecting ends it.
    Forwarding and rejecting both need a remark, because the HOD (or the
    student) has to know why.
    """
    user = current_user()
    decision = request.form.get('decision', '').lower()
    remarks = (request.form.get('remarks') or '').strip()

    if decision not in ('approve', 'forward', 'reject'):
        flash('Choose approve, forward to HOD, or reject.', 'danger')
        return redirect(url_for('faculty.request_detail', request_id=request_id))

    if decision in ('reject', 'forward') and len(remarks) < 5:
        if decision == 'reject':
            flash('Add a remark so the student understands the rejection.',
                  'danger')
        else:
            flash('Add a remark so the HOD knows why this needs their decision.',
                  'danger')
        return redirect(url_for('faculty.request_detail', request_id=request_id))

    action_enum = {
        'approve': ApprovalAction.APPROVED,
        'forward': ApprovalAction.FORWARDED,
        'reject': ApprovalAction.REJECTED,
    }[decision]

    try:
        act_on_request(
            request_id=request_id,
            faculty=user,
            action=action_enum,
            remarks=remarks,
            base_url=APP_ROOT,
        )
    except ValidationError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.request_detail', request_id=request_id))

    verbs = {
        'approve': 'approved',
        'forward': 'verified and forwarded to the HOD',
        'reject': 'rejected',
    }
    flash(f'Request #{request_id} {verbs[decision]}.', 'success')
    return redirect(url_for('faculty.dashboard'))


@faculty_bp.route('/requests/<int:request_id>/reassign', methods=['POST'])
@permission_required('faculty.reassign')
def reassign(request_id: int):
    lecturer_id = request.form.get('lecturer_id', type=int)
    record = PermissionModel.find_by_id(request_id)
    if record is None:
        abort(404)
    if lecturer_id and UserModel.find_by_id(lecturer_id):
        PermissionModel.update_status(
            request_id, record.status, faculty_id=lecturer_id
        )
        flash(f'Reassigned to faculty #{lecturer_id}.', 'success')
    return redirect(url_for('hod.dashboard'))


@faculty_bp.route('/search')
@permission_required('faculty.search')
def search():
    """Find a student by roll number or name and list their permissions."""
    user = current_user()
    query = (request.args.get('q') or '').strip()

    results = []
    if len(query) >= 2:
        results = _search_students(user, query)

    return render_template(
        'faculty/search.html',
        user=user,
        query=query,
        results=results,
    )


def _search_students(viewer, query: str) -> list:
    """Return students matching the query, with their permission summary.

    A lecturer sees every student; both roles share the same department view so
    a handover between lecturers still finds the record.
    """
    needle = query.upper()
    students = []
    for student in UserModel.get_students():
        if not getattr(student, 'is_active', True):
            continue
        roll = (student.roll_number or '').upper()
        name = (student.name or '').upper()
        if needle and needle not in roll and needle not in name:
            continue
        students.append(student)

    def rank(student):
        roll = (student.roll_number or '').upper()
        if not needle:
            return (0, roll)
        if roll == needle:
            return (0, roll)
        if roll.startswith(needle):
            return (1, roll)
        return (2, roll)

    students.sort(key=rank)

    output = []
    for student in students[:40]:
        roll = (student.roll_number or '').upper()
        record = PermissionModel.find_by_student(student.id, limit=25)
        output.append({
            'id': student.id,
            'name': student.name,
            'roll_number': roll,
            'email': student.email,
            'phone': student.phone,
            'total': len(record),
            'approved': sum(1 for r in record if r.status == RequestStatus.APPROVED),
            'pending': sum(1 for r in record if r.status == RequestStatus.PENDING),
            'requests': record,
            'in_my_classes': _class_rolls_for(viewer, roll),
        })
    return output


def _class_rolls_for(viewer, roll_number: str) -> list:
    """Classes of the viewing lecturer that contain this roll number.

    Taught classes only. The proctor relationship is not a class the student
    attends, and listing it here as one put a row on the search results reading
    like a subject the student is enrolled in.
    """
    if not roll_number:
        return []

    roll = (roll_number or '').strip().upper()
    results = []
    for group in ClassModel.find_for_faculty(viewer.id, kind=KIND_CLASS):
        members = MemberModel.find_by_class(group.id)
        if any((m.roll_number or '').strip().upper() == roll for m in members):
            results.append({'id': group.id, 'name': group.name})
    return results


@faculty_bp.route('/classes')
@permission_required('faculty.classes')
def classes():
    """List the viewing lecturer's taught classes (not their proctor lists)."""
    user = current_user()
    # Pick up any roster rows saved before those students first signed in.
    linked_now = MemberModel.relink_unresolved()

    owned = ClassModel.find_for_faculty(user.id, kind=KIND_CLASS)

    return render_template(
        'faculty/classes.html',
        user=user,
        classes=owned,
        linked_now=linked_now,
    )


@faculty_bp.route('/classes/new', methods=['POST'])
@permission_required('faculty.create_class')
def create_class():
    user = current_user()
    name = (request.form.get('name') or '').strip()

    if len(name) < 3:
        flash('Give the class a name of at least 3 characters.', 'danger')
        return redirect(url_for('faculty.classes'))

    try:
        group = ClassModel.create(
            name=name,
            faculty_id=user.id,
            section_code=(request.form.get('section_code') or '').strip(),
            academic_year=(request.form.get('academic_year') or '').strip(),
        )
    except Exception:
        flash('The class could not be created. Please try again.', 'danger')
        return redirect(url_for('faculty.classes'))

    flash(f'Class "{group.name}" created. Upload a roster to add students.',
          'success')
    return redirect(url_for('faculty.class_detail', class_id=group.id))


@faculty_bp.route('/classes/<int:class_id>/edit', methods=['GET', 'POST'])
@permission_required('faculty.edit_class')
def edit_class(class_id: int):
    """Rename a class group, or correct its section and year.

    Same two steps as every other edit: the form shows what each field holds now,
    and the POST previews the differences rather than applying them. The owner is
    not editable here -- see `ClassModel.update_details`.
    """
    user = current_user()
    group = _owned_class(user, class_id)

    if request.method == 'GET':
        return render_template('faculty/class_edit.html', user=user,
                               group=group)

    changes, error = _class_changes(group, request.form)
    if error:
        flash(error, 'danger')
        return render_template('faculty/class_edit.html', user=user,
                               group=group, form=request.form)

    if not changes:
        flash('Nothing was changed.', 'info')
        return redirect(url_for('faculty.class_detail', class_id=class_id))

    return render_template('faculty/class_edit_confirm.html', user=user,
                           group=group, changes=changes, form=request.form)


@faculty_bp.route('/classes/<int:class_id>/edit/apply', methods=['POST'])
@permission_required('faculty.edit_class')
def apply_class_edit(class_id: int):
    """Write a confirmed class edit."""
    user = current_user()
    _owned_class(user, class_id)

    group = ClassModel.find_by_id(class_id)
    changes, error = _class_changes(group, request.form)
    if error:
        flash(error, 'danger')
        return redirect(url_for('faculty.edit_class', class_id=class_id))
    if not changes:
        flash('Nothing was changed.', 'info')
        return redirect(url_for('faculty.class_detail', class_id=class_id))

    # Re-checked here rather than trusting the preview: between the two, another
    # tab could have renamed a different class to this one.
    clash = ClassModel.find_by_name(request.form.get('name', ''),
                                    exclude_id=class_id)
    if clash is not None:
        flash(f'Another class is already called "{clash.name}".', 'danger')
        return redirect(url_for('faculty.edit_class', class_id=class_id))

    ClassModel.update_details(
        class_id,
        request.form.get('name', ''),
        request.form.get('section_code', ''),
        request.form.get('academic_year', ''),
    )
    flash(f'{summarise(changes)} Saved.', 'success')
    return redirect(url_for('faculty.class_detail', class_id=class_id))


CLASS_EDIT_LABELS = {
    'name': 'Class name',
    'section_code': 'Section',
    'academic_year': 'Year',
}


def _class_changes(group, form):
    """(changes, error) for a proposed class edit."""
    name = (form.get('name') or '').strip()
    if len(name) < 3:
        return [], 'Give the class a name of at least 3 characters.'
    clash = ClassModel.find_by_name(name, exclude_id=group.id)
    if clash is not None:
        return [], f'Another class is already called "{clash.name}".'
    return diff_fields(
        {'name': group.name, 'section_code': group.section_code,
         'academic_year': group.academic_year},
        {'name': name,
         'section_code': (form.get('section_code') or '').strip(),
         'academic_year': (form.get('academic_year') or '').strip()},
        CLASS_EDIT_LABELS,
    ), None


@faculty_bp.route('/classes/<int:class_id>')
@permission_required('faculty.class_detail')
def class_detail(class_id: int):
    """Roster, and the permissions in force on a chosen date."""
    user = current_user()
    group = _owned_class(user, class_id)

    view_date = _parse_date(request.args.get('date'), date.today())
    today = date.today()
    members = MemberModel.find_by_class(class_id)

    permissions_by_student, on_permission = _permissions_for_date(
        members, view_date
    )

    rows = []
    for member in members:
        records = permissions_by_student.get(member.student_id, [])
        rows.append({
            'member': member,
            'permissions': records,
            'has_permission': bool(records),
        })

    summary = {
        'roster': len(members),
        'linked': sum(1 for m in members if m.is_linked),
        'unlinked': sum(1 for m in members if not m.is_linked),
        'on_permission': sum(1 for r in rows if r['has_permission']),
    }

    # The page opens on the students who have permission and hides the rest.
    #
    # A lecturer opening a section asks "who is missing today", and scrolling a
    # 68-row roster to find the four who are away is work repeated daily.
    # The full roster stays one click away, because "who am I teaching" is the
    # other half of the question and hiding it entirely would be its own wrong
    # answer.
    #
    # A link rather than a form: this is a view preference, not state, and it
    # belongs in the URL so the browser's back button undoes it.
    show_all = request.args.get('view') == 'all'
    visible_rows = rows if show_all else [r for r in rows if r['has_permission']]

    return render_template(
        'faculty/class_detail.html',
        user=user,
        class_group=group,
        members=members,
        rows=visible_rows,
        show_all=show_all,
        view_date=view_date,
        summary=summary,
    )


@faculty_bp.route('/classes/<int:class_id>/roster', methods=['POST'])
@permission_required('faculty.upload_roster')
def upload_roster(class_id: int):
    """Bulk-add roll numbers from an Excel or CSV roster."""
    user = current_user()
    _owned_class(user, class_id)

    upload = request.files.get('roster')
    try:
        rolls = parse_roster(upload)
    except RosterError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.class_detail', class_id=class_id))

    result = MemberModel.add_members(class_id, rolls)

    message = (
        f'Added {result["added"]} roll number'
        f'{"" if result["added"] == 1 else "s"} '
        f'({result["linked"]} matched to student accounts).'
    )
    flash(message, 'success')

    if result['unresolved']:
        preview = ', '.join(result['unresolved'][:6])
        more = '' if len(result['unresolved']) <= 6 else \
            f' and {len(result["unresolved"]) - 6} more'
        flash(
            f'{len(result["unresolved"])} roll numbers have no student account '
            f'yet ({preview}{more}). They will link automatically once those '
            'students sign in.',
            'warning',
        )

    return redirect(url_for('faculty.class_detail', class_id=class_id))


@faculty_bp.route('/classes/<int:class_id>/members/<int:member_id>/delete',
                  methods=['POST'])
@permission_required('faculty.delete_member')
def delete_member(class_id: int, member_id: int):
    user = current_user()
    _owned_class(user, class_id)

    if MemberModel.delete_member(member_id):
        flash('Student removed from the roster.', 'success')
    return redirect(url_for('faculty.class_detail', class_id=class_id))


@faculty_bp.route('/classes/<int:class_id>/delete', methods=['POST'])
@permission_required('faculty.delete_class')
def delete_class(class_id: int):
    user = current_user()
    group = _owned_class(user, class_id)

    if ClassModel.delete(class_id):
        flash(f'Class "{group.name}" deleted.', 'success')
    return redirect(url_for('faculty.classes'))


# ---------- helpers ----------

def _owned_class(user, class_id: int):
    """Fetch a class, guaranteeing the viewer owns it (admins may read any)."""
    return _owned_group(user, class_id, KIND_CLASS)


def _owned_group(user, group_id: int, kind: str = None):
    """Fetch a group, guaranteeing the viewer owns it (admins may read any).

    `kind` additionally pins the page to the right list: a proctor URL must
    not open a taught class and vice versa, or the two lists the faculty keeps
    would silently mix.
    """
    group = ClassModel.find_by_id(group_id)
    if group is None:
        abort(404)
    if not user.is_hod and group.faculty_id != user.id:
        abort(403)
    if kind and (group.kind or KIND_CLASS) != kind:
        abort(404)
    return group


@faculty_bp.route('/proctor')
@permission_required('faculty.proctor_students')
def proctor_students():
    """The lecturer's proctor lists: rolls whose requests they review.

    Separate from the classes they teach. A class has a timetable and a
    subject; a proctor list only decides whose permission requests land in
    this queue.
    """
    user = current_user()
    linked_now = MemberModel.relink_unresolved()

    groups = ClassModel.find_for_faculty(user.id, kind=KIND_PROCTOR)

    return render_template(
        'faculty/proctor.html',
        user=user,
        groups=groups,
        linked_now=linked_now,
    )


@faculty_bp.route('/proctor/new', methods=['POST'])
@permission_required('faculty.create_proctor_group')
def create_proctor_group():
    user = current_user()
    name = (request.form.get('name') or '').strip()

    if len(name) < 3:
        flash('Give the proctor list a name of at least 3 characters.', 'danger')
        return redirect(url_for('faculty.proctor_students'))

    try:
        group = ClassModel.create(
            name=name,
            faculty_id=user.id,
            section_code=(request.form.get('section_code') or '').strip(),
            academic_year=(request.form.get('academic_year') or '').strip(),
            kind=KIND_PROCTOR,
        )
    except Exception:
        flash('The proctor list could not be created. Please try again.', 'danger')
        return redirect(url_for('faculty.proctor_students'))

    flash(f'Proctor list "{group.name}" created. Upload a roster to add students.',
          'success')
    return redirect(url_for('faculty.proctor_group_detail', group_id=group.id))


@faculty_bp.route('/proctor/<int:group_id>')
@permission_required('faculty.proctor_group_detail')
def proctor_group_detail(group_id: int):
    """One proctor list and the rolls on it."""
    user = current_user()
    group = _owned_group(user, group_id, KIND_PROCTOR)

    members = MemberModel.find_by_class(group_id)
    summary = {
        'roster': len(members),
        'linked': sum(1 for m in members if m.is_linked),
        'unlinked': sum(1 for m in members if not m.is_linked),
    }

    # Who among the students already on this list also proctors others, and who
    # the list's own pending requests are -- so the page answers "is this list
    # doing anything" rather than only "how many names are on it".
    proctored_ids = ProctorModel.student_ids_in_group(group_id)
    pending = [r for r in PermissionModel.find_pending_for_faculty(user.id)
               if proctored_ids & set(r.members)]

    return render_template(
        'faculty/proctor_detail.html',
        user=user,
        group=group,
        members=members,
        summary=summary,
        pending_count=len(pending),
    )


@faculty_bp.route('/proctor/<int:group_id>/search')
@permission_required('faculty.proctor_group_detail')
def proctor_student_search(group_id: int):
    """Find students to add to a proctor list, by roll number or name.

    A JSON endpoint rather than a full page reload, because the thing a proctor
    does most is correct a list one name at a time, and re-rendering the whole
    page per keystroke would make that unusable. Only students who are already
    on some roster in this department come back, so a proctor cannot add an
    arbitrary person from the directory by typing part of a name.
    """
    user = current_user()
    _owned_group(user, group_id, KIND_PROCTOR)

    query = (request.args.get('q') or '').strip()
    results = ProctorModel.search_students(query) if len(query) >= 2 else []
    already = {m.roll_number for m in MemberModel.find_by_class(group_id)
               if m.roll_number}
    for row in results:
        row['already'] = row['roll_number'] in already

    return jsonify({'results': results})


@faculty_bp.route('/proctor/<int:group_id>/add', methods=['POST'])
@permission_required('faculty.upload_proctor_roster')
def add_proctor_student(group_id: int):
    """Put one student on a proctor list.

    Spreadsheet upload already covers a whole batch, but the case that comes up
    daily is different: one student is allocated to this proctor after the list
    was uploaded, and making them edit the spreadsheet and re-upload everything
    to add a single name is how proctor lists end up quietly out of date.
    """
    user = current_user()
    _owned_group(user, group_id, KIND_PROCTOR)

    raw = (request.form.get('roll') or '').strip().upper()
    back = url_for('faculty.proctor_group_detail', group_id=group_id)

    if not raw:
        flash('Enter a roll number.', 'danger')
        return redirect(back)

    if not re.match(r'^[0-9]{2}[A-Z0-9]{6,12}$', raw):
        flash(f'"{raw}" is not a roll number in the college format.', 'danger')
        return redirect(back)

    student = UserModel.find_by_roll_number(raw)
    if student is None or not student.is_active:
        flash(f'No student is registered with roll number {raw}.', 'danger')
        return redirect(back)

    if student.role != UserRole.STUDENT:
        flash(f'{raw} is not a student.', 'danger')
        return redirect(back)

    result = ProctorModel.add_students(group_id, [raw])
    if result.get('added'):
        flash(f'{raw} added to the proctor list. Their permission requests '
              f'will now come to you.', 'success')
    else:
        flash(f'{raw} is already on this proctor list.', 'info')
    return redirect(back)


@faculty_bp.route('/proctor/<int:group_id>/roster', methods=['POST'])
@permission_required('faculty.upload_proctor_roster')
def upload_proctor_roster(group_id: int):
    """Bulk-add roll numbers to a proctor list from an Excel or CSV roster."""
    user = current_user()
    _owned_group(user, group_id, KIND_PROCTOR)

    upload = request.files.get('roster')
    try:
        rolls = parse_roster(upload)
    except RosterError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.proctor_group_detail', group_id=group_id))

    result = MemberModel.add_members(group_id, rolls)

    message = (
        f'Added {result["added"]} roll number'
        f'{"" if result["added"] == 1 else "s"} '
        f'({result["linked"]} matched to student accounts).'
    )
    flash(message, 'success')

    if result['unresolved']:
        preview = ', '.join(result['unresolved'][:6])
        more = '' if len(result['unresolved']) <= 6 else \
            f' and {len(result["unresolved"]) - 6} more'
        flash(
            f'{len(result["unresolved"])} roll numbers have no student account '
            f'yet ({preview}{more}). They will link automatically once those '
            'students sign in.',
            'warning',
        )

    return redirect(url_for('faculty.proctor_group_detail', group_id=group_id))


@faculty_bp.route('/proctor/<int:group_id>/members/<int:member_id>/delete',
                  methods=['POST'])
@permission_required('faculty.delete_proctor_member')
def delete_proctor_member(group_id: int, member_id: int):
    user = current_user()
    _owned_group(user, group_id, KIND_PROCTOR)

    if MemberModel.delete_member(member_id):
        flash('Student removed from the proctor list.', 'success')
    return redirect(url_for('faculty.proctor_group_detail', group_id=group_id))


@faculty_bp.route('/proctor/<int:group_id>/delete', methods=['POST'])
@permission_required('faculty.delete_proctor_group')
def delete_proctor_group(group_id: int):
    user = current_user()
    group = _owned_group(user, group_id, KIND_PROCTOR)

    if ClassModel.delete(group_id):
        flash(f'Proctor list "{group.name}" deleted.', 'success')
    return redirect(url_for('faculty.proctor_students'))


# ---------- Semester certificates -----------------------------------------
#
# A proctor asks their list to upload an online-course certificate, then reads
# the list back as submitted / missing. Separate from permission requests: a
# certificate is not a grant, and mixing it into the request queue would make
# both lists harder to read.

def _owned_certificate(user, requirement_id: int):
    """Fetch a certificate requirement this lecturer may read."""
    requirement = CertificateModel.find_by_id(requirement_id)
    if requirement is None:
        abort(404)
    if not CertificateModel.can_view(user, requirement):
        abort(403)
    return requirement


def _managed_certificate(user, requirement_id: int):
    """Fetch a certificate requirement this lecturer may edit or delete."""
    requirement = CertificateModel.find_by_id(requirement_id)
    if requirement is None:
        abort(404)
    if not CertificateModel.can_manage(user, requirement):
        abort(403)
    return requirement


def _certificate_context(user, allow_broad=False):
    """Everything the create panel needs for this lecturer.

    Plain lecturers get their own classes and proctor lists. A coordinator also
    gets the broad audience controls and the activities that authorise them.
    The HOD gets those controls without an activity, because the department
    office is allowed to ask the department directly.
    """
    classes = ClassModel.find_for_faculty(user.id, kind=KIND_CLASS)
    proctor_groups = ClassModel.find_for_faculty(user.id, kind=KIND_PROCTOR)

    coordinated = []
    broad = False
    if user.is_hod and allow_broad:
        from app.models.events import EventModel
        coordinated = EventModel.list_all()
        broad = True
    elif allow_broad:
        from app.models.events import EventModel
        coordinated = EventModel.for_coordinator(user.id)
        broad = bool(coordinated)

    return {
        'classes': classes,
        'proctor_groups': proctor_groups,
        'all_classes': ClassModel.find_for_faculty(user.id, kind=KIND_CLASS) if (broad and user.is_hod) else (ClassModel.list_all(KIND_CLASS) if broad else []),
        'sections': ClassModel.section_summary() if broad else [],
        'coordinated_events': coordinated,
        'can_broadcast': broad,
    }


def _certificate_due_date(raw):
    """Parse the optional due date; returns (date, error)."""
    value = (raw or '').strip()
    if not value:
        return None, None
    parsed = _parse_date(value, None)
    if parsed is None:
        return None, 'Enter a valid due date.'
    return parsed, None


def _certificate_export_units(requirement):
    """One workbook unit per class/list/audience for this round's term.

    A proctor round is one sheet. A class round is split class-wise, because the
    college files certificates that way. A broad round is one sheet for its
    audience. Term-wide reads mean the sheet also carries the other certificates
    the same students were asked for that semester, which is the report the
    department actually wants rather than one download per certificate.
    """
    term = CertificateModel.find_for_term(
        requirement.semester, requirement.academic_year)

    if requirement.audience_type == AUDIENCE_PROCTOR:
        requirements = [
            row for row in term
            if row.audience_type == AUDIENCE_PROCTOR
            and row.group_id == requirement.group_id
        ] or [requirement]
        return [{
            'sheet_label': 'Certificates',
            'audience_label': None,
            'detail_label': 'Proctor list',
            'organiser_label': 'Proctor',
            'group': requirement.groups[0] if requirement.groups else None,
            'organiser': UserModel.find_by_id(
                requirement.groups[0].faculty_id)
            if requirement.groups else None,
            'requirements': requirements,
            'rosters': {
                row.id: CertificateModel.roster(row) for row in requirements
            },
            'extra_details': _event_details(requirements),
        }]

    if requirement.audience_type == AUDIENCE_CLASS:
        units = []
        for group in requirement.groups:
            requirements = [
                row for row in term
                if row.audience_type == AUDIENCE_CLASS
                and group.id in row.group_ids
            ] or [requirement]
            units.append({
                'sheet_label': _group_label(group),
                'audience_label': _group_label(group),
                'detail_label': 'Class',
                'organiser_label': 'Class teacher',
                'group': group,
                'organiser': UserModel.find_by_id(group.faculty_id),
                'requirements': requirements,
                'rosters': {
                    row.id: CertificateModel.roster_for_group(row, group.id)
                    for row in requirements
                },
                'extra_details': _event_details(requirements),
            })
        return units

    requirements = [
        row for row in term
        if row.audience_key == requirement.audience_key
    ] or [requirement]
    return [{
        'sheet_label': requirement.audience_label,
        'audience_label': requirement.audience_label,
        'detail_label': 'Audience',
        'organiser_label': 'Organiser',
        'group': None,
        'organiser': UserModel.find_by_id(requirement.faculty_id),
        'requirements': requirements,
        'rosters': {
            row.id: CertificateModel.roster(row) for row in requirements
        },
        'extra_details': _event_details(requirements),
    }]


def _event_details(requirements):
    names = sorted({row.event_name for row in requirements if row.event_name})
    return [('Activity', ', '.join(names))] if names else []


def _group_label(group):
    section = (group.section_code or '').strip()
    return f'{group.name} - {section}' if section else group.name


@faculty_bp.route('/certificates/proctor')
@faculty_bp.route('/certificates/class')
@faculty_bp.route('/certificates/activity')
@permission_required('faculty.certificates')
def certificates_scoped():
    scope = request.path.rsplit('/', 1)[-1]
    if scope == 'proctor':
        scope = 'proctoring'
    elif scope == 'class':
        scope = 'teaching'
    elif scope == 'activity':
        scope = 'activity'
    # delegate to certificates() by query string
    return redirect(url_for('faculty.certificates', scope=scope))


@faculty_bp.route('/certificates')
@permission_required('faculty.certificates')
def certificates():
    user = current_user()
    scope = (request.args.get('scope') or '').strip().lower()
    allow_broad = (scope == "activity")
    context = _certificate_context(user, allow_broad=allow_broad)
    requirements = CertificateModel.find_for_faculty(
        user.id, is_hod=user.is_hod, department=user.department)
    if user.is_hod:
        requirements = [r for r in requirements if r.faculty_id == user.id]
    if scope == 'teaching':
        requirements = [r for r in requirements
                        if r.audience_type != 'PROCTOR']
    elif scope == 'proctoring':
        requirements = [r for r in requirements
                        if r.audience_type == 'PROCTOR']

    # A list can carry several certificates, so counting each round's roster
    # would count the same students again. The page's "Students" tile keeps the
    # largest strength per audience -- one list, one class round, one section.
    audience_strengths = {}
    for requirement in requirements:
        key = requirement.audience_key
        audience_strengths[key] = max(
            audience_strengths.get(key, 0),
            requirement.group_members,
        )

    return render_template(
        'faculty/certificates.html',
        user=user,
        groups=context['proctor_groups'],
        classes=context['classes'],
        all_classes=context['all_classes'],
        sections=context['sections'],
        coordinated_events=context['coordinated_events'],
        can_broadcast=context['can_broadcast'],
        requirements=requirements,
        semesters=SEMESTERS,
        total_students=sum(audience_strengths.values()),
        total_submitted=sum(r.submitted_count for r in requirements),
        total_missing=sum(r.missing_count for r in requirements),
        scope=scope,
    )


@faculty_bp.route('/certificates/new', methods=['POST'])
@permission_required('faculty.create_certificates')
def create_certificates():
    user = current_user()
    allow_broad = (scope == "activity")
    context = _certificate_context(user, allow_broad=allow_broad)

    title = (request.form.get('title') or '').strip()
    semester = (request.form.get('semester') or '').strip()
    instructions = (request.form.get('instructions') or '').strip()
    due_date, date_error = _certificate_due_date(
        request.form.get('due_date'))
    audience_type = (request.form.get('audience_type') or '').strip().upper()
    if audience_type not in (
            AUDIENCE_PROCTOR, AUDIENCE_CLASS, AUDIENCE_SECTION,
            AUDIENCE_DEPARTMENT, AUDIENCE_CUSTOM):
        audience_type = (AUDIENCE_PROCTOR if request.form.getlist('group_ids')
                         else AUDIENCE_CLASS)

    if len(title) < 3:
        flash('Give the certificate a name of at least 3 characters.', 'danger')
        return redirect(url_for('faculty.certificates'))
    if len(title) > 120:
        flash('The certificate name is too long (120 characters maximum).',
              'danger')
        return redirect(url_for('faculty.certificates'))
    if semester not in SEMESTERS:
        flash('Select the semester this certificate belongs to.', 'danger')
        return redirect(url_for('faculty.certificates'))
    if len(instructions) > 2000:
        flash('The instructions are too long (2000 characters maximum).',
              'danger')
        return redirect(url_for('faculty.certificates'))
    if date_error:
        flash(date_error, 'danger')
        return redirect(url_for('faculty.certificates'))

    event = None
    raw_event = (request.form.get('event_id') or '').strip()
    if raw_event:
        from app.models.events import EventModel
        try:
            event = EventModel.find_by_id(int(raw_event))
        except (TypeError, ValueError):
            event = None
        if event is None:
            flash('Choose a valid activity for this certificate.', 'danger')
            return redirect(url_for('faculty.certificates'))
        if not user.is_hod:
            coordinated = {row.id for row in EventModel.for_coordinator(user.id)}
            if event.id not in coordinated:
                abort(403)

    def finish(created):
        if len(created) == 1:
            return redirect(url_for('faculty.certificate_detail',
                                    requirement_id=created[0].id))
        return redirect(url_for('faculty.certificates'))

    if audience_type == AUDIENCE_PROCTOR:
        by_id = {str(group.id): group for group in context['proctor_groups']}
        requested = set(request.form.getlist('group_ids'))
        if requested - set(by_id):
            abort(403)
        selected = []
        for raw in dict.fromkeys(request.form.getlist('group_ids')):
            group = by_id.get(raw)
            if group is not None:
                selected.append(group)
        if not selected:
            flash('Select at least one proctor list.', 'danger')
            return redirect(url_for('faculty.certificates'))

        created, skipped = [], []
        for group in selected:
            if CertificateModel.find_existing(group.id, title, semester):
                skipped.append(group.name)
                continue
            created.extend(CertificateModel.create_for_groups(
                [group], user.id, title, semester, instructions, due_date))
        if not created:
            flash('That certificate already exists on the selected proctor '
                  'list for this semester.', 'info')
            return redirect(url_for('faculty.certificates'))
        if skipped:
            flash(f'Created "{title}" for {len(created)} '
                  f'{"list" if len(created) == 1 else "lists"}; '
                  f'{len(skipped)} already had it this semester.', 'warning')
        else:
            flash(f'Created "{title}" for {len(created)} '
                  f'{"list" if len(created) == 1 else "lists"}.', 'success')
        return finish(created)

    if audience_type == AUDIENCE_CLASS:
        available = {str(group.id): group for group in
                     (context['all_classes'] if context['can_broadcast']
                      else context['classes'])}
        requested = set(request.form.getlist('class_ids'))
        if requested - set(available):
            abort(403)
        selected = []
        for raw in dict.fromkeys(request.form.getlist('class_ids')):
            group = available.get(raw)
            if group is not None:
                selected.append(group)
        if not selected:
            flash('Select at least one class.', 'danger')
            return redirect(url_for('faculty.certificates'))

        own_ids = {group.id for group in context['classes']}
        cross_class = bool({group.id for group in selected} - own_ids)
        if cross_class and not user.is_hod and event is None:
            flash('Choose the activity that authorises this cross-class '
                  'certificate.', 'danger')
            return redirect(url_for('faculty.certificates'))
        if cross_class and not context['can_broadcast']:
            abort(403)

        existing = CertificateModel.find_existing(
            audience_type=AUDIENCE_CLASS,
            title=title, semester=semester,
            group_ids=[group.id for group in selected],
            event_id=event.id if event else None,
        )
        if existing is not None:
            flash('That certificate already exists for the selected classes '
                  'this semester.', 'info')
            return redirect(url_for('faculty.certificates'))

        created = CertificateModel.create_for_classes(
            selected, user.id, title, semester, instructions, due_date,
            event_id=event.id if event else None,
            event_name=event.name if event else None,
        )
        flash(f'Created "{title}" for {len(selected)} '
              f'{"class" if len(selected) == 1 else "classes"}.', 'success')
        return finish([created])

    if not context['can_broadcast']:
        abort(403)

    if not user.is_hod and event is None:
        flash('Choose the activity you coordinate. Broad certificates are '
              'created under an activity.', 'danger')
        return redirect(url_for('faculty.certificates'))

    event_id = event.id if event else None
    event_name = event.name if event else None

    if audience_type == AUDIENCE_SECTION:
        section_code = (request.form.get('section_code') or '').strip()
        if not section_code:
            flash('Choose the timetable section.', 'danger')
            return redirect(url_for('faculty.certificates'))
        if CertificateModel.find_existing(
                audience_type=AUDIENCE_SECTION, title=title,
                semester=semester, section_code=section_code,
                event_id=event_id) is not None:
            flash('That certificate already exists for this section and '
                  'semester.', 'info')
            return redirect(url_for('faculty.certificates'))
        created = CertificateModel.create_for_section(
            section_code, user.id, title, semester, instructions, due_date,
            event_id=event_id, event_name=event_name)
        flash(f'Created "{title}" for section {section_code}.', 'success')
        return finish([created])

    if audience_type == AUDIENCE_DEPARTMENT:
        department = (request.form.get('department')
                      or user.department or 'CSE').strip()
        if CertificateModel.find_existing(
                audience_type=AUDIENCE_DEPARTMENT, title=title,
                semester=semester, department=department,
                event_id=event_id) is not None:
            flash('That certificate already exists for this department and '
                  'semester.', 'info')
            return redirect(url_for('faculty.certificates'))
        created = CertificateModel.create_for_department(
            department, user.id, title, semester, instructions, due_date,
            event_id=event_id, event_name=event_name)
        flash(f'Created "{title}" for all {department} students.', 'success')
        return finish([created])

    upload = request.files.get('rolls_file')
    try:
        rolls = parse_roster(upload)
    except RosterError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.certificates'))
    if not rolls:
        flash('The uploaded roll list is empty.', 'danger')
        return redirect(url_for('faculty.certificates'))
    if CertificateModel.find_existing(
            audience_type=AUDIENCE_CUSTOM, title=title,
            semester=semester, roll_numbers=rolls,
            event_id=event_id) is not None:
        flash('That certificate already exists for this roll list and '
              'semester.', 'info')
        return redirect(url_for('faculty.certificates'))
    created = CertificateModel.create_for_custom(
        rolls, user.id, title, semester, instructions, due_date,
        event_id=event_id, event_name=event_name)
    flash(f'Created "{title}" for {len(rolls)} uploaded roll numbers.',
          'success')
    return finish([created])


@faculty_bp.route('/certificates/<int:requirement_id>')
@permission_required('faculty.certificate_detail')
def certificate_detail(requirement_id: int):
    user = current_user()
    requirement = _owned_certificate(user, requirement_id)
    all_rows = CertificateModel.roster(requirement)

    requirement.group_members = len(all_rows)
    requirement.submitted_count = sum(1 for row in all_rows if row.submitted)

    query = (request.args.get('q') or '').strip().casefold()
    rows = all_rows
    if query:
        rows = [
            row for row in all_rows
            if query in (row.roll_number or '').casefold()
            or query in (row.student_name or '').casefold()
            or query in (row.class_names or '').casefold()
        ]

    # A department round is over a thousand rows. The page shows a page at a
    # time; the Excel export still carries everyone, because that is the file
    # the department actually files.
    page = max(1, request.args.get('page', type=int) or 1)
    per_page = 100
    total = len(rows)
    start = (page - 1) * per_page
    rows = rows[start:start + per_page]

    return render_template(
        'faculty/certificate_detail.html',
        user=user,
        requirement=requirement,
        rows=rows,
        breakdown=CertificateModel.class_breakdown(requirement),
        query=request.args.get('q') or '',
        page=page,
        pages=max(1, (total + per_page - 1) // per_page),
        total_rows=total,
        semesters=SEMESTERS,
        today=date.today(),
    )


@faculty_bp.route('/certificates/<int:requirement_id>/edit', methods=['POST'])
@permission_required('faculty.update_certificate')
def update_certificate(requirement_id: int):
    user = current_user()
    requirement = _managed_certificate(user, requirement_id)
    back = url_for('faculty.certificate_detail',
                   requirement_id=requirement.id)

    title = (request.form.get('title') or '').strip()
    semester = (request.form.get('semester') or '').strip()
    instructions = (request.form.get('instructions') or '').strip()
    due_date, date_error = _certificate_due_date(
        request.form.get('due_date'))

    if len(title) < 3:
        flash('Give the certificate a name of at least 3 characters.', 'danger')
        return redirect(back)
    if semester not in SEMESTERS:
        flash('Select the semester this certificate belongs to.', 'danger')
        return redirect(back)
    if len(instructions) > 2000:
        flash('The instructions are too long (2000 characters maximum).',
              'danger')
        return redirect(back)
    if date_error:
        flash(date_error, 'danger')
        return redirect(back)

    CertificateModel.update(requirement.id, title, semester, instructions,
                            due_date)
    flash('Certificate updated.', 'success')
    return redirect(back)


@faculty_bp.route('/certificates/<int:requirement_id>/delete',
                  methods=['POST'])
@permission_required('faculty.delete_certificate')
def delete_certificate(requirement_id: int):
    user = current_user()
    requirement = _managed_certificate(user, requirement_id)

    if CertificateModel.submission_count(requirement.id):
        flash('This certificate already has submissions, so it cannot be '
              'deleted. Keep it as the record for this semester.', 'danger')
        return redirect(url_for('faculty.certificate_detail',
                                requirement_id=requirement.id))

    CertificateModel.delete(requirement.id)
    flash(f'Certificate "{requirement.title}" deleted.', 'success')
    return redirect(url_for('faculty.certificates'))


@faculty_bp.route('/certificates/<int:requirement_id>/export')
@permission_required('faculty.export_certificates')
def export_certificates(requirement_id: int):
    user = current_user()
    requirement = _owned_certificate(user, requirement_id)

    # One sheet per class/list/audience and term: every certificate those
    # students were asked for in that semester becomes a column, not a separate
    # download. A combined class round is split class-wise.
    units = _certificate_export_units(requirement)
    workbook = build_certificate_units_workbook(units)

    safe_name = re.sub(r'[^a-z0-9]+', '-',
                       (requirement.group_label or 'certificates').lower()).strip('-')
    safe_name = safe_name or 'certificates'
    safe_semester = re.sub(r'[^a-z0-9]+', '-',
                           (requirement.semester or 'semester').lower()).strip('-')
    filename = (f'{safe_name}-certificates-{safe_semester or "semester"}-'
                f'{date.today():%Y%m%d}.xlsx')

    return send_file(
        workbook,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename,
    )


@faculty_bp.route('/certificates/export-all')
@permission_required('faculty.export_certificates')
def export_all_certificates():
    user = current_user()
    requirements = CertificateModel.find_for_faculty(
        user.id, is_hod=user.is_hod, department=user.department)
    if not requirements:
        flash('Create a certificate before downloading the overall list.',
              'info')
        return redirect(url_for('faculty.certificates'))

    units = {}
    for requirement in requirements:
        term = (requirement.semester or '', requirement.academic_year or '')
        if requirement.audience_type == AUDIENCE_CLASS:
            # A combined round belongs on every selected class's sheet; the
            # class-wise roster slice keeps the student from being counted twice
            # on one sheet while still showing them in both classes.
            for group_id in requirement.group_ids:
                key = (AUDIENCE_CLASS, group_id, term)
                units.setdefault(key, {
                    'kind': AUDIENCE_CLASS, 'group_id': group_id,
                    'requirements': [],
                })['requirements'].append(requirement)
        elif requirement.audience_type == AUDIENCE_PROCTOR:
            key = (AUDIENCE_PROCTOR, requirement.group_id, term)
            units.setdefault(key, {
                'kind': AUDIENCE_PROCTOR,
                'group_id': requirement.group_id,
                'requirements': [],
            })['requirements'].append(requirement)
        else:
            key = (requirement.audience_key, term)
            units.setdefault(key, {
                'kind': requirement.audience_type,
                'requirement': requirement,
                'requirements': [],
            })['requirements'].append(requirement)

    workbook_units = []
    for unit in units.values():
        rows = unit['requirements']
        rows.sort(key=lambda row: (str(row.created_at or ''), row.id))
        if unit['kind'] == AUDIENCE_CLASS:
            group = ClassModel.find_by_id(unit['group_id'])
            if group is None:
                continue
            workbook_units.append({
                'sheet_label': _group_label(group),
                'audience_label': _group_label(group),
                'detail_label': 'Class',
                'organiser_label': 'Class teacher',
                'group': group,
                'organiser': UserModel.find_by_id(group.faculty_id),
                'requirements': rows,
                'rosters': {
                    row.id: CertificateModel.roster_for_group(
                        row, group.id)
                    for row in rows
                },
                'extra_details': _event_details(rows),
            })
            continue

        if unit['kind'] == AUDIENCE_PROCTOR:
            group = ClassModel.find_by_id(unit['group_id'])
            if group is None:
                continue
            workbook_units.append({
                'sheet_label': _group_label(group),
                'audience_label': _group_label(group),
                'detail_label': 'Proctor list',
                'organiser_label': 'Proctor',
                'group': group,
                'organiser': UserModel.find_by_id(group.faculty_id),
                'requirements': rows,
                'rosters': {
                    row.id: CertificateModel.roster(row) for row in rows
                },
                'extra_details': _event_details(rows),
            })
            continue

        reference = unit['requirement']
        workbook_units.append({
            'sheet_label': reference.audience_label,
            'audience_label': reference.audience_label,
            'detail_label': 'Audience',
            'organiser_label': 'Organiser',
            'group': None,
            'organiser': UserModel.find_by_id(reference.faculty_id),
            'requirements': rows,
            'rosters': {
                row.id: CertificateModel.roster(row) for row in rows
            },
            'extra_details': _event_details(rows),
        })

    workbook_units.sort(key=lambda unit: (
        (unit['sheet_label'] or '').casefold(),
        str(unit['requirements'][0].semester or '') if unit['requirements'] else '',
    ))
    workbook = build_certificate_units_workbook(workbook_units)

    filename = f'certificates-overall-{date.today():%Y%m%d}.xlsx'
    return send_file(
        workbook,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename,
    )


@faculty_bp.route('/certificates/submissions/<int:submission_id>/download')
@permission_required('faculty.download_certificate')
def download_certificate(submission_id: int):
    submission = CertificateModel.find_submission_by_id(submission_id)
    if submission is None:
        abort(404)

    user = current_user()
    _owned_certificate(user, submission.requirement_id)

    try:
        payload = fetch_proof(submission.file_path)
    except UploadError:
        abort(404)

    mimetype, _ = mimetypes.guess_type(submission.original_filename)
    return send_file(
        io.BytesIO(payload),
        mimetype=mimetype or f'application/{submission.file_type}',
        as_attachment=False,
        download_name=submission.original_filename,
    )


def _permissions_for_date(members, on_date: date):
    """Fetch approved permissions overlapping a date, grouped by student id.

    Only students on the roster are considered, and only rows that span the date
    are returned.
    """
    from app.models.firestore import store
    from app.models.permission import attach_students

    rolls = {m.roll_number for m in members if m.is_linked}
    if not rolls:
        return {}, set()

    records = []
    for row in store.documents('permission_requests',
                               status=RequestStatus.APPROVED.value):
        start, end = row.get('start_date'), row.get('end_date')
        if start and end and start <= on_date <= end:
            records.append(PermissionModel._to_request(row))
    attach_students(records)
    records = [r for r in records if (r.student_roll_number or '').upper() in rolls]
    records.sort(key=lambda r: (r.student_roll_number or '',
                                r.start_date or date.min))

    by_student = {}
    excused_member_ids = set()
    roll_to_member = {m.roll_number: m.id for m in members}

    for record in records:
        by_student.setdefault(record.student_id, []).append(record)
        member_id = roll_to_member.get(
            (record.student_roll_number or '').upper())
        if member_id:
            excused_member_ids.add(member_id)

    return by_student, excused_member_ids


# How many roll numbers one lookup may ask about. The extension sends one
# attendance sheet's roster, so this sits far above any real sheet and only
# stops a hand-rolled request enumerating the department.
MAX_PERMISSION_LOOKUP_ROLLS = 500


@faculty_bp.route('/api/permissions-on')
def api_permissions_on():
    """Which of these roll numbers have an approved permission on a date.

    Public, with no session: the extension calls it straight from the browser.
    What comes back is deliberately thin -- the roll, the name and the window of
    the permission, never a reason or a proof -- so a stray query learns only
    that a roll number is excused today, which is the same fact the extension
    puts on the attendance sheet in front of the class.

    It exists because the extension fills the college's own attendance sheet,
    where students are matched by roll number and need not sit in any class the
    signed-in lecturer owns; the class-scoped reader on the class page cannot
    see those students at all. See the extension's README.
    """
    on_date = _parse_date(request.args.get('date'), date.today())

    wanted = []
    seen = set()
    for raw in (request.args.get('rolls') or '').split(','):
        roll = raw.strip().upper()
        if roll and roll not in seen:
            seen.add(roll)
            wanted.append(roll)
    wanted = wanted[:MAX_PERMISSION_LOOKUP_ROLLS]

    if not wanted:
        return jsonify({'date': on_date.isoformat(), 'count': 0, 'students': []})

    students = []
    for record in PermissionModel.get_today_approved(on_date):
        roll = (record.student_roll_number or '').upper()
        if roll not in seen:
            continue
        students.append({
            'roll': record.student_roll_number,
            'name': record.student_name,
            'start': record.start_date.isoformat() if record.start_date else None,
            'end': record.end_date.isoformat() if record.end_date else None,
            'type': record.permission_type.value,
        })

    students.sort(key=lambda entry: entry['roll'] or '')
    return jsonify({'date': on_date.isoformat(), 'count': len(students),
                    'students': students})


@faculty_bp.route('/requests')
@permission_required('faculty.requests_browser')
def requests_browser():
    """Every request this lecturer is answerable for, with filters.

    Scoped to them, deliberately. The browser used to read the whole department
    through `_filtered_requests` with no owner filter, so any lecturer could page
    through up to 300 requests belonging to other students -- roll numbers,
    reasons and outcomes included -- which is not a queue, it is a register the
    department publishes to everyone in it.

    `include_decided` keeps their own signed-off work visible after it has left
    their queue, which is the other half of what a lecturer needs from this page.
    """
    user = current_user()

    status_filter = _status_filter(request.args.get('status'))
    type_filter = _type_filter(request.args.get('type'))
    date_from = _parse_date(request.args.get('from'), None)
    date_to = _parse_date(request.args.get('to'), None)
    search = (request.args.get('q') or '').strip()

    records = _filtered_requests(status_filter, type_filter,
                                 date_from, date_to, search, limit=300,
                                 faculty_id=user.id, include_decided=True)

    return render_template(
        'faculty/requests.html',
        user=user,
        requests=records,
        status_filter=status_filter,
        type_filter=type_filter,
        date_from=date_from,
        date_to=date_to,
        search=search,
    )


@faculty_bp.route('/reports')
@permission_required('faculty.reports')
def reports():
    """Workload and trend figures for the signed-in lecturer."""
    user = current_user()
    stats = _faculty_stats(user.id)

    return render_template(
        'faculty/reports.html',
        user=user,
        stats=stats,
    )


# --------------------------------------------------------------------------
# Faculty leave and class adjustment
#
# A separate block from the student permission flow above, and deliberately so:
# different entities, a different approval chain and a different set of people
# involved. What they share is the shell, the navigation and the store.
# --------------------------------------------------------------------------

@faculty_bp.route('/leave')
@permission_required('faculty.my_leave')
def my_leave():
    """The signed-in lecturer's own applications, newest first."""
    user = current_user()

    leaves = LeaveModel.find_for_faculty(user.id)
    for record in leaves:
        LeaveSummary.attach(record, AdjustmentModel.find_by_leave(record.id))

    upcoming = [l for l in leaves
                if l.status not in (LeaveStatus.REJECTED, LeaveStatus.CANCELLED)
                and l.to_date >= date.today()]
    counts = {
        'total': len(leaves),
        'pending': sum(1 for l in leaves if l.status in (
            LeaveStatus.DRAFT, LeaveStatus.ADJUSTMENT_PENDING,
            LeaveStatus.ADJUSTMENT_COMPLETE)),
        'awaiting_hod': sum(1 for l in leaves
                            if l.status == LeaveStatus.HOD_PENDING),
        'approved': sum(1 for l in leaves
                        if l.status in (LeaveStatus.DEAN_PENDING,
                                        LeaveStatus.FINAL_APPROVED)),
        'rejected': sum(1 for l in leaves if l.status == LeaveStatus.REJECTED),
    }

    return render_template(
        'faculty/leave.html',
        user=user,
        leaves=leaves,
        upcoming=upcoming,
        counts=counts,
    )


@faculty_bp.route('/leave/new', methods=['GET', 'POST'])
@permission_required('faculty.apply_leave')
def apply_leave():
    """Step 1: the leave itself, before any period is chosen.

    Kept separate from the period picker so a partially filled application
    survives a stray click -- the dates and reason are already stored as a DRAFT
    by the time anyone reaches step 2.
    """
    user = current_user()

    if request.method == 'GET':
        return render_template(
            'faculty/leave_new.html',
            user=user,
            leave_types=LEAVE_TYPE_CHOICES,
            max_days=MAX_LEAVE_DAYS,
        )

    try:
        leave = create_leave(
            faculty=user,
            leave_type=request.form.get('leave_type', ''),
            from_date_raw=request.form.get('from_date', ''),
            to_date_raw=request.form.get('to_date', ''),
            reason=request.form.get('reason', ''),
        )
    except LeaveError as exc:
        flash(str(exc), 'danger')
        return render_template(
            'faculty/leave_new.html',
            user=user,
            leave_types=LEAVE_TYPE_CHOICES,
            max_days=MAX_LEAVE_DAYS,
            form=request.form,
        )

    return redirect(url_for('faculty.my_leave_detail', leave_id=leave.id))


@faculty_bp.route('/leave/<int:leave_id>')
@permission_required('faculty.my_leave_detail')
def my_leave_detail(leave_id: int):
    """The affected periods, who is covering each, and the shortlist for the rest."""
    user = current_user()
    leave = _own_leave(user, leave_id)

    adjustments = AdjustmentModel.find_by_leave(leave_id)
    LeaveSummary.attach(leave, adjustments)
    slots = TimetableModel.slots_by_section(leave_section(adjustments))

    coverage = TimetableModel.allocation_coverage()
    open_now = leave.status in (LeaveStatus.DRAFT,
                               LeaveStatus.ADJUSTMENT_PENDING)

    # What the applicant may tick, with the ones already recorded pre-ticked.
    # Rebuilt on every visit rather than stored, so the list reflects the current
    # timetable: a course dropped since they last looked should not still be
    # waiting there, ticked.
    already = {(a.date, p) for a in adjustments for p in a.period_list}
    candidate_periods = candidate_periods_for(user.id, leave) if open_now else []
    for entry in candidate_periods:
        entry['checked'] = (entry['date'], entry['period']) in already

    # One shortlist per unarranged period. Built here rather than on demand so the
    # page is a single render, and skipped entirely once the leave is with the HOD
    # -- after that the set of people who could help has changed anyway.
    shortlists = {}
    if open_now:
        for adjustment in adjustments:
            if adjustment.needs_action and not adjustment.assigned_faculty_id:
                shortlists[adjustment.id] = suggest_faculty(adjustment, user)

    attach_faculty_names(adjustments)

    return render_template(
        'faculty/leave_detail.html',
        user=user,
        leave=leave,
        adjustments=adjustments,
        candidate_periods=candidate_periods,
        slots=slots,
        coverage=coverage,
        shortlists=shortlists,
        open_now=open_now,
        # Empty for a draft, which has nothing to amend: there is nothing before
        # it to differ from.
        amendments=LeaveModel.amendments(leave_id),
    )


@faculty_bp.route('/leave/<int:leave_id>/letter')
@permission_required('faculty.leave_letter')
def leave_letter(leave_id: int):
    """The applicant's own approval letter.

    Available only once the Dean has signed, which is the moment the leave is
    actually granted and there is something to certify. Before that the detail
    page shows the application as still in a queue, and this returns to it.
    """
    user = current_user()
    leave = _own_leave(user, leave_id)

    try:
        context = letter_context(leave)
    except LeaveError as exc:
        flash(str(exc), 'warning')
        return redirect(url_for('faculty.my_leave_detail', leave_id=leave_id))

    return render_template('faculty/leave_letter.html', user=user, **context)


@faculty_bp.route('/leave/<int:leave_id>/periods', methods=['POST'])
@permission_required('faculty.confirm_periods')
def confirm_periods(leave_id: int):
    """Step 2: the applicant confirms which periods they are actually missing."""
    user = current_user()
    leave = _own_leave(user, leave_id)

    if leave.status not in (LeaveStatus.DRAFT, LeaveStatus.ADJUSTMENT_PENDING):
        flash('This application is past the stage where periods can be changed.',
              'warning')
        return redirect(url_for('faculty.my_leave_detail', leave_id=leave_id))

    try:
        confirm_affected(leave, user, request.form.getlist('period'))
    except LeaveError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.my_leave_detail', leave_id=leave_id))

    flash('Periods recorded. Arrange a substitute for each one below.', 'success')
    return redirect(url_for('faculty.my_leave_detail', leave_id=leave_id))


@faculty_bp.route('/leave/periods/<adjustment_id>/request', methods=['POST'])
@permission_required('faculty.request_substitution')
def request_substitution(adjustment_id: str):
    """Offer one period to one colleague."""
    user = current_user()
    faculty_id = request.form.get('faculty_id', type=int)
    if not faculty_id:
        flash('Choose a lecturer first.', 'danger')
        return redirect(url_for('faculty.my_adjustments'))

    try:
        request_substitution_service(adjustment_id, user, faculty_id)
    except LeaveError as exc:
        flash(str(exc), 'danger')
    else:
        flash('Request sent. They will see it in their adjustment inbox.', 'success')
    return redirect(url_for('faculty.my_adjustments'))


@faculty_bp.route('/leave/periods/<adjustment_id>/withdraw', methods=['POST'])
@permission_required('faculty.withdraw_substitution')
def withdraw_substitution(adjustment_id: str):
    user = current_user()
    try:
        withdraw_substitution_service(adjustment_id, user)
    except LeaveError as exc:
        flash(str(exc), 'danger')
    else:
        flash('Request withdrawn.', 'success')
    return redirect(url_for('faculty.my_leave'))


@faculty_bp.route('/leave/periods/<adjustment_id>/uncovered', methods=['POST'])
@permission_required('faculty.mark_uncovered')
def mark_uncovered(adjustment_id: str):
    """Flag a period the applicant cannot staff, for the HOD to decide on."""
    user = current_user()
    try:
        mark_uncovered_service(adjustment_id, applicant=user)
    except LeaveError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.my_leave'))

    flash('Marked as uncovered. Your HOD will see it and can approve over it.',
          'warning')
    return redirect(url_for('faculty.my_leave'))


@faculty_bp.route('/leave/<int:leave_id>/submit', methods=['POST'])
@permission_required('faculty.submit_leave')
def submit_leave(leave_id: int):
    user = current_user()
    try:
        submit_to_hod(leave_id, user)
    except LeaveError as exc:
        flash(str(exc), 'danger')
    else:
        flash('Sent to the HOD for approval.', 'success')
    return redirect(url_for('faculty.my_leave_detail', leave_id=leave_id))


@faculty_bp.route('/leave/<int:leave_id>/edit', methods=['GET', 'POST'])
@permission_required('faculty.edit_leave')
def edit_leave(leave_id: int):
    """Amend the four fields the applicant owns.

    Two steps on purpose. The form shows what each field holds right now beside
    the input, so you can see what you are about to replace; the POST does not
    write, it renders a confirmation listing every field that differs. Only the
    confirmation writes.

    Editing is allowed once the application is with the HOD. It stays with the
    HOD, and the amendment is written to the record's history so the decision is
    taken on something the HOD can see the change to.
    """
    user = current_user()
    leave = _own_leave(user, leave_id)

    if request.method == 'GET':
        return render_template(
            'faculty/leave_edit.html',
            user=user,
            leave=leave,
            leave_types=list(LeaveType),
            today=date.today(),
        )

    try:
        proposed = preview_leave_edit(
            leave_id, user,
            request.form.get('leave_type', ''),
            request.form.get('from_date', ''),
            request.form.get('to_date', ''),
            request.form.get('reason', ''),
        )
    except LeaveError as exc:
        flash(str(exc), 'danger')
        return render_template(
            'faculty/leave_edit.html',
            user=user,
            leave=leave,
            leave_types=list(LeaveType),
            today=date.today(),
            form=request.form,
        )

    if not proposed['changes']:
        flash('Nothing was changed.', 'info')
        return redirect(url_for('faculty.my_leave_detail', leave_id=leave_id))

    return render_template(
        'faculty/leave_edit_confirm.html',
        user=user,
        leave=leave,
        changes=proposed['changes'],
        form=request.form,
    )


@faculty_bp.route('/leave/<int:leave_id>/edit/apply', methods=['POST'])
@permission_required('faculty.edit_leave')
def apply_leave_edit(leave_id: int):
    """Write a confirmed amendment and record what it changed."""
    user = current_user()
    _own_leave(user, leave_id)

    try:
        result = apply_leave_edit_service(
            leave_id, user,
            request.form.get('leave_type', ''),
            request.form.get('from_date', ''),
            request.form.get('to_date', ''),
            request.form.get('reason', ''),
        )
    except LeaveError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.edit_leave', leave_id=leave_id))

    changes = result['changes']
    if not changes:
        flash('Nothing was changed.', 'info')
    elif result.get('recorded'):
        flash(
            f'Changes saved. {len(changes)} field'
            f'{"s" if len(changes) != 1 else ""} amended and recorded; your HOD '
            f'can see what changed.', 'success')
    else:
        flash(f'{summarise(changes)} Saved.', 'success')

    return redirect(url_for('faculty.my_leave_detail', leave_id=leave_id))


@faculty_bp.route('/leave/<int:leave_id>/cancel', methods=['POST'])
@permission_required('faculty.cancel_leave')
def cancel_leave(leave_id: int):
    user = current_user()
    try:
        cancel_leave_service(leave_id, user)
    except LeaveError as exc:
        flash(str(exc), 'danger')
    else:
        flash('Application withdrawn.', 'success')
    return redirect(url_for('faculty.my_leave'))


@faculty_bp.route('/adjustments')
@permission_required('faculty.my_adjustments')
def my_adjustments():
    """Substitution requests sent to the signed-in lecturer.

    The mirror of the applicant's page: they chase, this answers. One list, one
    accept or decline each, and the reason has to be given when declining so the
    applicant can pick somebody else instead of waiting.
    """
    user = current_user()

    pending = AdjustmentModel.find_pending_for(user.id)
    attach_requester_names(pending)
    accepted = AdjustmentModel.find_accepted_for(user.id)
    attach_requester_names(accepted)

    return render_template(
        'faculty/adjustments.html',
        user=user,
        pending=pending,
        accepted=accepted,
    )


@faculty_bp.route('/adjustments/<adjustment_id>/respond', methods=['POST'])
@permission_required('faculty.respond_adjustment')
def respond_adjustment(adjustment_id: str):
    user = current_user()
    accept = request.form.get('decision') == 'accept'
    remarks = request.form.get('remarks') or ''

    try:
        respond_to_substitution(adjustment_id, user, accept, remarks)
    except LeaveError as exc:
        flash(str(exc), 'danger')
    else:
        flash('Thank you -- the period is yours.' if accept
              else 'Declined. They have been told.', 'success')
    return redirect(url_for('faculty.my_adjustments'))


# ---------- leave helpers ----------

def _own_leave(user, leave_id: int):
    """A leave the viewer may act on: their own, or any for the HOD.

    A lecturer is refused somebody else's application rather than shown a
    read-only version, because there is nothing on such a page they could do with
    it, and a 403 is clearer than an empty screen.
    """
    leave = LeaveModel.find_by_id(leave_id)
    if leave is None:
        abort(404)
    if leave.faculty_id != user.id and not user.is_hod:
        abort(403)
    return leave


def leave_section(adjustments) -> str:
    """The section these adjustments belong to, for the clock-time lookup."""
    for adjustment in adjustments:
        if adjustment.section:
            return adjustment.section
    return ''


def attach_faculty_names(adjustments) -> None:
    """Name the substitutes, with one read for the whole page."""
    ids = {a.assigned_faculty_id for a in adjustments if a.assigned_faculty_id}
    if not ids:
        return
    names = {}
    for person_id in ids:
        person = UserModel.find_by_id(person_id)
        if person:
            names[person_id] = person.name
    for adjustment in adjustments:
        adjustment.assigned_name = names.get(adjustment.assigned_faculty_id)


def attach_requester_names(adjustments) -> None:
    """Name the applicant on each request in the inbox."""
    ids = {a.original_faculty_id for a in adjustments if a.original_faculty_id}
    names = {}
    for person_id in ids:
        person = UserModel.find_by_id(person_id)
        if person:
            names[person_id] = person.name
    for adjustment in adjustments:
        adjustment.requester_name = names.get(adjustment.original_faculty_id)


# ---------- aggregate helpers ----------

def _faculty_stats(faculty_id: int) -> dict:
    """Decision counts, type split, reason mix and a 7-day trend."""
    from app.models.firestore import store

    requests = store.documents('permission_requests',
                               assigned_faculty_id=faculty_id)
    decisions = store.documents('approval_history', faculty_id=faculty_id)

    stats = {'pending': 0, 'approved': 0, 'rejected': 0,
             'decisions': len(decisions)}
    types = {}
    reasons = {}
    for row in requests:
        status = row.get('status')
        if status in stats:
            stats[status] += 1
        kind = row.get('permission_type')
        types[kind] = types.get(kind, 0) + 1
        reason = row.get('reason')
        reasons[reason] = reasons.get(reason, 0) + 1

    stats['total'] = stats['approved'] + stats['rejected'] + stats['pending']
    # Only the issued type is counted. `leave` is deliberately not reported: the
    # retired type still exists in storage, and surfacing a count for it on a
    # page nobody can act on invites the question of what it means.
    stats['classroom'] = types.get(PermissionType.CLASSROOM.value, 0)
    stats['reasons'] = [
        {'reason': reason, 'n': count}
        for reason, count in sorted(reasons.items(),
                                    key=lambda item: (-item[1], item[0] or ''))[:8]
    ]

    stats['trend'] = _trend_for(faculty_id)
    stats['classes'] = ClassModel.find_for_faculty(faculty_id, kind=KIND_CLASS)
    return stats


def _trend_for(faculty_id: int, days: int = 7) -> dict:
    from app.models.firestore import store

    start = date.today() - timedelta(days=days - 1)

    # Counted per day in Python rather than by casting the timestamp in SQL. The
    # values are already converted to REPORT_TIMEZONE on the way out of the store,
    # so the calendar day here is the same day the old AT TIME ZONE cast produced.
    created_days = {}
    for row in store.documents('permission_requests',
                               assigned_faculty_id=faculty_id):
        day = _report_day(row.get('created_at'))
        if day:
            created_days[day] = created_days.get(day, 0) + 1

    decided_days = {}
    for row in store.documents('approval_history', faculty_id=faculty_id):
        day = _report_day(row.get('actioned_at'))
        if day:
            decided_days[day] = decided_days.get(day, 0) + 1

    labels, created, decided = [], [], []
    for offset in range(days):
        day = start + timedelta(days=offset)
        labels.append(day.strftime('%d %b'))
        created.append(created_days.get(day, 0))
        decided.append(decided_days.get(day, 0))
    return {'labels': labels, 'created': created, 'decided': decided}


def _report_day(value):
    """The calendar day a timestamp belongs to, in REPORT_TIMEZONE."""
    if not isinstance(value, datetime):
        return None
    return value.date()


def _status_filter(value):
    if not value:
        return None
    try:
        return RequestStatus(value.upper())
    except ValueError:
        return None


def _type_filter(value):
    if not value:
        return None
    try:
        return PermissionType(value.upper())
    except ValueError:
        return None


def _filtered_requests(status_filter, type_filter, date_from, date_to,
                       search, limit=200, faculty_id=None,
                       include_decided=False):
    """Shared filter query used by the faculty browser and HOD request list.

    `faculty_id` narrows to the requests assigned to that lecturer.
    `include_decided` additionally brings in the ones they have already
    signed which have since moved on: a lecturer's browser is their own
    record, not the department's, and an approval they gave last week is
    still their work even after it left their queue.
    """
    from app.models.firestore import store
    from app.models.permission import attach_students

    filters = {}
    # Both are single-field equality filters, which Firestore serves from
    # automatic indexes. Only an ordering would need a composite index, and that
    # is done in Python below.
    if status_filter:
        filters['status'] = status_filter.value
    if faculty_id:
        filters['assigned_faculty_id'] = faculty_id

    rows = list(store.documents('permission_requests', **filters))

    if faculty_id and include_decided:
        seen = {row['id'] for row in rows}
        for entry in store.documents('approval_history', faculty_id=faculty_id):
            request_id = entry.get('request_id')
            if not request_id or request_id in seen:
                continue
            original = store.get('permission_requests', request_id)
            if original is not None:
                seen.add(request_id)
                rows.append(original)

    requests = [PermissionModel._to_request(row) for row in rows]

    if type_filter:
        requests = [r for r in requests if r.permission_type == type_filter]
    if date_from:
        requests = [r for r in requests if r.end_date and r.end_date >= date_from]
    if date_to:
        requests = [r for r in requests if r.start_date and r.start_date <= date_to]

    attach_students(requests)

    if search:
        needle = search.upper()
        # The search runs over the student's name and roll number, which live on
        # the user rather than the request. A single read of the students involved
        # beats a read per request.
        students = {r.student_id: store.get('users', r.student_id)
                    for r in requests}
        matching = {
            student_id for student_id, row in students.items()
            if row and needle in f'{row.get("roll_number") or ""} {row.get("name") or ""}'.upper()
        }
        requests = [r for r in requests if r.student_id in matching]

    faculty_names = {}
    for record in requests:
        faculty_id_value = record.assigned_faculty_id
        if faculty_id_value and faculty_id_value not in faculty_names:
            row = store.get('users', faculty_id_value)
            faculty_names[faculty_id_value] = row.get('name') if row else None
        record.faculty_name = faculty_names.get(faculty_id_value)
        # Rows written before routing existed carry no category; classifying
        # from the reason keeps the register one value for old and new alike.
        record.route_display = (
            getattr(record, 'route_category', None)
            or classify_route(getattr(record, 'reason', ''))
        )

    requests.sort(key=lambda r: (r.created_at is None,
                                 r.created_at.isoformat() if hasattr(r.created_at, 'isoformat') else '',
                                 -int(r.id or 0)))
    return requests[:int(limit)]


@faculty_bp.route('/requests/<int:request_id>/letter')
@permission_required('faculty.request_letter')
def request_letter(request_id: int):
    """Formal letter for a request, addressed from the faculty portal."""
    user = current_user()
    record = PermissionModel.find_by_id(request_id)
    if record is None:
        abort(404)

    if user.is_lecturer and record.assigned_faculty_id != user.id:
        abort(403)

    from flask import render_template

    student = UserModel.find_by_id(record.student_id)
    attach_members([record])
    history = ApprovalModel.find_by_request(request_id)
    faculty_name = '—'
    decision = None
    if history:
        latest = history[-1]
        faculty_name = getattr(latest, 'faculty_name', None) or '—'
        decision = latest

    # The QR points at the same public verification page the student's copy does.
    # This view renders the same template as the student route, and the template
    # draws the code only when it is handed one -- so a letter printed from here
    # used to arrive with no code at all, and the reference number in the table
    # still read correctly from its fallback, which is what made it easy to miss.
    # A failing encoder degrades to a letter without a code rather than to a
    # letter that will not print.
    try:
        qr = letter_qr(record.id)
    except Exception:
        current_app.logger.exception(
            'Could not build the verification QR code'
        )
        qr = {'url': '', 'image': '', 'reference': f'REQ-{record.id:04d}'}

    return render_template(
        'student/letter.html',
        user=user,
        request=record,
        student=student,
        proofs=ProofModel.find_by_request(request_id),
        history=history,
        faculty_name=faculty_name,
        decision=decision,
        qr=qr,
    )


@faculty_bp.route('/proofs/<int:proof_id>/download')
@permission_required('faculty.download_proof')
def download_proof(proof_id: int):
    proof = ProofModel.find_by_id(proof_id)
    if proof is None:
        abort(404)

    record = PermissionModel.find_by_id(proof.request_id)
    if record is None:
        abort(404)

    user = current_user()
    if user.is_student and not student_can_view(record, user):
        abort(403)
    if user.is_lecturer and record.assigned_faculty_id != user.id:
        abort(403)

    try:
        payload = fetch_proof(proof.file_path)
    except UploadError:
        abort(404)

    mimetype, _ = mimetypes.guess_type(proof.original_filename)
    response = send_file(
        io.BytesIO(payload),
        mimetype=mimetype or f'application/{proof.file_type}',
        as_attachment=False,
        download_name=proof.original_filename,
    )
    # The proof is previewed in an iframe on the request page, and the blanket
    # X-Frame-Options: DENY every response carries made the browser refuse to
    # render it. SAMEORIGIN is the narrowest relaxation that fixes that: the
    # document can be framed by our own pages and still cannot be framed by
    # anyone else, which is what DENY was there to prevent. The header is
    # overwritten here rather than cleared, because setdefault in the
    # after_request hook has already put DENY on this response.
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['Content-Security-Policy'] = "frame-ancestors 'self';"
    return response


# --- Classwork -------------------------------------------------------------
#
# A lecturer records what their section has scheduled, and the reviewer's queue
# shows it. Recording work that clashes with a permission that was already
# granted suspends that permission and raises an objection, which is the part of
# this that has to be right: the grant is not overwritten, it is withdrawn back
# into the queue with the reason attached.


"""Split the classwork page into a list and separate pages for the rest.

One page held a seven-field form beside a read-only table, and the table had no
way to act on a row. That is fine on a laptop and unusable on a phone, which is
where a lecturer standing in a corridor before a lab actually is. And a form
that scrolls off the top of the page while the table scrolls under it is a form
nobody finishes.

Four pages, each doing one thing:

    /faculty/classwork                  the list, with view/edit/delete
    /faculty/classwork/new              the create form
    /faculty/classwork/<id>             one entry
    /faculty/classwork/<id>/edit        change it, previewing first
    /faculty/classwork/<id>/delete      remove it (POST, confirmed)

The list keeps a class and date filter in the URL rather than in the form,
because "what have I got next week" is a question asked repeatedly and the
answer should survive a refresh.

The edit follows the same two-step preview every other edit in this app uses:
the form shows what each field holds now, and the POST renders the differences
before anything is written. Classwork is not special here -- a slip test moved
from period 3 to period 5 changes what it clashes with, and a preview is the
last place to notice that.
"""
from datetime import date



def _my_classes(user):
    return ClassModel.find_for_faculty(user.id, kind=KIND_CLASS)


def _my_entry(entry_id, user):
    """Fetch one of this lecturer's entries, or 404.

    A 404 rather than a 403 for somebody else's entry: confirming that an id
    exists is a small leak, and this page is one lecturer's own list where the
    only realistic id to guess is their own.
    """
    entry = ClassworkModel.find_by_id(entry_id)
    if entry is None or entry.faculty_id != user.id:
        abort(404)
    return entry


@faculty_bp.route('/classwork')
@permission_required('faculty.classwork')
def classwork():
    """The list. One row per piece of work, with what to do about it."""
    user = current_user()
    classes = _my_classes(user)

    entries = ClassworkModel.find_for_faculty(user.id, limit=300)
    attach_classwork_context(entries)

    # Filters live in the query string so a refresh keeps them, and so a link
    # to "your classwork for Thursday" is something a lecturer can send.
    class_filter = request.args.get('class_id', type=int)
    when = request.args.get('date')
    view_date = None
    if when:
        try:
            view_date = parse_date(when, 'date')
        except ValidationError:
            view_date = None

    shown = entries
    if class_filter:
        shown = [e for e in shown if e.class_id == class_filter]
    if view_date:
        shown = [e for e in shown if e.date == view_date]

    # Upcoming first, then whatever is behind -- separated rather than merged,
    # because "what is coming" and "what did I already do" are different
    # questions and a single date-ordered list answers neither well.
    today = date.today()
    upcoming = [e for e in shown if e.date and e.date >= today]
    past = [e for e in shown if e.date and e.date < today]
    past.reverse()

    return render_template(
        'faculty/classwork.html',
        user=user,
        classes=classes,
        entries=shown,
        upcoming=upcoming,
        past=past,
        total=len(entries),
        class_filter=class_filter,
        view_date=view_date,
        today=today,
    )


@faculty_bp.route('/classwork/new', methods=['GET', 'POST'])
@permission_required('faculty.create_classwork')
def classwork_new():
    """The create form, on a page of its own."""
    user = current_user()
    classes = _my_classes(user)

    if not classes:
        flash('Create a class first — classwork is scheduled against a '
              'section.', 'warning')
        return redirect(url_for('faculty.classes'))

    # The class and date on the URL seed the form, so "record this for the
    # section I am looking at" is one link rather than four dropdown trips.
    chosen_class = request.args.get('class_id', type=int)
    if request.method == 'POST':
        chosen_class = request.form.get('class_id', type=int)
    group = next((c for c in classes if c.id == chosen_class), None)

    if request.method == 'POST':
        try:
            entry, objections = create_classwork_service(
                faculty=user,
                class_id=chosen_class,
                title=request.form.get('title', ''),
                date_raw=request.form.get('date', ''),
                importance_raw=request.form.get('importance', ''),
                period_raw=request.form.get('period'),
                session_raw=request.form.get('session'),
                notes=request.form.get('notes', ''),
                base_url=request.host_url.rstrip('/'),
            )
        except ValidationError as exc:
            flash(str(exc), 'danger')
            return redirect(url_for('faculty.classwork_new',
                                    class_id=chosen_class))

        # The fact that matters most is the consequence, not the save. Say it
        # on the page the lecturer lands on.
        if objections:
            flash(f'Recorded. It clashes with {len(objections)} granted '
                  f'permission{"" if len(objections) == 1 else "s"}, which '
                  f'{"has" if len(objections) == 1 else "have"} been sent '
                  f'back for review.', 'warning')
        else:
            flash(f'Recorded "{entry.title}".', 'success')
        return redirect(url_for('faculty.classwork_detail',
                                classwork_id=entry.id))

    # Slot options for the class and date currently chosen, rather than for
    # every combination up front -- that is a full timetable scan per class.
    # Written straight-line rather than as one expression because the chosen
    # date can arrive from the query string, from the form, or not at all, and
    # folding three cases into a conditional expression made the failure mode
    # (a slot list for the wrong day) invisible.
    group = next((c for c in classes if c.id == chosen_class), None)
    raw_date = request.form.get('date') if request.method == 'POST' \
        else request.args.get('date')
    chosen_date = date.today()
    if raw_date:
        try:
            chosen_date = parse_date(raw_date, 'date')
        except ValidationError:
            chosen_date = date.today()
    slots = timetable_options(group, chosen_date) if group else []

    return render_template(
        'faculty/classwork_new.html',
        user=user,
        classes=classes,
        slots=slots,
        chosen_class=chosen_class,
        chosen_date=chosen_date,
        now_date=date.today().isoformat(),
        choices=importance_choices(),
        form=request.form,
    )


@faculty_bp.route('/classwork/<int:classwork_id>')
@permission_required('faculty.classwork')
def classwork_detail(classwork_id: int):
    """One entry, with the permissions it currently clashes with."""
    user = current_user()
    entry = _my_entry(classwork_id, user)
    attach_classwork_context([entry])

    objections = ObjectionModel.find_pending()
    mine = [o for o in objections if o.classwork_id == entry.id]
    for objection in mine:
        record = PermissionModel.find_by_id(objection.request_id)
        objection.request = record

    return render_template(
        'faculty/classwork_detail.html',
        user=user,
        entry=entry,
        objections=mine,
    )


@faculty_bp.route('/classwork/<int:classwork_id>/edit', methods=['GET', 'POST'])
@permission_required('faculty.edit_classwork')
def classwork_edit(classwork_id: int):
    """Change an entry. The POST previews the differences, like every other edit."""
    user = current_user()
    entry = _my_entry(classwork_id, user)
    classes = _my_classes(user)

    if request.method == 'POST':
        from app.utils.changes import diff_fields, summarise

        form = {
            'class_id': request.form.get('class_id', type=int),
            'title': (request.form.get('title') or '').strip(),
            'date': request.form.get('date', ''),
            'importance': request.form.get('importance', ''),
            'notes': (request.form.get('notes') or '').strip(),
        }
        try:
            proposed = _proposed_values(entry, form)
        except ValidationError as exc:
            flash(str(exc), 'danger')
            return redirect(url_for('faculty.classwork_edit',
                                    classwork_id=entry.id))

        changes = diff_fields(_current_values(entry), proposed)
        if not changes:
            flash('Nothing was changed.', 'info')
            return redirect(url_for('faculty.classwork_detail',
                                    classwork_id=entry.id))

        return render_template(
            'faculty/classwork_edit_confirm.html',
            user=user,
            entry=entry,
            changes=changes,
            summary=summarise(changes),
            form=form,
            classes=classes,
        )

    slots = timetable_options(
        next((c for c in classes if c.id == entry.class_id), None), entry.date
    )
    return render_template(
        'faculty/classwork_edit.html',
        user=user,
        entry=entry,
        classes=classes,
        slots=slots,
        choices=importance_choices(),
        form={},
    )


def _current_values(entry):
    return {
        'class_id': entry.class_id,
        'title': entry.title,
        'date': entry.date.isoformat() if entry.date else '',
        'importance': entry.importance.value,
        'notes': entry.notes or '',
    }


def _proposed_values(entry, form):
    """Turn the submitted form into comparable values, validating as it goes."""
    from app.models.classes import ClassModel

    class_id = form.get('class_id')
    group = ClassModel.find_by_id(class_id) if class_id else None
    if group is None or group.faculty_id != entry.faculty_id:
        raise ValidationError('Choose a class from your own list.')

    return {
        'class_id': class_id,
        'title': form['title'],
        'date': form['date'],
        'importance': form['importance'],
        'notes': form['notes'],
    }


@faculty_bp.route('/classwork/<int:classwork_id>/edit/apply', methods=['POST'])
@permission_required('faculty.edit_classwork')
def classwork_edit_apply(classwork_id: int):
    """Write the previewed change, then re-check what it clashes with."""
    user = current_user()
    entry = _my_entry(classwork_id, user)

    try:
        updated, opened, withdrawn = update_classwork(
            entry=entry,
            faculty=user,
            class_id=request.form.get('class_id', type=int),
            title=request.form.get('title', ''),
            date_raw=request.form.get('date', ''),
            importance_raw=request.form.get('importance', ''),
            period_raw=request.form.get('period'),
            session_raw=request.form.get('session'),
            notes=request.form.get('notes', ''),
        )
    except ValidationError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.classwork_edit',
                                classwork_id=classwork_id))

    # Moving or removing work changes which grants are suspended. Both lists
    # are reported: a change that quietly reopened four permissions is the one
    # fact a lecturer must not have to discover from a student's email.
    messages = []
    if withdrawn:
        messages.append(
            f'{len(withdrawn)} permission'
            f'{"" if len(withdrawn) == 1 else "s"} this no longer clashes with '
            f'{"was" if len(withdrawn) == 1 else "were"} restored'
        )
    if opened:
        messages.append(
            f'{len(opened)} granted permission'
            f'{"" if len(opened) == 1 else "s"} now '
            f'{"clashes" if len(opened) == 1 else "clash"} and '
            f'{"was" if len(opened) == 1 else "were"} sent for review'
        )
    flash('Saved.' + (' ' + '; '.join(messages) + '.' if messages else ''),
          'warning' if messages else 'success')

    return redirect(url_for('faculty.classwork_detail',
                            classwork_id=updated.id))


@faculty_bp.route('/classwork/<int:classwork_id>/delete', methods=['POST'])
@permission_required('faculty.classwork_delete')
def classwork_delete(classwork_id: int):
    """Remove an entry, restoring any permissions it had suspended."""
    user = current_user()
    entry = _my_entry(classwork_id, user)

    try:
        restored = delete_classwork(entry=entry, faculty=user)
    except ValidationError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.classwork'))

    if restored:
        flash(f'Deleted "{entry.title}". '
              f'{len(restored)} permission'
              f'{"" if len(restored) == 1 else "s"} that {"it" if len(restored) == 1 else "they"} '
              f'had suspended {"was" if len(restored) == 1 else "were"} restored.',
              'warning')
    else:
        flash(f'Deleted "{entry.title}".', 'success')

    return redirect(url_for('faculty.classwork'))


@faculty_bp.route('/objections')
@permission_required('faculty.objections')
def objections():
    """Open objections on permissions this person granted."""
    user = current_user()
    pending = ObjectionModel.find_pending_for_faculty(user.id)
    return render_template(
        'faculty/objections.html',
        user=user,
        objections=pending,
    )


@faculty_bp.route('/objections/<int:objection_id>/respond', methods=['POST'])
@permission_required('faculty.respond_objection')
def respond_objection(objection_id: int):
    """Uphold or overrule an objection.

    `uphold` restores the permission: the objection was well-founded, so the
    original grant stands and the letter the student holds is valid again.
    `overrule` ends it -- the lecturer who raised it has been overruled by the
    person who granted the permission in the first place.
    """
    user = current_user()
    objection = ObjectionModel.find_by_id(objection_id)
    if objection is None:
        abort(404)

    # Only the reviewer the objection was addressed to may answer it. Checked
    # here rather than in the service because the service is also reachable from
    # a handover path that has its own idea of who the reviewer is.
    if objection.assigned_faculty_id and objection.assigned_faculty_id != user.id:
        abort(403)

    decision = (request.form.get('decision') or '').strip().lower()
    if decision not in ('uphold', 'overrule'):
        flash('Choose whether to uphold or overrule the objection.', 'danger')
        return redirect(url_for('faculty.request_detail',
                                request_id=objection.request_id))

    remarks = (request.form.get('remarks') or '').strip()

    try:
        _, record, final = respond_to_objection_service(
            objection_id=objection_id,
            reviewer=user,
            accept=(decision == 'uphold'),
            remarks=remarks,
            base_url=APP_ROOT,
        )
    except ValidationError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('faculty.request_detail',
                                request_id=objection.request_id))

    if final == RequestStatus.APPROVED:
        flash(f'Objection upheld. Request #{record.id} is approved again.', 'success')
    else:
        flash(f'Objection overruled. Request #{record.id} is refused.', 'success')

    return redirect(url_for('faculty.request_detail', request_id=record.id))

@faculty_bp.route('/invigilation')
@permission_required('faculty.invigilation')
def invigilation():
    from app.models.exam import ExamModel
    user = current_user()
    duties = []
    for exam in ExamModel.list_all():
        if exam.status != 'finalized':
            continue
        for room, fid in exam.invigilators.items():
            if fid != user.id:
                continue
            students = [a for a in exam.allocations if a.get('room') == room]
            students.sort(key=lambda a: a.get('seat') or 0)
            duties.append({'exam': exam, 'room': room, 'students': students})
    return render_template('faculty/invigilation.html', duties=duties)
