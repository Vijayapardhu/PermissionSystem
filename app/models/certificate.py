"""Semester online-course certificates.

A proctor creates one certificate requirement for a proctor list ("Agile
Certificate", semester 3-1, due 20 December). Students on that list see it,
upload their own copy, and can replace it until the due date. The proctor then
reads the roster as submitted / missing and exports the same view to Excel.

Storage is the same document store the rest of the app uses, so the feature
works on SQLite locally and Firestore in production without a migration: the
two collections are created on first write.

Counts are never stored. They are derived from the roster and the submission
rows every time, because a stored count is a second truth that goes stale the
moment a student is added to or removed from the list.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import List, Optional

from app.models.classes import (
    ClassModel, MemberModel, ProctorModel, KIND_PROCTOR,
)
from app.models.firestore import store

REQUIREMENTS = 'certificate_requirements'
SUBMISSIONS = 'certificate_submissions'

# The college's semester labels. Kept here rather than free text so two
# proctors cannot create "3-1", "3.1" and "III-I" for the same term.
SEMESTERS = ('1-1', '1-2', '2-1', '2-2', '3-1', '3-2', '4-1', '4-2')


@dataclass
class CertificateSubmission:
    id: int
    requirement_id: int
    student_id: int
    original_filename: str
    stored_filename: str
    file_path: str
    file_type: str
    file_size: int
    uploaded_at: datetime

    @property
    def size_label(self) -> str:
        """Human-readable size, for the proctor's roster."""
        size = self.file_size or 0
        if size >= 1024 * 1024:
            return f'{size / (1024 * 1024):.1f} MB'
        return f'{max(1, size // 1024)} KB'


@dataclass
class CertificateRequirement:
    id: int
    group_id: int
    faculty_id: int
    title: str
    semester: str
    academic_year: Optional[str]
    instructions: Optional[str]
    due_date: Optional[date]
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    # Attached by the query helpers, not stored.
    group_name: str = ''
    group_section: Optional[str] = None
    group_members: int = 0
    submitted_count: int = 0
    # Only filled on the student's own list.
    submission: Optional[CertificateSubmission] = None

    @property
    def missing_count(self) -> int:
        return max(self.group_members - self.submitted_count, 0)

    @property
    def is_closed(self) -> bool:
        """True once the due date has passed.

        The due date is inclusive: a certificate due today can still be
        uploaded today.
        """
        return self.due_date is not None and date.today() > self.due_date

    @property
    def due_label(self) -> str:
        return self.due_date.strftime('%d %b %Y') if self.due_date else 'No due date'

    @property
    def semester_label(self) -> str:
        return f'Semester {self.semester}' if self.semester else 'Semester —'

    @property
    def group_label(self) -> str:
        label = self.group_name or 'Proctor list'
        if self.group_section:
            label = f'{label} · {self.group_section}'
        return label

    @property
    def is_submitted(self) -> bool:
        return self.submission is not None

    @property
    def student_status(self) -> str:
        if self.submission is not None:
            return 'Submitted'
        return 'Overdue' if self.is_closed else 'Pending'


@dataclass
class CertificateRow:
    """One student on the roster, with their submission if there is one."""

    roll_number: str
    student_name: str
    student_id: Optional[int]
    submission: Optional[CertificateSubmission] = None

    @property
    def submitted(self) -> bool:
        return self.submission is not None

    @property
    def status_label(self) -> str:
        return 'Submitted' if self.submitted else 'Missing'

    @property
    def uploaded_label(self) -> str:
        if not self.submission or not self.submission.uploaded_at:
            return '—'
        return self.submission.uploaded_at.strftime('%d %b %Y, %I:%M %p')

    @property
    def filename(self) -> str:
        return self.submission.original_filename if self.submission else '—'


