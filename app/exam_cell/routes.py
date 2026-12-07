from flask import Blueprint, flash, redirect, render_template, request, url_for

from app.models import UserRole
from app.models.exam import ExamModel
from app.models.user import UserModel
from app.permissions.pages import permission_required
from app.utils.email import _send
from app.utils.security import current_user

exam_cell_bp = Blueprint('exam_cell', __name__, url_prefix='/exam-cell')


@exam_cell_bp.route('/')
@permission_required('exam_cell.dashboard')
def dashboard():
    exams = ExamModel.list_all()
    stats = {
        'total': len(exams),
        'draft': sum(1 for e in exams if e.status == 'draft'),
        'finalized': sum(1 for e in exams if e.status == 'finalized'),
    }
    return render_template('exam_cell/dashboard.html', exams=exams, stats=stats)


@exam_cell_bp.route('/exams/create', methods=['GET', 'POST'])
@permission_required('exam_cell.create_exam')
def create_exam():
    if request.method == 'POST':
        exam_id = ExamModel.create(
            request.form.get('subject', ''),
            request.form.get('exam_type', 'internal'),
            request.form.get('exam_date', ''),
            request.form.get('session', ''),
            request.form.get('semester', ''),
            request.form.get('academic_year', ''),
        )
        flash('Exam created. Allocate students and assign invigilators.', 'success')
        return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))
    return redirect(url_for('exam_cell.dashboard'))


@exam_cell_bp.route('/exams/<int:exam_id>')
@permission_required('exam_cell.dashboard')
def exam_detail(exam_id):
    exam = ExamModel.find_by_id(exam_id)
    if not exam:
        flash('Exam not found.', 'danger')
        return redirect(url_for('exam_cell.dashboard'))
    lecturers = UserModel.get_lecturers()
    ranges = ExamModel.room_ranges(exam)
    return render_template('exam_cell/exam_detail.html', exam=exam,
                           ranges=ranges, lecturers=lecturers)


@exam_cell_bp.route('/exams/<int:exam_id>/allocate', methods=['POST'])
@permission_required('exam_cell.create_exam')
def allocate(exam_id):
    exam = ExamModel.find_by_id(exam_id)
    if not exam:
        return redirect(url_for('exam_cell.dashboard'))
    specs = []
    for line in (request.form.get('rooms') or '').splitlines():
        if ',' not in line:
            continue
        name, cap = line.split(',', 1)
        if name.strip() and cap.strip().isdigit() and int(cap) > 0:
            specs.append({'name': name.strip(), 'capacity': int(cap)})
    if not specs:
        flash('Add at least one room with capacity.', 'danger')
        return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))
    ExamModel.allocate(exam, specs)
    flash('Students allocated by roll order.', 'success')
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
        exam.invigilators[room] = int(faculty_id)
        ExamModel.save(exam)
        flash('Invigilator assigned.', 'success')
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
    exam.status = 'finalized'
    exam.email_log.append({'sent': sent})
    ExamModel.save(exam)
    flash(f'Exam finalized. {sent} email(s) sent.', 'success')
    return redirect(url_for('exam_cell.exam_detail', exam_id=exam_id))
