"""Exam rooms.

A room belongs to a bhavan and is built from its shortcut, floor and room
number: RB + floor 1 + room 01 = RB-101.
"""

import re
from dataclasses import dataclass

from app.models.exam_bhavan import BhavanModel
from app.models.firestore import store

COLLECTION = 'exam_rooms'
_CODE = re.compile(r'^([A-Za-z]{2,6})-(\d{3,4})$')


@dataclass
class ExamRoom:
    id: int
    name: str
    capacity: int = 0
    is_active: bool = True
    building_code: str = ''
    building_name: str = ''
    floor: int = 0
    room_number: str = ''
    bhavan_active: bool = True

    @property
    def is_available(self):
        return self.is_active and self.bhavan_active


def _parse(name):
    match = _CODE.match(name or '')
    if not match:
        return '', '', 0, ''
    code = match.group(1).upper()
    digits = match.group(2)
    bhavan = BhavanModel.by_code(code)
    return (code, bhavan.name if bhavan else code,
            int(digits[0]), digits[1:])


def _from_row(row):
    name = row.get('name', '')
    code, bname, floor, room_no = _parse(name)
    bhavan = BhavanModel.by_code(code)
    return ExamRoom(
        id=row.get('id') or row.get('doc_id'),
        name=name,
        capacity=int(row.get('capacity') or 0),
        is_active=bool(row.get('is_active', True)),
        building_code=row.get('building_code') or code,
        building_name=row.get('building_name') or bname,
        floor=int(row.get('floor') or floor or 0),
        room_number=row.get('room_number') or room_no,
        bhavan_active=bool(bhavan.is_active) if bhavan else True,
    )


class RoomModel:
    @staticmethod
    def list_all():
        rows = [_from_row(r) for r in store.documents(COLLECTION)]
        rows.sort(key=lambda r: r.name)
        return rows

    @staticmethod
    def find(room_id):
        row = store.get(COLLECTION, room_id)
        return _from_row(row) if row else None

    @staticmethod
    def build_name(building_code, floor, room_number):
        code = (building_code or '').upper()
        try:
            floor = int(floor)
            room_number = int(room_number)
        except (TypeError, ValueError):
            raise ValueError('Floor and room number must be numbers.')
        if not code or floor < 1 or room_number < 1:
            raise ValueError('Choose a bhavan, floor and room number.')
        return f'{code}-{floor}{room_number:02d}'

    @staticmethod
    def create_from_parts(building_code, floor, room_number, capacity):
        bhavan = BhavanModel.by_code(building_code)
        if not bhavan:
            raise ValueError('Choose a bhavan.')
        if int(floor) > bhavan.floors:
            raise ValueError(f'{bhavan.name} has only {bhavan.floors} floors.')
        name = RoomModel.build_name(building_code, floor, room_number)
        if any(r.name == name for r in RoomModel.list_all()):
            raise ValueError(f'Room {name} already exists.')
        doc_id = store.next_id(COLLECTION)
        store.insert(COLLECTION, {
            'name': name, 'capacity': int(capacity or 0), 'is_active': True,
            'building_code': bhavan.code, 'building_name': bhavan.name,
            'floor': int(floor), 'room_number': str(int(room_number)).zfill(2),
        }, doc_id=doc_id)
        return doc_id

    # Kept for older callers: full room code in, room created.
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
        code, bname, floor, room_no = _parse(name)
        store.update(COLLECTION, room_id, {
            'name': name, 'capacity': int(capacity or 0),
            'is_active': bool(is_active), 'building_code': code,
            'building_name': bname, 'floor': floor,
            'room_number': room_no,
        })

    @staticmethod
    def delete(room_id):
        store.delete(COLLECTION, room_id)

    @staticmethod
    def toggle(room_id):
        room = RoomModel.find(room_id)
        if room:
            store.update(COLLECTION, room_id, {'is_active': not room.is_active})