class CertificateModel:
    """Requirements and submissions, read together with the roster."""

    # ---------- requirements ----------

    @staticmethod
    def create_for_groups(groups, faculty_id: int, title: str, semester: str,
                          instructions: str = '',
                          due_date: Optional[date] = None) -> list:
        """Create one requirement per selected proctor list.

        Separate rows rather than one row shared by several lists: each list has
        its own roster, its own missing count and its own Excel export, and a
        shared row would make removing a student from one list mark them missing
        on every other list the certificate covered.
        """
        created = []
        for group in groups:
            if not group.is_proctor_group:
                raise ValueError('Certificates can only be created for a proctor list.')
            row = store.insert(REQUIREMENTS, {
                'group_id': group.id,
                'faculty_id': faculty_id,
                'title': (title or '').strip(),
                'semester': semester,
                # Snapshot the year the group was created for. A list can be
                # reused next year; the certificate should still say which year
                # it belonged to.
                'academic_year': group.academic_year,
                'instructions': (instructions or '').strip() or None,
                'due_date': due_date,
            })
            created.append(_to_requirement(row, group))
        return created

    @staticmethod
    def find_existing(group_id: int, title: str, semester: str):
        """A requirement with the same name and term on the same list."""
        wanted = (title or '').strip().casefold()
        for row in store.documents(REQUIREMENTS, group_id=group_id):
            if (row.get('title') or '').strip().casefold() != wanted:
                continue
            if (row.get('semester') or '') != semester:
                continue
            return _to_requirement(row)
        return None

    @staticmethod
    def find_by_id(requirement_id: int) -> Optional[CertificateRequirement]:
        row = store.get(REQUIREMENTS, requirement_id)
        if not row:
            return None
        requirement = _to_requirement(row)
        group = ClassModel.find_by_id(requirement.group_id)
        if group is not None:
            _attach_group(requirement, group)
        _attach_roster_counts(requirement)
        return requirement

    @staticmethod
    def find_for_group(group_id: int) -> List[CertificateRequirement]:
        return _hydrate(store.documents(REQUIREMENTS, group_id=group_id))

    @staticmethod
    def find_for_faculty(faculty_id: int) -> List[CertificateRequirement]:
        """Certificates on the proctor lists this faculty currently owns.

        Ownership is the list's, not the creator's: when a list is handed to
        another lecturer, the new owner must see the round and the old owner
        must stop seeing it. ``faculty_id`` on the row is kept as the record of
        who created it, not as the access rule.
        """
        groups = ClassModel.find_for_faculty(faculty_id, kind=KIND_PROCTOR)
        group_ids = {group.id for group in groups}
        if not group_ids:
            return []
        rows = [row for row in store.documents(REQUIREMENTS)
                if row.get('group_id') in group_ids]
        return _hydrate(rows)

    @staticmethod
    def find_for_student(student_id: int) -> List[CertificateRequirement]:
        """Every certificate on a proctor list this student belongs to.

        A student can be on more than one list, so this is a union rather than
        the first list. Their submission is attached so the page can show
        "Submitted" without a second read per certificate.
        """
        groups = ProctorModel.groups_for_student(student_id)
        if not groups:
            return []

        group_ids = {group.id for group in groups}
        rows = [row for row in store.documents(REQUIREMENTS)
                if row.get('group_id') in group_ids]
        requirements = _hydrate(rows)

        submissions = {
            row.get('requirement_id'): _to_submission(row)
            for row in store.documents(SUBMISSIONS, student_id=student_id)
        }
        for requirement in requirements:
            requirement.submission = submissions.get(requirement.id)

        requirements.sort(key=lambda r: (
            _sort_key(r.due_date) or '9999', _sort_key(r.created_at), r.id))
        return requirements

    @staticmethod
    def find_for_student_by_id(requirement_id: int,
                               student_id: int) -> Optional[CertificateRequirement]:
        """A requirement, only if this student is on its proctor list."""
        requirement = CertificateModel.find_by_id(requirement_id)
        if requirement is None:
            return None
        allowed = {group.id for group in ProctorModel.groups_for_student(student_id)}
        if requirement.group_id not in allowed:
            return None
        submissions = {
            row.get('requirement_id'): _to_submission(row)
            for row in store.documents(SUBMISSIONS, student_id=student_id)
        }
        requirement.submission = submissions.get(requirement.id)
        return requirement

    @staticmethod
    def update(requirement_id: int, title: str, semester: str,
               instructions: str = '', due_date: Optional[date] = None) -> bool:
        return store.update(REQUIREMENTS, requirement_id, {
            'title': (title or '').strip(),
            'semester': semester,
            'instructions': (instructions or '').strip() or None,
            'due_date': due_date,
        })

    @staticmethod
    def delete(requirement_id: int) -> bool:
        """Delete a requirement. The caller must confirm it has no submissions."""
        return store.delete(REQUIREMENTS, requirement_id)

    # ---------- submissions ----------

    @staticmethod
    def find_submission(requirement_id: int,
                        student_id: int) -> Optional[CertificateSubmission]:
        for row in store.documents(SUBMISSIONS, requirement_id=requirement_id,
                                   student_id=student_id):
            return _to_submission(row)
        return None

    @staticmethod
    def find_submission_by_id(submission_id: int) -> Optional[CertificateSubmission]:
        row = store.get(SUBMISSIONS, submission_id)
        return _to_submission(row) if row else None

    @staticmethod
    def submission_count(requirement_id: int) -> int:
        return len(store.documents(SUBMISSIONS, requirement_id=requirement_id))

    @staticmethod
    def save_submission(requirement_id: int, student_id: int, metadata: dict):
        """Create or replace this student's submission.

        Returns ``(submission, old_file_path)``. The caller deletes the old
        object after the row has been written, so a storage failure cannot leave
        the database pointing at a file that was already removed.
        """
        requirement = CertificateModel.find_by_id(requirement_id)
        if requirement is None:
            raise ValueError('That certificate no longer exists.')

        roster_ids = {
            member.student_id for member in MemberModel.find_by_class(
                requirement.group_id)
            if member.student_id
        }
        if student_id not in roster_ids:
            raise ValueError('You are not on this proctor list.')

        existing = CertificateModel.find_submission(requirement_id, student_id)
        fields = {
            'requirement_id': requirement_id,
            'student_id': student_id,
            'original_filename': metadata.get('original_filename') or '',
            'stored_filename': metadata.get('stored_filename') or '',
            'file_path': metadata.get('file_path') or '',
            'file_type': metadata.get('file_type') or '',
            'file_size': metadata.get('file_size') or 0,
        }

        if existing is not None:
            fields['uploaded_at'] = datetime.now(timezone.utc)
            store.update(SUBMISSIONS, existing.id, fields)
            return (CertificateModel.find_submission(requirement_id, student_id),
                    existing.file_path)

        row = store.insert(SUBMISSIONS, fields, timestamps=('uploaded_at',))
        return _to_submission(row), None

    # ---------- roster and counts ----------

    @staticmethod
    def roster(requirement: CertificateRequirement) -> List[CertificateRow]:
        """The whole proctor list, each row carrying its submission if any."""
        submissions = {
            row.get('student_id'): _to_submission(row)
            for row in store.documents(SUBMISSIONS,
                                       requirement_id=requirement.id)
        }
        rows = []
        for member in MemberModel.find_by_class(requirement.group_id):
            rows.append(CertificateRow(
                roll_number=member.roll_number,
                student_name=member.student_name or 'Not provisioned',
                student_id=member.student_id,
                submission=submissions.get(member.student_id),
            ))
        return rows


