"""Exam audit trail."""

from app.models.firestore import store


def log_action(actor, action, exam_id, detail=''):
    doc_id = store.next_id('exam_audit')
    store.insert('exam_audit', {
        'actor_id': getattr(actor, 'id', None),
        'actor_name': getattr(actor, 'name', ''),
        'action': action,
        'exam_id': exam_id,
        'detail': detail,
    }, doc_id=doc_id)


def list_for_exam(exam_id):
    rows = []
    for row in store.documents('exam_audit'):
        if row.get('exam_id') == exam_id:
            rows.append(row)
    return rows
