"""Exam rooms.

Room codes carry their building and floor: RB-101 is building RB, first floor,
room 1; JWB-112 is James Watt Bhavan, first floor, room 12.
"""

import re
from dataclasses import dataclass

from app.models.firestore import store

COLLECTION = 'exam_rooms'
BUILDINGS = {
    'RB': 'Raman Bhavan',
    'JWB': 'James Watt Bhavan',
}
_CODE = re.compile(r'^([A-Za-z]+)-(\d{3,4})$')


@dataclass
class ExamRoom:
    id: int
    name: str
    capacity: int = 0
    is_active: bool = True

    @property
    def building_code(self):
        match = _CODE.match(self.name or '')
        return match.group(1).upper() if match else ''

    @property
    def building_name(self):
        return BUILDINGS.get(self.building_code, self.building_code)

    @property
    def floor(self):
        match = _CODE.match(self.name or '')
        return int(match.group(2)[0]) if match else 0

    @property
    def room_number(self):
        match = _CODE.match(self.name or '')
        return match.group(2)[1:] if match else ''


class RoomModel:
    @staticmethod
    def list_all():
        rows = [ExamRoom(id=r.get('id') or r.get('doc_id'),
                         name=r.get('name', ''),
                         capacity=int(r.get('capacity') or 0),
                         is_active=bool(r.get('is_active', True)))
                for r in store.documents(COLLECTION)]
        rows.sort(key=lambda r: r.name)
        return rows

    @staticmethod
    def find(room_id):
        row = store.get(COLLECTION, room_id)
        if not row:
            return None
        return ExamRoom(id=row.get('id') or row.get('doc_id'),
                        name=row.get('name', ''),
                        capacity=int(row.get('capacity') or 0),
                        is_active=bool(row.get('is_active', True)))

    @staticmethod
    def create(name, capacity):
        name = (name or '').strip().upper()
        if not _CODE.match(name):
            raise ValueError('Room name must look like RB-101 or JWB-112.')
        doc_id = store.next_id(COLLECTION)
        store.insert(COLLECTION, {'name': name, 'capacity': int(capacity or 0),
                                  'is_active': True}, doc_id=doc_id)
        return doc_id

    @staticmethod
    def update(room_id, name, capacity, is_active=True):
        name = (name or '').strip().upper()
        if not _CODE.match(name):
            raise ValueError('Room name must look like RB-101 or JWB-112.')
        store.update(COLLECTION, room_id, {'name': name,
                                           'capacity': int(capacity or 0),
                                           'is_active': bool(is_active)})

    @staticmethod
    def delete(room_id):
        store.delete(COLLECTION, room_id)

    @staticmethod
    def toggle(room_id):
        room = RoomModel.find(room_id)
        if room:
            store.update(COLLECTION, room_id, {'is_active': not room.is_active})
