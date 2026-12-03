"""Activity events: separate from permission routing events."""

from dataclasses import dataclass
from typing import List, Optional

from app.models.firestore import store
from app.models.user import UserModel


@dataclass
class ActivityEvent:
    id: int
    name: str
    coordinator_id: Optional[int] = None
    coordinator_name: Optional[str] = None


class ActivityEventModel:
    COLLECTION = 'activity_events'

    @staticmethod
    def create(name: str, coordinator_id: int = None) -> int:
        doc_id = store.next_id(ActivityEventModel.COLLECTION)
        store.set(ActivityEventModel.COLLECTION, doc_id, {
            'name': name.strip(),
            'coordinator_id': coordinator_id,
        })
        return doc_id

    @staticmethod
    def find_by_id(event_id: int) -> Optional[ActivityEvent]:
        row = store.get(ActivityEventModel.COLLECTION, event_id)
        if not row:
            return None
        ev = ActivityEvent(id=event_id, name=row.get('name'), coordinator_id=row.get('coordinator_id'))
        if ev.coordinator_id:
            u = UserModel.find_by_id(ev.coordinator_id)
            ev.coordinator_name = u.name if u else None
        return ev

    @staticmethod
    def list_all() -> List[ActivityEvent]:
        out = []
        for row in store.documents(ActivityEventModel.COLLECTION):
            ev = ActivityEvent(id=row.get('id') or row.get('doc_id'),
                               name=row.get('name'),
                               coordinator_id=row.get('coordinator_id'))
            if ev.coordinator_id:
                u = UserModel.find_by_id(ev.coordinator_id)
                ev.coordinator_name = u.name if u else None
            out.append(ev)
        return out

    @staticmethod
    def update(event_id: int, name: str, coordinator_id: int = None) -> None:
        store.update(ActivityEventModel.COLLECTION, event_id, {
            'name': name.strip(),
            'coordinator_id': coordinator_id,
        })

    @staticmethod
    def delete(event_id: int) -> None:
        store.delete(ActivityEventModel.COLLECTION, event_id)
