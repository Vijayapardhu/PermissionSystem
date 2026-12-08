"""Exam groups.

An exam group is one named sitting (for example ``Mid Intermediate 1``) that
holds several subject exams. Every exam in the group keeps its own date and
start/end time; the start time decides the FN (forenoon) or AN (afternoon)
session. Rooms are chosen once for the group and invigilators are selected
for the group, then assigned to rooms per session with no faculty repeating a
room inside the same group.
"""

import random
from dataclasses import dataclass, field

from app.models.exam import ExamModel, exam_slot
from app.models.firestore import store

COLLECTION = 'exam_groups'


@dataclass
class ExamGroup:
    id: int
    name: str
    exam_type: str = 'Internal'
    semester: str = ''
    academic_year: str = ''
    room_ids: list = field(default_factory=list)
    duty: dict = field(default_factory=dict)
    assignments: dict = field(default_factory=dict)
    created_by: int = 0

    def exams(self):
        return [e for e in ExamModel.list_all() if e.group_id == self.id]

    def slots(self):
        keys = []
        for exam in self.exams():
            key = exam_slot(exam)
            if key not in keys:
                keys.append(key)
        keys.sort(key=lambda k: (k.split('|')[0], 0 if k.endswith('FN') else 1))
        return keys

    @staticmethod
    def slot_label(slot):
        day, part = slot.split('|')
        return f'{day} {part}'

    def students_in(self, slot, room):
        total = 0
        for exam in self.exams():
            if exam_slot(exam) != slot:
                continue
            total += sum(1 for a in exam.allocations if a.get('room') == room)
        return total

    def required(self, slot, room):
        """Two invigilators when the room holds 30 or more students."""
        return 2 if self.students_in(slot, room) >= 30 else 1

    def assigned(self, slot, room):
        return list((self.assignments.get(slot) or {}).get(room) or [])

    def faculty_slots(self, faculty_id):
        return list((self.duty or {}).get(str(faculty_id)) or [])

    def has_duty(self, faculty_id):
        return str(faculty_id) in (self.duty or {})


class ExamGroupModel:
    COLLECTION = 'exam_groups'

    @staticmethod
    def _from_row(row):
        return ExamGroup(
            id=row.get('id') or row.get('doc_id'),
            name=row.get('name', ''),
            exam_type=row.get('exam_type', ''),
            semester=row.get('semester', ''),
            academic_year=row.get('academic_year', ''),
            room_ids=list(row.get('room_ids') or []),
            duty=dict(row.get('duty') or {}),
            assignments=dict(row.get('assignments') or {}),
            created_by=row.get('created_by') or 0,
        )

    @staticmethod
    def create(name, exam_type, semester, academic_year, room_ids, created_by=0):
        doc_id = store.next_id(ExamGroupModel.COLLECTION)
        store.insert(ExamGroupModel.COLLECTION, {
            'name': (name or '').strip(),
            'exam_type': exam_type,
            'semester': semester,
            'academic_year': academic_year,
            'room_ids': list(room_ids or []),
            'duty': {},
            'assignments': {},
            'created_by': created_by,
        }, doc_id=doc_id)
        return doc_id

    @staticmethod
    def find(group_id):
        row = store.get(ExamGroupModel.COLLECTION, group_id)
        return ExamGroupModel._from_row(row) if row else None

    @staticmethod
    def list_all():
        groups = [ExamGroupModel._from_row(r)
                  for r in store.documents(ExamGroupModel.COLLECTION)]
        groups.sort(key=lambda g: (g.name.lower(), g.id))
        return groups

    @staticmethod
    def save(group):
        store.update(ExamGroupModel.COLLECTION, group.id, {
            'name': group.name,
            'exam_type': group.exam_type,
            'semester': group.semester,
            'academic_year': group.academic_year,
            'room_ids': group.room_ids,
            'duty': group.duty,
            'assignments': group.assignments,
        })

    @staticmethod
    def delete(group):
        for exam in group.exams():
            store.delete(ExamModel.COLLECTION, exam.id)
        store.delete(ExamGroupModel.COLLECTION, group.id)

    @staticmethod
    def busy_elsewhere(faculty_id, slot, group_id):
        """True when the faculty already invigilates this slot in another group."""
        for other in ExamGroupModel.list_all():
            if other.id == group_id:
                continue
            for ids in (other.assignments.get(slot) or {}).values():
                if faculty_id in (ids or []):
                    return True
        for exam in ExamModel.list_all():
            if exam.group_id and exam.group_id == group_id:
                continue
            if exam_slot(exam) == slot and faculty_id in (exam.invigilators or {}).values():
                return True
        return False

    @staticmethod
    def clashing_slots(group, faculty_id, slots):
        return [s for s in slots
                if ExamGroupModel.busy_elsewhere(faculty_id, s, group.id)]

    @staticmethod
    def available(group, faculty_list):
        """Faculty not yet selected who are free for at least one group slot."""
        out = []
        slots = group.slots()
        for person in faculty_list:
            if group.has_duty(person.id):
                continue
            free = [s for s in slots
                    if not ExamGroupModel.busy_elsewhere(person.id, s, group.id)]
            if free:
                out.append({'user': person, 'free': free})
        return out

    @staticmethod
    def assign(group):
        """Assign selected faculty to rooms for every slot.

        A faculty member takes at most one room per slot and never the same
        room twice inside the group. Rooms needing two invigilators are filled
        first. Returns a list of human readable shortfalls.
        """
        slots = group.slots()
        duty = {}
        for fid, marks in (group.duty or {}).items():
            try:
                duty[int(fid)] = set(marks or [])
            except (TypeError, ValueError):
                continue
        history = {}
        result = {}
        warnings = []
        for slot in slots:
            pool = [fid for fid, marks in duty.items() if slot in marks]
            pool = [fid for fid in pool
                    if not ExamGroupModel.busy_elsewhere(fid, slot, group.id)]
            random.shuffle(pool)
            used = set()
            rooms = sorted(group.room_ids,
                           key=lambda room: -group.required(slot, room))
            slot_map = {}
            for room in rooms:
                need = group.required(slot, room)
                picks = []
                for fid in pool:
                    if fid in used:
                        continue
                    if room in history.get(fid, set()):
                        continue
                    picks.append(fid)
                    if len(picks) >= need:
                        break
                if len(picks) < need:
                    warnings.append(
                        f'{ExamGroup.slot_label(slot)} - {room}: needs {need}, '
                        f'got {len(picks)}')
                for fid in picks:
                    used.add(fid)
                    history.setdefault(fid, set()).add(room)
                slot_map[room] = picks
            result[slot] = slot_map
        group.assignments = result
        return warnings

    @staticmethod
    def ensure_legacy():
        """Wrap exams created before groups existed in a group of their own."""
        wrapped = 0
        for exam in ExamModel.list_all():
            if exam.group_id:
                continue
            group_id = ExamGroupModel.create(
                exam.name or exam.subject,
                exam.exam_type or 'Internal',
                exam.semester,
                exam.academic_year,
                [r.get('name') for r in (exam.rooms or []) if r.get('name')],
                created_by=0,
            )
            exam.group_id = group_id
            ExamModel.save(exam)
            group = ExamGroupModel.find(group_id)
            slot = exam_slot(exam)
            for room, fid in (exam.invigilators or {}).items():
                key = str(fid)
                group.duty.setdefault(key, [])
                if slot not in group.duty[key]:
                    group.duty[key].append(slot)
                group.assignments.setdefault(slot, {})[room] = [fid]
            ExamGroupModel.save(group)
            wrapped += 1
        return wrapped
