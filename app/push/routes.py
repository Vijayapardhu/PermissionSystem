from flask import Blueprint, jsonify, request

from app.utils.push import save_subscription
from app.utils.security import current_user, login_required

push_bp = Blueprint('push', __name__, url_prefix='/push')


@push_bp.route('/vapid-public-key')
def public_key():
    from flask import current_app
    return jsonify({'key': current_app.config.get('VAPID_PUBLIC_KEY', '')})


@push_bp.route('/subscribe', methods=['POST'])
@login_required
def subscribe():
    user = current_user()
    data = request.get_json(silent=True) or {}
    if not user or not data.get('endpoint'):
        return jsonify({'ok': False}), 400
    save_subscription(user.id, data)
    return jsonify({'ok': True})
