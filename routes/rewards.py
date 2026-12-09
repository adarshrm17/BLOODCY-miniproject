"""
BLOODCY - Objective 5: Non-Monetary Donor Benefits API Routes.

Endpoints:
  POST   /api/medical/donations/confirm                   - Medical staff confirms a donation
  POST   /api/medical/donations/<conf_id>/revoke          - Medical staff revokes a confirmation
  GET    /api/donor/wallet                                - Donor views own wallet
  GET    /api/rewards                                     - Public catalogue (auth required)
  POST   /api/donor/rewards/<reward_id>/redeem            - Donor redeems a reward
  GET    /api/admin/rewards                               - Admin views full catalogue
  POST   /api/admin/rewards                               - Admin creates reward
  PUT    /api/admin/rewards/<reward_id>                   - Admin updates reward
  GET    /api/admin/redemptions                           - Admin views all redemptions
  POST   /api/admin/redemptions/<redemption_id>/process  - Admin approves/rejects/fulfils
  GET    /api/admin/donations                             - Admin views all confirmations
"""
from flask import Blueprint, request, jsonify, session
from db import get_db
from auth import (
    login_required,
    donor_required,
    admin_required,
    medical_staff_required,
    validate_csrf_token
)
from rewards import (
    confirm_donation,
    revoke_donation_confirmation,
    get_donor_wallet,
    get_rewards_catalogue,
    create_reward,
    update_reward,
    create_redemption,
    process_redemption,
    get_all_redemptions,
    VALID_REWARD_CATEGORIES
)

rewards_bp = Blueprint('rewards', __name__, url_prefix='/api')


def verify_csrf():
    """Verify CSRF token from request header, JSON body, or form data."""
    token = request.headers.get('X-CSRFToken')
    if not token and request.is_json:
        token = (request.get_json(silent=True) or {}).get('csrf_token')
    if not token and request.form:
        token = request.form.get('csrf_token')
    if not validate_csrf_token(token):
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or expired).', 'status': 403}), 403
    return None


# ---------------------------------------------------------------------------
# MEDICAL STAFF ENDPOINTS
# ---------------------------------------------------------------------------

@rewards_bp.route('/medical/donations/confirm', methods=['POST'])
@medical_staff_required
def confirm_donation_endpoint():
    """
    Objective 5: Medical staff confirms a completed donation and awards recognition points.
    - Requires medical_staff role.
    - Ordinary admins, hospital coordinators, and donors are strictly blocked.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    data = request.get_json(silent=True) or request.form.to_dict()

    donor_id = data.get('donor_id')
    request_id = data.get('request_id')
    doctor_name = (data.get('doctor_name') or '').strip()
    donation_date = (data.get('donation_date') or '').strip()
    units_donated = data.get('units_donated', 1)
    notes = data.get('notes') or ''

    if not donor_id or not request_id:
        return jsonify({'success': False, 'error': 'donor_id and request_id are required.', 'status': 400}), 400

    try:
        donor_id = int(donor_id)
        request_id = int(request_id)
    except (ValueError, TypeError):
        return jsonify({'success': False, 'error': 'donor_id and request_id must be integers.', 'status': 400}), 400

    res = confirm_donation(
        db, donor_id, request_id,
        confirming_user_id=session['user_id'],
        confirming_role=session.get('role', ''),
        doctor_name=doctor_name,
        donation_date=donation_date,
        units_donated=units_donated,
        notes=notes
    )
    return jsonify(res), res.get('status', 200 if res.get('success') else 400)


@rewards_bp.route('/medical/donations/<int:conf_id>/revoke', methods=['POST'])
@medical_staff_required
def revoke_donation_endpoint(conf_id):
    """Medical staff revokes a donation confirmation and reverses points."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    data = request.get_json(silent=True) or request.form.to_dict()
    reason = (data.get('reason') or 'Donation confirmation revoked by medical staff.').strip()

    res = revoke_donation_confirmation(
        db, conf_id,
        revoking_user_id=session['user_id'],
        revoking_role=session.get('role', ''),
        reason=reason
    )
    return jsonify(res), res.get('status', 200 if res.get('success') else 400)


# ---------------------------------------------------------------------------
# DONOR WALLET ENDPOINTS
# ---------------------------------------------------------------------------

@rewards_bp.route('/donor/wallet', methods=['GET'])
@donor_required
def get_my_wallet():
    """Donor retrieves their own rewards wallet — strict ownership enforced."""
    db = get_db()
    donor = db.execute("SELECT id FROM donors WHERE user_id = ?", (session['user_id'],)).fetchone()
    if not donor:
        return jsonify({'success': False, 'error': 'Donor profile not found.', 'status': 404}), 404

    res = get_donor_wallet(
        db, donor['id'],
        requesting_user_id=session['user_id'],
        requesting_role=session.get('role')
    )
    return jsonify(res), res.get('status', 200 if res.get('success') else 400)


@rewards_bp.route('/donor/wallet/<int:donor_id>', methods=['GET'])
@admin_required
def get_donor_wallet_admin(donor_id):
    """Administrator views a specific donor's wallet."""
    db = get_db()
    res = get_donor_wallet(db, donor_id, requesting_user_id=session['user_id'], requesting_role='admin')
    return jsonify(res), res.get('status', 200 if res.get('success') else 400)