def _hydrate(rows) -> List[CertificateRequirement]:
    """Attach group details and submission counts to requirement rows."""
    requirements = [_to_requirement(row) for row in rows]
    attached = []
    for requirement in requirements:
        group = ClassModel.find_by_id(requirement.group_id)
        # A requirement whose list was deleted is not shown: there is no roster
        # left to measure it against, and it is not something anybody can act on.
        if group is None or not group.is_proctor_group:
            continue
        _attach_group(requirement, group)
        _attach_roster_counts(requirement)
        attached.append(requirement)
    attached.sort(key=lambda r: (_sort_key(r.created_at), r.id), reverse=True)
    return attached


def _attach_group(requirement: CertificateRequirement, group) -> None:
    requirement.group_name = group.name
    requirement.group_section = group.section_code
    requirement.group_members = group.member_count


def _attach_roster_counts(requirement: CertificateRequirement) -> None:
    """Count only submissions still on the list.

    A student removed from the proctor list keeps their submission row -- it is
    the record of what they sent -- but they are no longer part of the round.
    Counting rows alone would report more submitted than there are students.
    """
    rows = CertificateModel.roster(requirement)
    requirement.group_members = len(rows)
    requirement.submitted_count = sum(1 for row in rows if row.submitted)


def _to_requirement(row, group=None) -> CertificateRequirement:
    requirement = CertificateRequirement(
        id=int(row['id']),
        group_id=int(row.get('group_id') or 0),
        faculty_id=int(row.get('faculty_id') or 0),
        title=row.get('title') or '',
        semester=row.get('semester') or '',
        academic_year=row.get('academic_year'),
        instructions=row.get('instructions'),
        due_date=row.get('due_date'),
        created_at=row.get('created_at'),
        updated_at=row.get('updated_at'),
    )
    if group is not None:
        _attach_group(requirement, group)
    return requirement


def _to_submission(row) -> CertificateSubmission:
    return CertificateSubmission(
        id=int(row['id']),
        requirement_id=int(row.get('requirement_id') or 0),
        student_id=int(row.get('student_id') or 0),
        original_filename=row.get('original_filename') or '',
        stored_filename=row.get('stored_filename') or '',
        file_path=row.get('file_path') or '',
        file_type=row.get('file_type') or '',
        file_size=row.get('file_size') or 0,
        uploaded_at=row.get('uploaded_at'),
    )


def _sort_key(value) -> str:
    return value.isoformat() if hasattr(value, 'isoformat') else str(value or '')


__all__ = [
    'SEMESTERS',
    'CertificateModel',
    'CertificateRequirement',
    'CertificateRow',
    'CertificateSubmission',
]
