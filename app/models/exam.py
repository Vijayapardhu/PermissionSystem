"""Exam cell scheduling, seating and invigilation."""

from dataclasses import dataclass, field
from typing import List, Optional

from app.models.firestore import store
from app.models.user import UserModel


@dataclass
class Exam:
    id: int
    subject: str
    exam_type: str
    exam_date: str
    session: str
    semester: str
    academic_year: str = ''
    name: str = ''
    status: str = 'draft'
    group_id: Optional[int] = None
    start_time: str = ''
    end_time: str = ''
    rooms: list = field(default_factory=list)
    allocations: list = field(default_factory=list)
    invigilators: dict = field(default_factory=dict)
    email_log: list = field(default_factory=list)


def session_code(exam):
    """Return FN or AN for an exam.

    New exams store FN/AN directly. Legacy rows store a start-end range such
    as ``9:30-12:30``; the start hour decides the session (before noon is FN,
    and hours below 8 are read as afternoon).
    """
    raw = (getattr(exam, 'session', '') or '').strip().upper()
    if raw in ('FN', 'AN'):
        return raw
    start = raw.split('-')[0].strip()
    try:
        hour = int(start.split(':')[0])
    except (ValueError, IndexError):
        return 'FN'
    if hour < 8:
        hour += 12
    return 'FN' if hour < 12 else 'AN'


def exam_slot(exam):
    """A group slot key: ``YYYY-MM-DD|FN`` or ``YYYY-MM-DD|AN``."""
    return f'{getattr(exam, "exam_date", "")}|{session_code(exam)}'



class ExamModel:
    COLLECTION = 'exams'

    @staticmethod
    def create(subject, exam_type, exam_date, session, semester, academic_year='',
               name='', group_id=None, start_time='', end_time=''):
        doc_id = store.next_id(ExamModel.COLLECTION)
        store.insert(ExamModel.COLLECTION, {
            'name': (name or '').strip(),
            'subject': subject.strip(),
            'exam_type': exam_type,
            'exam_date': exam_date,
            'session': session,
            'semester': semester,
            'academic_year': academic_year,
            'status': 'draft',
            'group_id': group_id,
            'start_time': (start_time or '').strip(),
            'end_time': (end_time or '').strip(),
            'rooms': [],
            'allocations': [],
            'invigilators': {},
            'email_log': [],
        }, doc_id=doc_id)
        return doc_id

    @staticmethod
    def find_by_id(exam_id):
        row = store.get(ExamModel.COLLECTION, exam_id)
        if not row:
            return None
        return Exam(
            id=exam_id,
            name=row.get('name', ''),
            subject=row.get('subject', ''),
            exam_type=row.get('exam_type', ''),
            exam_date=row.get('exam_date', ''),
            session=row.get('session', ''),
            semester=row.get('semester', ''),
            academic_year=row.get('academic_year', ''),
            status=row.get('status', 'draft'),
            group_id=row.get('group_id'),
            start_time=row.get('start_time', ''),
            end_time=row.get('end_time', ''),
            rooms=row.get('rooms', []),
            allocations=row.get('allocations', []),
            invigilators=row.get('invigilators', {}),
            email_log=row.get('email_log', []),
        )

    @staticmethod
    def list_all():
        out = []
        for row in store.documents(ExamModel.COLLECTION):
            out.append(Exam(
                id=row.get('id') or row.get('doc_id'),
                name=row.get('name', ''),
                subject=row.get('subject', ''),
                exam_type=row.get('exam_type', ''),
                exam_date=row.get('exam_date', ''),
                session=row.get('session', ''),
                semester=row.get('semester', ''),
                academic_year=row.get('academic_year', ''),
                status=row.get('status', 'draft'),
                group_id=row.get('group_id'),
                start_time=row.get('start_time', ''),
                end_time=row.get('end_time', ''),
                rooms=row.get('rooms', []),
                allocations=row.get('allocations', []),
                invigilators=row.get('invigilators', {}),
                email_log=row.get('email_log', []),
            ))
        out.sort(key=lambda e: (e.exam_date, e.session))
        return out

    @staticmethod
    def save(exam):
        store.update(ExamModel.COLLECTION, exam.id, {
            'name': exam.name,
            'subject': exam.subject,
            'exam_type': exam.exam_type,
            'exam_date': exam.exam_date,
            'session': exam.session,
            'semester': exam.semester,
            'academic_year': exam.academic_year,
            'status': exam.status,
            'group_id': exam.group_id,
            'start_time': exam.start_time,
            'end_time': exam.end_time,
            'rooms': exam.rooms,
            'allocations': exam.allocations,
            'invigilators': exam.invigilators,
            'email_log': exam.email_log,
        })

    @staticmethod
    def allocate(exam, room_specs):
        """Allocate active students in roll order across rooms by capacity."""
        students = sorted(
            [s for s in UserModel.get_students() if s.roll_number],
            key=lambda s: s.roll_number or '')
        rooms = []
        for spec in room_specs:
            rooms.append({'name': spec['name'], 'capacity': int(spec['capacity'])})
        allocations = []
        idx = 0
        for room in rooms:
            chunk = students[idx:idx + room['capacity']]
            idx += len(chunk)
            for seat, student in enumerate(chunk, 1):
                allocations.append({
                    'student_id': student.id,
                    'roll_number': student.roll_number,
                    'name': student.name,
                    'room': room['name'],
                    'seat': seat,
                })
        exam.rooms = rooms
        exam.allocations = allocations
        ExamModel.save(exam)
        return allocations

    @staticmethod
    def room_ranges(exam):
        ranges = []
        for room in exam.rooms:
            rows = [a for a in exam.allocations if a.get('room') == room['name']]
            rows.sort(key=lambda a: a.get('roll_number') or '')
            if rows:
                ranges.append({
                    'room': room['name'],
                    'from': rows[0]['roll_number'],
                    'to': rows[-1]['roll_number'],
                    'total': len(rows),
                })
        return ranges