# ---------------------------------------------------------------------------
# REWARDS CATALOGUE ENDPOINTS
# ---------------------------------------------------------------------------

@rewards_bp.route('/rewards', methods=['GET'])
@login_required
def list_rewards():
    """Return the active rewards catalogue (all authenticated users)."""
    db = get_db()
    category = request.args.get('category', '').strip().upper() or None
    rewards = get_rewards_catalogue(db, active_only=True, category=category)
    return jsonify({
        'success': True,
        'count': len(rewards),
        'rewards': rewards,
        'voluntary_disclaimer': (
            'Points are non-monetary recognition benefits only. '
            'No cash payments or financial incentives are involved. '
            'Participation is entirely voluntary and unpaid.'
        )
    }), 200


@rewards_bp.route('/donor/rewards/<int:reward_id>/redeem', methods=['POST'])
@donor_required
def redeem_reward(reward_id):
    """Donor redeems a reward from the catalogue."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    donor = db.execute("SELECT id FROM donors WHERE user_id = ?", (session['user_id'],)).fetchone()
    if not donor:
        return jsonify({'success': False, 'error': 'Donor profile not found.', 'status': 404}), 404

    res = create_redemption(db, donor['id'], reward_id)
    return jsonify(res), res.get('status', 200 if res.get('success') else 400)


# ---------------------------------------------------------------------------
# ADMINISTRATOR REWARD MANAGEMENT ENDPOINTS
# ---------------------------------------------------------------------------

@rewards_bp.route('/admin/rewards', methods=['GET'])
@admin_required
def admin_list_rewards():
    """Administrator views full catalogue including inactive items."""
    db = get_db()
    rewards = get_rewards_catalogue(db, active_only=False)
    return jsonify({'success': True, 'count': len(rewards), 'rewards': rewards}), 200


@rewards_bp.route('/admin/rewards', methods=['POST'])
@admin_required
def admin_create_reward():
    """Administrator creates a new demonstration reward."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    data = request.get_json(silent=True) or request.form.to_dict()

    res = create_reward(
        db, session['user_id'],
        reward_name=(data.get('reward_name') or '').strip(),
        description=(data.get('description') or '').strip(),
        category=(data.get('category') or '').strip().upper(),
        points_required=data.get('points_required', 0),
        stock_quantity=data.get('stock_quantity', -1),
        is_demo=1,
        demo_disclaimer=data.get('demo_disclaimer') or ''
    )
    return jsonify(res), res.get('status', 200 if res.get('success') else 400)


@rewards_bp.route('/admin/rewards/<int:reward_id>', methods=['PUT', 'POST'])
@admin_required
def admin_update_reward(reward_id):
    """Administrator updates an existing reward."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    data = request.get_json(silent=True) or request.form.to_dict()

    allowed_fields = {}
    for field in ('reward_name', 'description', 'points_required', 'stock_quantity', 'is_active', 'demo_disclaimer', 'category'):
        if field in data and data[field] is not None:
            allowed_fields[field] = data[field]

    res = update_reward(db, session['user_id'], reward_id, **allowed_fields)
    return jsonify(res), res.get('status', 200 if res.get('success') else 400)


@rewards_bp.route('/admin/redemptions', methods=['GET'])
@admin_required
def admin_list_redemptions():
    """Administrator views all redemption requests."""
    db = get_db()
    status_filter = request.args.get('status', '').strip().upper() or None
    redemptions = get_all_redemptions(db, status_filter=status_filter, limit=100)
    return jsonify({'success': True, 'count': len(redemptions), 'redemptions': redemptions}), 200


@rewards_bp.route('/admin/redemptions/<int:redemption_id>/process', methods=['POST'])
@admin_required
def admin_process_redemption(redemption_id):
    """Administrator approves, rejects, fulfils or cancels a redemption."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    data = request.get_json(silent=True) or request.form.to_dict()
    new_status = (data.get('status') or data.get('new_status') or '').strip().upper()
    notes = (data.get('notes') or data.get('reason') or '').strip()

    if not new_status:
        return jsonify({'success': False, 'error': 'New status is required.', 'status': 400}), 400

    res = process_redemption(db, redemption_id, session['user_id'], new_status, notes=notes)
    return jsonify(res), res.get('status', 200 if res.get('success') else 400)


@rewards_bp.route('/admin/donations', methods=['GET'])
@admin_required
def admin_list_donation_confirmations():
    """Administrator views donation confirmations (read-only — cannot award points manually)."""
    db = get_db()
    rows = db.execute("""
        SELECT dc.*, d.full_name AS donor_name, d.blood_group,
               br.request_code, br.urgency_level, h.hospital_name,
               u.email AS confirming_staff_email
        FROM donation_confirmations dc
        JOIN donors d ON dc.donor_id = d.id
        JOIN blood_requests br ON dc.request_id = br.id
        JOIN hospitals h ON br.hospital_id = h.id
        JOIN users u ON dc.confirmed_by_user_id = u.id
        ORDER BY dc.confirmed_at DESC
        LIMIT 100
    """).fetchall()
    return jsonify({
        'success': True,
        'count': len(rows),
        'confirmations': [dict(r) for r in rows]
    }), 200
