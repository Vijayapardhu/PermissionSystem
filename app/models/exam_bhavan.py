"""Exam bhavans (buildings) and their room-code shortcuts.

A bhavan has a name, a short code used in room numbers (RB, JWB) and the
number of floors. Rooms are created by picking a bhavan, a floor and a room
number, so the code is never typed by hand.
"""

import re
from dataclasses import dataclass

from app.models.firestore import store

COLLECTION = 'exam_bhavans'
_CODE = re.compile(r'^[A-Z]{2,6}$')


@dataclass
class Bhavan:
    id: int
    name: str
    code: str
    floors: int = 1
    is_active: bool = True


class BhavanModel:
    @staticmethod
    def list_all(active_only=False):
        rows = [Bhavan(id=r.get('id') or r.get('doc_id'),
                       name=r.get('name', ''),
                       code=(r.get('code') or '').upper(),
                       floors=int(r.get('floors') or 1),
                       is_active=bool(r.get('is_active', True)))
                for r in store.documents(COLLECTION)]
        rows.sort(key=lambda r: r.code)
        return [r for r in rows if r.is_active] if active_only else rows

    @staticmethod
    def find(bhavan_id):
        row = store.get(COLLECTION, bhavan_id)
        if not row:
            return None
        return Bhavan(id=row.get('id') or row.get('doc_id'),
                      name=row.get('name', ''),
                      code=(row.get('code') or '').upper(),
                      floors=int(row.get('floors') or 1),
                      is_active=bool(row.get('is_active', True)))

    @staticmethod
    def by_code(code):
        code = (code or '').upper()
        for row in BhavanModel.list_all():
            if row.code == code:
                return row
        return None

    @staticmethod
    def ensure_defaults():
        if not BhavanModel.list_all():
            store.insert(COLLECTION, {'name': 'Ramanujan Bhavan', 'code': 'RB',
                                      'floors': 4, 'is_active': True})
            store.insert(COLLECTION, {'name': 'James Watt Bhavan', 'code': 'JWB',
                                      'floors': 3, 'is_active': True})
        for row in BhavanModel.list_all():
            if row.code == 'RB' and row.name == 'Raman Bhavan':
                store.update(COLLECTION, row.id, {'name': 'Ramanujan Bhavan'})
                for room in store.documents('exam_rooms'):
                    if (room.get('building_code') == 'RB'
                            or (room.get('name') or '').startswith('RB-')):
                        store.update('exam_rooms', room.get('id') or room.get('doc_id'),
                                     {'building_name': 'Ramanujan Bhavan'})

    @staticmethod
    def create(name, code, floors):
        name = (name or '').strip()
        code = (code or '').strip().upper()
        if not name:
            raise ValueError('Bhavan name is required.')
        if not _CODE.match(code):
            raise ValueError('Shortcut must be 2-6 letters, for example RB or JWB.')
        if BhavanModel.by_code(code):
            raise ValueError(f'Shortcut {code} is already used.')
        doc_id = store.next_id(COLLECTION)
        store.insert(COLLECTION, {'name': name, 'code': code,
                                  'floors': max(1, int(floors or 1)),
                                  'is_active': True}, doc_id=doc_id)
        return doc_id

    @staticmethod
    def update(bhavan_id, name, code, floors, is_active=True):
        name = (name or '').strip()
        code = (code or '').strip().upper()
        if not name:
            raise ValueError('Bhavan name is required.')
        if not _CODE.match(code):
            raise ValueError('Shortcut must be 2-6 letters, for example RB or JWB.')
        other = BhavanModel.by_code(code)
        if other and int(other.id) != int(bhavan_id):
            raise ValueError(f'Shortcut {code} is already used.')
        store.update(COLLECTION, bhavan_id, {
            'name': name, 'code': code,
            'floors': max(1, int(floors or 1)),
            'is_active': bool(is_active),
        })

    @staticmethod
    def toggle(bhavan_id):
        row = BhavanModel.find(bhavan_id)
        if not row:
            return
        new_state = not row.is_active
        store.update(COLLECTION, bhavan_id, {'is_active': new_state})
        if not new_state:
            for room in store.documents('exam_rooms'):
                code = room.get('building_code')
                if code == row.code or (room.get('name') or '').upper().startswith(row.code + '-'):
                    store.update('exam_rooms', room.get('id') or room.get('doc_id'),
                                 {'is_active': False})

    @staticmethod
    def delete(bhavan_id):
        store.delete(COLLECTION, bhavan_id)
