"""One-hour exam reminders for students.

The scheduler wakes every five minutes, finds finalized exams that start
within the next hour and pushes each allocated student once. The student
exams page also calls the same dispatcher, so a student who opens the panel
gets the notice even if the background thread has not run yet.
"""

import logging
import threading
import time
from datetime import datetime, timedelta

from app.models.exam import ExamModel
from app.models.firestore import store
from app.utils.push import send_to_user

log = logging.getLogger(__name__)
COLLECTION = 'exam_reminders'
_started = False


def _start_at(exam):
    try:
        start = (exam.session or '').split('-')[0].strip()
        return datetime.strptime(f'{exam.exam_date} {start}', '%Y-%m-%d %H:%M')
    except Exception:
        return None


def due_rows(now=None):
    now = now or datetime.now()
    out = []
    for exam in ExamModel.list_all():
        if exam.status != 'finalized':
            continue
        start = _start_at(exam)
        if not start:
            continue
        if timedelta(0) <= start - now <= timedelta(hours=1):
            out.append((exam, start))
    return out


def dispatch(student_id=None, now=None):
    sent = 0
    for exam, start in due_rows(now):
        for alloc in exam.allocations:
            sid = alloc.get('student_id')
            if student_id is not None and sid != student_id:
                continue
            doc_id = f'{exam.id}-{sid}'
            if store.get(COLLECTION, doc_id):
                continue
            try:
                store.insert(COLLECTION, {'exam_id': exam.id, 'student_id': sid,
                                          'sent_at': datetime.now()},
                             doc_id=doc_id)
            except Exception:
                continue
            minutes = max(1, int((start - datetime.now()).total_seconds() // 60))
            title = f'Exam in {minutes} minutes'
            body = (f'{exam.name or exam.subject} starts at '
                    f'{start.strftime("%H:%M")} in room {alloc.get("room")}, '
                    f'seat {alloc.get("seat")}.')
            send_to_user(sid, title, body, '/exams')
            sent += 1
    return sent


def _loop(app):
    while True:
        try:
            with app.app_context():
                dispatch()
        except Exception:
            log.exception('Exam reminder dispatch failed')
        time.sleep(300)


def start_scheduler(app):
    global _started
    if _started or app.config.get('TESTING'):
        return
    _started = True
    threading.Thread(target=_loop, args=(app,), daemon=True,
                     name='exam-reminders').start()
