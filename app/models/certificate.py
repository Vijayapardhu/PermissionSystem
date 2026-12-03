"""Semester online-course certificates.

A proctor asks a proctor list to upload a certificate ("Agile Certificate",
semester 3-1, due 20 December). A class teacher can ask the classes they own,
and the HOD or an activity coordinator can ask a whole section, the department,
selected classes, or a roll list. Students see the round, upload their own copy,
and can replace it until the due date. The organiser then reads the audience as
submitted / missing and exports it to Excel.

Storage is the same document store the rest of the app uses, so the feature
works on SQLite locally and Firestore in production without a migration: the
two collections are created on first write.

Counts are never stored. They are derived from the audience roster and the
submission rows every time, because a stored count is a second truth that goes
stale the moment a student joins or leaves a list or class.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import List, Optional

from app.models.classes import (
    ClassModel, MemberModel, ProctorModel,
    KIND_CLASS, KIND_PROCTOR,
)
from app.models.firestore import store
from app.models.user import UserModel

REQUIREMENTS = 'certificate_requirements'
SUBMISSIONS = 'certificate_submissions'

# The college's semester labels. Kept here rather than free text so two
# organisers cannot create "3-1", "3.1" and "III-I" for the same term.
SEMESTERS = ('1-1', '1-2', '2-1', '2-2', '3-1', '3-2', '4-1', '4-2')

# Who was asked. PROCTOR is the original behaviour and the default for rows
# written before this field existed. CLASS is a taught class or several classes
# held together as one round. The last three are the broad audiences only an
# HOD or an activity coordinator may create.
AUDIENCE_PROCTOR = 'PROCTOR'
AUDIENCE_CLASS = 'CLASS'
AUDIENCE_SECTION = 'SECTION'
AUDIENCE_DEPARTMENT = 'DEPARTMENT'
AUDIENCE_CUSTOM = 'CUSTOM'
BROAD_AUDIENCES = (AUDIENCE_SECTION, AUDIENCE_DEPARTMENT, AUDIENCE_CUSTOM)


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

    # Audience. A proctor row keeps group_id; a class round keeps every selected
    # class in group_ids; the broad audiences use section_code, department or
    # roll_numbers. event_id links a coordinator's round to the activity that
    # gave them the authority to create it.
    audience_type: str = AUDIENCE_PROCTOR
    group_ids: List[int] = field(default_factory=list)
    section_code: Optional[str] = None
    department: Optional[str] = None
    roll_numbers: List[str] = field(default_factory=list)
    event_id: Optional[int] = None
    event_name: Optional[str] = None

    # Attached by the query helpers, not stored.
    groups: list = field(default_factory=list)
    audience_label: str = ''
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
        return f'Semester {self.semester}' if self.semester else 'Semester -'

    @property
    def group_label(self) -> str:
        label = self.audience_label or self.group_name or 'Proctor list'
        if self.group_section and self.audience_type == AUDIENCE_PROCTOR:
            label = f'{label} \u2013 {self.group_section}'
        return label

    @property
    def is_submitted(self) -> bool:
        return self.submission is not None

    @property
    def student_status(self) -> str:
        if self.submission is not None:
            return 'Submitted'
        return 'Overdue' if self.is_closed else 'Pending'

    @property
    def is_broad(self) -> bool:
        return self.audience_type in BROAD_AUDIENCES

    @property
    def class_count(self) -> int:
        return len(self.group_ids)

    @property
    def audience_key(self) -> tuple:
        """What makes two rounds the same audience.

        Used by the overall export to put every certificate for one class or
        one section on the same sheet. A proctor list keys on its group id; a
        class round keys on the whole set of classes, because two class rounds
        that share only one class are not the same audience.
        """
        if self.audience_type == AUDIENCE_CLASS:
            return (AUDIENCE_CLASS, tuple(sorted(self.group_ids)))
        if self.audience_type == AUDIENCE_SECTION:
            return (AUDIENCE_SECTION, (self.section_code or '').casefold())
        if self.audience_type == AUDIENCE_DEPARTMENT:
            return (AUDIENCE_DEPARTMENT, (self.department or '').casefold())
        if self.audience_type == AUDIENCE_CUSTOM:
            return (AUDIENCE_CUSTOM, tuple(sorted(self.roll_numbers)))
        return (AUDIENCE_PROCTOR, self.group_id)


@dataclass
class CertificateRow:
    """One student on the roster, with their submission if there is one."""

    roll_number: str
    student_name: str
    student_id: Optional[int]
    submission: Optional[CertificateSubmission] = None
    class_ids: List[int] = field(default_factory=list)
    class_names: str = ''

    @property
    def submitted(self) -> bool:
        return self.submission is not None

    @property
    def status_label(self) -> str:
        return 'Submitted' if self.submitted else 'Missing'

    @property
    def uploaded_label(self) -> str:
        if not self.submission or not self.submission.uploaded_at:
            return '-'
        return self.submission.uploaded_at.strftime('%d %b %Y, %I:%M %p')

    @property
    def filename(self) -> str:
        return self.submission.original_filename if self.submission else '-'

    @property
    def class_label(self) -> str:
        return self.class_names or '-'


class CertificateModel:
    """Requirements and submissions, read together with the roster."""

    # ---------- requirements ----------

    @staticmethod
    def create_for_groups(groups, faculty_id: int, title: str, semester: str,
                          instructions: str = '',
                          due_date: Optional[date] = None,
                          event_id: int = None,
                          event_name: str = None) -> list:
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
                'audience_type': AUDIENCE_PROCTOR,
                'event_id': event_id,
                'event_name': event_name,
            })
            created.append(_to_requirement(row, group))
        return created

    @staticmethod
    def create_for_classes(groups, faculty_id: int, title: str, semester: str,
                           instructions: str = '',
                           due_date: Optional[date] = None,
                           event_id: int = None,
                           event_name: str = None) -> CertificateRequirement:
        """Create one round covering one or more taught classes.

        One row, not one per class: a student who sits in two of the selected
        classes uploads once, and the main page reads the combined audience. The
        Excel export still splits the round class-wise, because that is how the
        department files it.
        """
        selected = [group for group in groups
                    if group is not None and not group.is_proctor_group]
        if not selected:
            raise ValueError('Certificates can only be created for a taught class.')
        group_ids = sorted({group.id for group in selected})
        years = {group.academic_year for group in selected if group.academic_year}
        row = store.insert(REQUIREMENTS, {
            'group_id': group_ids[0],
            'group_ids': group_ids,
            'faculty_id': faculty_id,
            'title': (title or '').strip(),
            'semester': semester,
            'academic_year': years.pop() if len(years) == 1 else None,
            'instructions': (instructions or '').strip() or None,
            'due_date': due_date,
            'audience_type': AUDIENCE_CLASS,
            'event_id': event_id,
            'event_name': event_name,
        })
        return _to_requirement(row)

    @staticmethod
    def create_for_section(section_code: str, faculty_id: int, title: str,
                           semester: str, instructions: str = '',
                           due_date: Optional[date] = None,
                           event_id: int = None,
                           event_name: str = None) -> CertificateRequirement:
        row = store.insert(REQUIREMENTS, {
            'group_id': 0,
            'faculty_id': faculty_id,
            'title': (title or '').strip(),
            'semester': semester,
            'academic_year': None,
            'instructions': (instructions or '').strip() or None,
            'due_date': due_date,
            'audience_type': AUDIENCE_SECTION,
            'section_code': (section_code or '').strip(),
            'event_id': event_id,
            'event_name': event_name,
        })
        return _to_requirement(row)

    @staticmethod
    def create_for_department(department: str, faculty_id: int, title: str,
                              semester: str, instructions: str = '',
                              due_date: Optional[date] = None,
                              event_id: int = None,
                              event_name: str = None) -> CertificateRequirement:
        row = store.insert(REQUIREMENTS, {
            'group_id': 0,
            'faculty_id': faculty_id,
            'title': (title or '').strip(),
            'semester': semester,
            'academic_year': None,
            'instructions': (instructions or '').strip() or None,
            'due_date': due_date,
            'audience_type': AUDIENCE_DEPARTMENT,
            'department': (department or 'CSE').strip() or 'CSE',
            'event_id': event_id,
            'event_name': event_name,
        })
        return _to_requirement(row)

    @staticmethod
    def create_for_custom(roll_numbers, faculty_id: int, title: str,
                          semester: str, instructions: str = '',
                          due_date: Optional[date] = None,
                          event_id: int = None,
                          event_name: str = None) -> CertificateRequirement:
        rolls = _normalise_rolls(roll_numbers)
        if not rolls:
            raise ValueError('The uploaded roll list is empty.')
        row = store.insert(REQUIREMENTS, {
            'group_id': 0,
            'faculty_id': faculty_id,
            'title': (title or '').strip(),
            'semester': semester,
            'academic_year': None,
            'instructions': (instructions or '').strip() or None,
            'due_date': due_date,
            'audience_type': AUDIENCE_CUSTOM,
            'roll_numbers': rolls,
            'event_id': event_id,
            'event_name': event_name,
        })
        return _to_requirement(row)

    @staticmethod
    def find_existing(group_id: int = None, title: str = '', semester: str = '',
                      audience_type: str = AUDIENCE_PROCTOR,
                      group_ids=None, section_code: str = None,
                      department: str = None, roll_numbers=None,
                      event_id: int = None):
        """A requirement with the same name, term and audience.

        The first three arguments keep the old proctor-list signature. The rest
        let the broader audiences refuse a duplicate without relying on a group
        id they do not have.
        """
        wanted = (title or '').strip().casefold()
        wanted_ids = {int(value) for value in (group_ids or []) if value}
        wanted_rolls = set(_normalise_rolls(roll_numbers or []))

        for row in store.documents(REQUIREMENTS):
            if (row.get('title') or '').strip().casefold() != wanted:
                continue
            if (row.get('semester') or '') != semester:
                continue
            if _row_audience_type(row) != audience_type:
                continue
            if audience_type == AUDIENCE_PROCTOR:
                if row.get('group_id') == group_id:
                    return _to_requirement(row)
                continue
            if (row.get('event_id') or None) != (event_id or None):
                continue
            if audience_type == AUDIENCE_CLASS:
                existing = {int(value) for value in
                            (row.get('group_ids') or [row.get('group_id')])
                            if value}
                if existing == wanted_ids:
                    return _to_requirement(row)
            elif audience_type == AUDIENCE_SECTION:
                if (row.get('section_code') or '').strip().casefold() == \
                        (section_code or '').strip().casefold():
                    return _to_requirement(row)
            elif audience_type == AUDIENCE_DEPARTMENT:
                if (row.get('department') or '').strip().casefold() == \
                        (department or '').strip().casefold():
                    return _to_requirement(row)
            elif audience_type == AUDIENCE_CUSTOM:
                existing = set(_normalise_rolls(row.get('roll_numbers') or []))
                if existing == wanted_rolls:
                    return _to_requirement(row)
        return None

    @staticmethod
    def find_by_id(requirement_id: int) -> Optional[CertificateRequirement]:
        row = store.get(REQUIREMENTS, requirement_id)
        if not row:
            return None
        requirement = _to_requirement(row)
        if not _attach_audience(requirement):
            return None
        _attach_roster_counts(requirement)
        return requirement

    @staticmethod
    def find_for_group(group_id: int) -> List[CertificateRequirement]:
        return _hydrate(store.documents(REQUIREMENTS, group_id=group_id))

    @staticmethod
    def find_for_term(semester: str,
                      academic_year: Optional[str]) -> List[CertificateRequirement]:
        """Every certificate for one term, for the overall export.

        Reading the term once is cheaper than asking the store per class, and
        the caller filters the small list by audience after the groups are
        attached.
        """
        rows = [
            row for row in store.documents(REQUIREMENTS)
            if (row.get('semester') or '') == semester
            and (row.get('academic_year') or '') == (academic_year or '')
        ]
        return _hydrate(rows)

    @staticmethod
    def find_for_faculty(faculty_id: int, is_hod: bool = False,
                         department: str = None) -> List[CertificateRequirement]:
        """Certificates this lecturer may read.

        A proctor list belongs to the list's owner, not the creator: when a list
        is handed over, the new owner must see the round and the old owner must
        stop seeing it. A class teacher sees every round that includes a class
        they own, including one a coordinator created for that class. The HOD
        sees every broad round as oversight.
        """
        proctor_ids = {
            group.id for group in
            ClassModel.find_for_faculty(faculty_id, kind=KIND_PROCTOR)
        }
        class_ids = {
            group.id for group in
            ClassModel.find_for_faculty(faculty_id, kind=KIND_CLASS)
        }

        attached = []
        for row in store.documents(REQUIREMENTS):
            requirement = _to_requirement(row)
            if not _attach_audience(requirement):
                continue
            if not _can_view(requirement, faculty_id, is_hod,
                             proctor_ids, class_ids):
                continue
            _attach_roster_counts(requirement)
            attached.append(requirement)
        attached.sort(key=lambda r: (_sort_key(r.created_at), r.id), reverse=True)
        return attached

    @staticmethod
    def find_for_student(student_id: int) -> List[CertificateRequirement]:
        """Every certificate this student's lists, classes or audiences cover.

        A student can be on more than one list, in more than one class, or in a
        department-wide round, so this is a union. Their submission is attached
        so the page can show "Submitted" without a second read per certificate.
        """
        student = UserModel.find_by_id(student_id)
        if student is None:
            return []
        groups = ClassModel.groups_for_student(student_id)

        attached = []
        for row in store.documents(REQUIREMENTS):
            requirement = _to_requirement(row)
            if not _attach_audience(requirement):
                continue
            if not _student_matches(requirement, student, groups):
                continue
            _attach_roster_counts(requirement)
            attached.append(requirement)

        submissions = {
            row.get('requirement_id'): _to_submission(row)
            for row in store.documents(SUBMISSIONS, student_id=student_id)
        }
        for requirement in attached:
            requirement.submission = submissions.get(requirement.id)

        attached.sort(key=lambda r: (
            _sort_key(r.due_date) or '9999', _sort_key(r.created_at), r.id))
        return attached

    @staticmethod
    def find_for_student_by_id(requirement_id: int,
                               student_id: int) -> Optional[CertificateRequirement]:
        """A requirement, only if this student is in its audience."""
        requirement = CertificateModel.find_by_id(requirement_id)
        if requirement is None:
            return None
        student = UserModel.find_by_id(student_id)
        if student is None:
            return None
        if not _student_matches(requirement, student,
                                ClassModel.groups_for_student(student_id)):
            return None

        submissions = {
            row.get('requirement_id'): _to_submission(row)
            for row in store.documents(SUBMISSIONS, student_id=student_id)
        }
        requirement.submission = submissions.get(requirement.id)
        return requirement

    @staticmethod
    def can_view(user, requirement: CertificateRequirement) -> bool:
        proctor_ids = {
            group.id for group in
            ClassModel.find_for_faculty(user.id, kind=KIND_PROCTOR)
        }
        class_ids = {
            group.id for group in
            ClassModel.find_for_faculty(user.id, kind=KIND_CLASS)
        }
        return _can_view(requirement, user.id, user.is_hod,
                         proctor_ids, class_ids)

    @staticmethod
    def can_manage(user, requirement: CertificateRequirement) -> bool:
        return _can_manage(requirement, user.id, user.is_hod)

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

        student = UserModel.find_by_id(student_id)
        if student is None or not _student_matches(
                requirement, student,
                ClassModel.groups_for_student(student_id)):
            raise ValueError('You are not in this certificate\'s audience.')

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
        """The whole audience, each row carrying its submission if any."""
        submissions = {
            row.get('student_id'): _to_submission(row)
            for row in store.documents(SUBMISSIONS,
                                       requirement_id=requirement.id)
        }
        rows = _audience_rows(requirement)
        for row in rows:
            row.submission = submissions.get(row.student_id)
        return rows

    @staticmethod
    def roster_for_group(requirement: CertificateRequirement,
                         group_id: int) -> List[CertificateRow]:
        """One class's slice of an audience, with this round's submissions.

        The class-wise Excel export uses this so a combined round still produces
        one sheet per class without asking the student to upload once per class.
        """
        submissions = {
            row.get('student_id'): _to_submission(row)
            for row in store.documents(SUBMISSIONS,
                                       requirement_id=requirement.id)
        }
        group = ClassModel.find_by_id(group_id)
        if group is None:
            return []
        rows = _class_rows(group)
        for row in rows:
            row.submission = submissions.get(row.student_id)
        return rows

    @staticmethod
    def class_breakdown(requirement: CertificateRequirement) -> List[dict]:
        """Per-class strength and submitted count for a class round."""
        if requirement.audience_type != AUDIENCE_CLASS:
            return []
        breakdown = []
        for group in requirement.groups:
            rows = CertificateModel.roster_for_group(requirement, group.id)
            teacher = UserModel.find_by_id(group.faculty_id)
            breakdown.append({
                'group': group,
                'teacher_name': teacher.name if teacher else '-',
                'members': len(rows),
                'submitted': sum(1 for row in rows if row.submitted),
                'missing': sum(1 for row in rows if not row.submitted),
            })
        return breakdown


def _hydrate(rows) -> List[CertificateRequirement]:
    """Attach audience details and submission counts to requirement rows."""
    requirements = [_to_requirement(row) for row in rows]
    attached = []
    for requirement in requirements:
        if not _attach_audience(requirement):
            continue
        _attach_roster_counts(requirement)
        attached.append(requirement)
    attached.sort(key=lambda r: (_sort_key(r.created_at), r.id), reverse=True)
    return attached


def _attach_audience(requirement: CertificateRequirement) -> bool:
    """Load the audience and give it a label. False when it has no roster left."""
    requirement.audience_type = requirement.audience_type or AUDIENCE_PROCTOR
    requirement.groups = []

    if requirement.audience_type == AUDIENCE_PROCTOR:
        group = ClassModel.find_by_id(requirement.group_id)
        if group is None or not group.is_proctor_group:
            return False
        requirement.groups = [group]
        requirement.group_name = group.name
        requirement.group_section = group.section_code
        requirement.audience_label = group.name
        return True

    if requirement.audience_type == AUDIENCE_CLASS:
        groups = [
            group for group in
            (ClassModel.find_by_id(group_id)
             for group_id in requirement.group_ids or [requirement.group_id])
            if group is not None and not group.is_proctor_group
        ]
        if not groups:
            return False
        requirement.groups = groups
        if len(groups) == 1:
            requirement.group_name = groups[0].name
            requirement.group_section = groups[0].section_code
            requirement.audience_label = _group_label(groups[0])
        else:
            requirement.group_name = f'{len(groups)} classes'
            requirement.group_section = None
            requirement.audience_label = f'{len(groups)} classes'
        return True

    if requirement.audience_type == AUDIENCE_SECTION:
        groups = ClassModel.find_by_section(requirement.section_code)
        if not groups:
            return False
        requirement.groups = groups
        label = f'Section {requirement.section_code}'
        requirement.group_name = label
        requirement.group_section = None
        requirement.audience_label = label
        return True

    if requirement.audience_type == AUDIENCE_DEPARTMENT:
        department = requirement.department or 'CSE'
        requirement.group_name = f'All {department} students'
        requirement.group_section = None
        requirement.audience_label = requirement.group_name
        return True

    if requirement.audience_type == AUDIENCE_CUSTOM:
        if not requirement.roll_numbers:
            return False
        requirement.group_name = 'Uploaded roll list'
        requirement.group_section = None
        requirement.audience_label = (
            f'Uploaded roll list ({len(requirement.roll_numbers)} students)')
        return True

    return False


def _attach_roster_counts(requirement: CertificateRequirement) -> None:
    """Count only submissions still in the audience.

    A student removed from a list or class keeps their submission row -- it is
    the record of what they sent -- but they are no longer part of the round.
    Counting rows alone would report more submitted than there are students.
    """
    rows = CertificateModel.roster(requirement)
    requirement.group_members = len(rows)
    requirement.submitted_count = sum(1 for row in rows if row.submitted)


def _audience_rows(requirement: CertificateRequirement) -> List[CertificateRow]:
    """The full roster for an audience, de-duplicated by student."""
    if requirement.audience_type == AUDIENCE_PROCTOR:
        return _class_rows(requirement.groups[0])

    if requirement.audience_type == AUDIENCE_CLASS:
        return _merge_class_rows(requirement.groups)

    if requirement.audience_type == AUDIENCE_SECTION:
        return _merge_class_rows(requirement.groups)

    if requirement.audience_type == AUDIENCE_DEPARTMENT:
        department = (requirement.department or 'CSE').strip().casefold()
        rows = []
        for student in UserModel.get_students():
            if (student.department or 'CSE').strip().casefold() != department:
                continue
            rows.append(CertificateRow(
                roll_number=(student.roll_number or '').upper(),
                student_name=student.name or 'Not provisioned',
                student_id=student.id,
            ))
        rows.sort(key=lambda row: (row.roll_number or '', row.student_id or 0))
        return rows

    if requirement.audience_type == AUDIENCE_CUSTOM:
        rows = []
        for roll in requirement.roll_numbers:
            student = UserModel.find_by_roll_number(roll)
            rows.append(CertificateRow(
                roll_number=roll,
                student_name=(student.name if student else 'Not provisioned'),
                student_id=student.id if student else None,
            ))
        return rows

    return []


def _class_rows(group) -> List[CertificateRow]:
    rows = []
    for member in MemberModel.find_by_class(group.id):
        rows.append(CertificateRow(
            roll_number=member.roll_number,
            student_name=member.student_name or 'Not provisioned',
            student_id=member.student_id,
            class_ids=[group.id],
            class_names=_group_label(group),
        ))
    return rows


def _merge_class_rows(groups) -> List[CertificateRow]:
    """Union several class rosters, keeping every class name on one row."""
    merged = {}
    for group in groups:
        for row in _class_rows(group):
            key = (('id', row.student_id) if row.student_id
                   else ('roll', (row.roll_number or '').upper()))
            if key not in merged:
                merged[key] = row
                continue
            existing = merged[key]
            if group.id not in existing.class_ids:
                existing.class_ids.append(group.id)
                existing.class_names = _join_labels(
                    existing.class_names, _group_label(group))
            if not existing.student_name or existing.student_name == 'Not provisioned':
                existing.student_name = row.student_name
    rows = list(merged.values())
    rows.sort(key=lambda row: ((row.roll_number or '').casefold(),
                               row.student_id or 0))
    return rows


def _join_labels(left: str, right: str) -> str:
    values = [value for value in (left, right) if value and value != '-']
    return '; '.join(dict.fromkeys(values))


def _group_label(group) -> str:
    section = (group.section_code or '').strip()
    return f'{group.name} - {section}' if section else group.name


def _student_matches(requirement: CertificateRequirement, student,
                     groups) -> bool:
    if requirement.audience_type == AUDIENCE_PROCTOR:
        return requirement.group_id in {group.id for group in groups}

    if requirement.audience_type == AUDIENCE_CLASS:
        return bool(set(requirement.group_ids) & {group.id for group in groups})

    if requirement.audience_type == AUDIENCE_SECTION:
        wanted = (requirement.section_code or '').strip().casefold()
        return any((group.section_code or '').strip().casefold() == wanted
                   for group in groups)

    if requirement.audience_type == AUDIENCE_DEPARTMENT:
        wanted = (requirement.department or 'CSE').strip().casefold()
        return (student.department or 'CSE').strip().casefold() == wanted

    if requirement.audience_type == AUDIENCE_CUSTOM:
        roll = (student.roll_number or '').strip().upper()
        return bool(roll) and roll in set(requirement.roll_numbers)

    return False


def _can_view(requirement: CertificateRequirement, faculty_id: int,
              is_hod: bool, proctor_ids: set, class_ids: set) -> bool:
    if is_hod and (requirement.is_broad or requirement.event_id):
        return True
    if requirement.faculty_id == faculty_id:
        return True
    if requirement.event_id and _is_coordinator(faculty_id, requirement.event_id):
        return True
    if requirement.audience_type == AUDIENCE_PROCTOR:
        return requirement.group_id in proctor_ids
    if requirement.audience_type == AUDIENCE_CLASS:
        return bool(set(requirement.group_ids) & class_ids)
    return False


def _can_manage(requirement: CertificateRequirement, faculty_id: int,
                is_hod: bool) -> bool:
    if is_hod and (requirement.is_broad or requirement.event_id):
        return True
    if requirement.faculty_id == faculty_id:
        return True
    if requirement.event_id and _is_coordinator(faculty_id, requirement.event_id):
        return True
    if requirement.audience_type == AUDIENCE_PROCTOR:
        groups = ClassModel.find_for_faculty(faculty_id, kind=KIND_PROCTOR)
        return requirement.group_id in {group.id for group in groups}
    if requirement.audience_type == AUDIENCE_CLASS and not requirement.event_id:
        # A combined round covers several classes; a single class teacher must
        # not be able to edit or delete the whole round for everyone else.
        if len(requirement.group_ids) > 1:
            return False
        groups = ClassModel.find_for_faculty(faculty_id, kind=KIND_CLASS)
        return bool(set(requirement.group_ids) & {group.id for group in groups})
    return False


def _is_coordinator(faculty_id: int, event_id: int) -> bool:
    from app.models.events import EventModel

    event = EventModel.find_by_id(event_id)
    if event is None:
        return False
    events = EventModel.list_all()
    by_id = {row.id: row for row in events}
    return EventModel.effective_coordinator(event, by_id) == faculty_id


def _row_audience_type(row) -> str:
    return (row.get('audience_type') or AUDIENCE_PROCTOR).upper()


def _normalise_rolls(values) -> List[str]:
    rolls = []
    for value in values or []:
        roll = str(value or '').strip().upper()
        if roll and roll not in rolls:
            rolls.append(roll)
    return rolls


def _to_requirement(row, group=None) -> CertificateRequirement:
    group_ids = row.get('group_ids') or []
    if not isinstance(group_ids, list):
        group_ids = [group_ids]
    group_ids = [int(value) for value in group_ids if value]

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
        audience_type=_row_audience_type(row),
        group_ids=group_ids or ([int(row['group_id'])] if row.get('group_id') else []),
        section_code=row.get('section_code'),
        department=row.get('department'),
        roll_numbers=_normalise_rolls(row.get('roll_numbers') or []),
        event_id=row.get('event_id'),
        event_name=row.get('event_name'),
    )
    if group is not None:
        requirement.groups = [group]
        requirement.group_name = group.name
        requirement.group_section = group.section_code
        requirement.audience_label = _group_label(group)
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
    'AUDIENCE_PROCTOR',
    'AUDIENCE_CLASS',
    'AUDIENCE_SECTION',
    'AUDIENCE_DEPARTMENT',
    'AUDIENCE_CUSTOM',
    'BROAD_AUDIENCES',
    'CertificateModel',
    'CertificateRequirement',
    'CertificateRow',
    'CertificateSubmission',
]
