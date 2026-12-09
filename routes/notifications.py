from flask import Blueprint, request, jsonify, session, render_template, g
from db import get_db
from auth import login_required, validate_csrf_token
from notifications import (
    get_user_notifications,
    get_unread_count,
    mark_notification_read,
    mark_all_notifications_read,
    archive_notification,
    delete_notification,
)

notifications_bp = Blueprint('notifications', __name__)


def _verify_csrf():
    token = request.headers.get('X-CSRFToken') or request.form.get('csrf_token')
    if not token and request.is_json:
        data = request.get_json(silent=True) or {}
        token = data.get('csrf_token')
    if not validate_csrf_token(token):
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or expired).'}), 403
    return None


@notifications_bp.route('/notifications', methods=['GET'])
@login_required
def notification_center_page():
    """Render the full Notification Center page for the authenticated user."""
    role = session.get('role')
    back_url = '/donor-dashboard.html'
    if role == 'hospital':
        back_url = '/hospital-dashboard.html'
    elif role == 'medical_staff':
        back_url = '/medical-staff-dashboard.html'
    elif role == 'admin':
        back_url = '/administrator-dashboard.html'
    return render_template('notifications.html', user_role=role, back_url=back_url)


@notifications_bp.route('/api/notifications', methods=['GET'])
@login_required
def api_list_notifications():
    user_id = session.get('user_id')
    role = session.get('role')
    filter_status = request.args.get('status', 'all')
    category = request.args.get('category', '')
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', request.args.get('limit', 20), type=int)

    db = get_db()
    result = get_user_notifications(
        db,
        user_id=user_id,
        recipient_role=role,
        filter_status=filter_status,
        category=category,
        page=page,
        per_page=per_page,
    )
    unread_count = get_unread_count(db, user_id=user_id, recipient_role=role)
    return jsonify({
        'success': True,
        'unread_count': unread_count,
        **result,
    }), 200


@notifications_bp.route('/api/notifications/unread-count', methods=['GET'])
@login_required
def api_unread_count():
    user_id = session.get('user_id')
    role = session.get('role')
    db = get_db()
    count = get_unread_count(db, user_id=user_id, recipient_role=role)
    return jsonify({'success': True, 'unread_count': count}), 200


@notifications_bp.route('/api/notifications/<int:notification_id>/read', methods=['POST'])
@login_required
def api_mark_read(notification_id):
    csrf_err = _verify_csrf()
    if csrf_err:
        return csrf_err
    user_id = session.get('user_id')
    role = session.get('role')
    db = get_db()
    ok, msg = mark_notification_read(db, notification_id, user_id, recipient_role=role)
    if not ok:
        return jsonify({'success': False, 'error': msg}), 404
    return jsonify({'success': True, 'message': msg, 'unread_count': get_unread_count(db, user_id, role)}), 200


@notifications_bp.route('/api/notifications/read-all', methods=['POST'])
@login_required
def api_mark_all_read():
    csrf_err = _verify_csrf()
    if csrf_err:
        return csrf_err
    user_id = session.get('user_id')
    role = session.get('role')
    db = get_db()
    updated = mark_all_notifications_read(db, user_id, recipient_role=role)
    return jsonify({'success': True, 'updated': updated, 'unread_count': 0}), 200


@notifications_bp.route('/api/notifications/<int:notification_id>/archive', methods=['POST'])
@login_required
def api_archive_notification(notification_id):
    csrf_err = _verify_csrf()
    if csrf_err:
        return csrf_err
    user_id = session.get('user_id')
    role = session.get('role')
    db = get_db()
    ok, msg = archive_notification(db, notification_id, user_id, recipient_role=role)
    if not ok:
        return jsonify({'success': False, 'error': msg}), 404
    return jsonify({'success': True, 'message': msg, 'unread_count': get_unread_count(db, user_id, role)}), 200


@notifications_bp.route('/api/notifications/<int:notification_id>', methods=['DELETE'])
@login_required
def api_delete_notification(notification_id):
    csrf_err = _verify_csrf()
    if csrf_err:
        return csrf_err
    user_id = session.get('user_id')
    role = session.get('role')
    db = get_db()
    ok, msg = delete_notification(db, notification_id, user_id, recipient_role=role)
    if not ok:
        return jsonify({'success': False, 'error': msg}), 404
    return jsonify({'success': True, 'message': msg, 'unread_count': get_unread_count(db, user_id, role)}), 200
