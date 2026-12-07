"""Web push subscriptions and delivery."""

import json
import logging

from flask import current_app

from app.models.firestore import store

log = logging.getLogger(__name__)

COLLECTION = 'push_subscriptions'


def save_subscription(user_id, subscription):
    endpoint = subscription.get('endpoint')
    if not endpoint:
        return False
    doc_id = abs(hash(endpoint)) % (10 ** 12)
    store.insert(COLLECTION, {
        'user_id': user_id,
        'endpoint': endpoint,
        'subscription': json.dumps(subscription),
    }, doc_id=doc_id)
    return True


def send_to_user(user_id, title, body, url='/'):
    try:
        from pywebpush import webpush, WebPushException
    except Exception:
        log.exception('pywebpush not available')
        return 0
    priv = current_app.config.get('VAPID_PRIVATE_KEY')
    subject = current_app.config.get('VAPID_SUBJECT')
    if not priv:
        return 0
    sent = 0
    for row in store.documents(COLLECTION):
        if row.get('user_id') != user_id:
            continue
        try:
            sub = json.loads(row.get('subscription') or '{}')
            webpush(
                subscription_info=sub,
                data=json.dumps({'title': title, 'body': body, 'url': url}),
                vapid_private_key=priv,
                vapid_claims={'sub': subject},
            )
            sent += 1
        except Exception:
            log.exception('Web push failed')
    return sent
