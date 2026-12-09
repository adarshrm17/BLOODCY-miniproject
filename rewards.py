"""
BLOODCY - Objective 5: Non-Monetary Donor Benefits, Points & Rewards Redemption System.

Business Logic Engine:
- Donation confirmation (Medical Staff ONLY).
- Immutable points ledger transactions.
- Donor wallet reads.
- Rewards catalogue queries.
- Redemption lifecycle (create, approve, reject, fulfil, cancel).
- Administrator reward management.
- Audit logging.

VOLUNTARY DONATION SAFEGUARD:
Points are strictly non-monetary recognition benefits. No cash payments, no cash
conversion, and no financial incentives are involved. Points do not affect medical
eligibility or donor selection. Participation is entirely voluntary.
"""

import random
import string
from datetime import datetime, timezone
from flask import current_app

RARE_BLOOD_GROUPS = {'O-', 'AB-'}

# Valid reason category for redemption rejection
VALID_REDEMPTION_STATUSES = {'PENDING', 'APPROVED', 'REJECTED', 'FULFILLED', 'CANCELLED'}

VALID_REWARD_CATEGORIES = {'GOODIE', 'CERTIFICATE', 'HEALTH_COUPON'}


# ---------------------------------------------------------------------------
# Utility Helpers
# ---------------------------------------------------------------------------

def _generate_ref(prefix, length=8):
    """Generate a unique reference code, e.g. CONF-2026-ABCD1234."""
    year = datetime.now(timezone.utc).year
    suffix = ''.join(random.choices(string.ascii_uppercase + string.digits, k=length))
    return f"{prefix}-{year}-{suffix}"


def _unique_ref(db, table, column, prefix, max_tries=20):
    """Retry until a collision-free reference is generated."""
    for _ in range(max_tries):
        ref = _generate_ref(prefix)
        exists = db.execute(f"SELECT 1 FROM {table} WHERE {column} = ?", (ref,)).fetchone()
        if not exists:
            return ref
    raise RuntimeError(f"Could not generate a unique {prefix} reference after {max_tries} tries.")


def _calculate_points(db, donor_id, request_id, units_donated):
    """
    Calculate points to award for a completed donation using configurable policy.
    Policy:
      base = POINTS_PER_UNIT_DONATED * units_donated
      + POINTS_BONUS_CRITICAL_URGENCY  if request urgency_level == CRITICAL
      + POINTS_BONUS_URGENT            if request urgency_level == URGENT
      + POINTS_BONUS_RARE_BLOOD        if blood_group in rare set
    """
    base = current_app.config.get('POINTS_PER_UNIT_DONATED', 100) * units_donated
    bonus = 0

    req = db.execute("SELECT urgency_level, blood_group FROM blood_requests WHERE id = ?", (request_id,)).fetchone()
    if req:
        if req['urgency_level'] == 'CRITICAL':
            bonus += current_app.config.get('POINTS_BONUS_CRITICAL_URGENCY', 50)
        elif req['urgency_level'] == 'URGENT':
            bonus += current_app.config.get('POINTS_BONUS_URGENT', 25)
        if req['blood_group'] in RARE_BLOOD_GROUPS:
            bonus += current_app.config.get('POINTS_BONUS_RARE_BLOOD', 50)

    return base + bonus


# ---------------------------------------------------------------------------
# Donation Confirmation (Medical Staff ONLY)
# ---------------------------------------------------------------------------

def _get_medical_staff_hospital_id(db, user_id):
    """Resolve assigned hospital_id for a medical_staff user from user_roles or users."""
    ur = db.execute(
        "SELECT hospital_id FROM user_roles WHERE user_id = ? AND role = 'medical_staff' AND hospital_id IS NOT NULL",
        (user_id,)
    ).fetchone()
    if ur and ur['hospital_id']:
        return ur['hospital_id']
    u = db.execute("SELECT hospital_id FROM users WHERE id = ?", (user_id,)).fetchone()
    return u['hospital_id'] if u and u['hospital_id'] else None


def confirm_donation(db, donor_id, request_id, confirming_user_id, confirming_role,
                     doctor_name, donation_date, units_donated=1, notes=None):
    """
    Medical staff confirms a completed blood donation and awards points.

    Security Guards:
    - confirming_role MUST be 'medical_staff'; all other roles are rejected.
    - Prevents duplicate confirmation for same donor+request pair.
    - Points awarded exactly once using atomic transaction.
    - Donor reward_points column updated in sync with the ledger.

    Returns dict with 'success', optional 'error', and 'status'.
    """
    if confirming_role != 'medical_staff':
        return {
            'success': False,
            'error': 'Donation confirmation is a clinical determination that requires authorized medical staff credentials. '
                     'Ordinary administrators, hospital coordinators, and donors cannot confirm donations or award points.',
            'status': 403
        }

    # Validate donor
    donor = db.execute("SELECT * FROM donors WHERE id = ?", (donor_id,)).fetchone()
    if not donor:
        return {'success': False, 'error': 'Donor not found.', 'status': 404}

    # Validate request
    req = db.execute("SELECT * FROM blood_requests WHERE id = ?", (request_id,)).fetchone()
    if not req:
        return {'success': False, 'error': 'Blood request not found.', 'status': 404}

    # Hospital assignment isolation for medical_staff
    staff_user = db.execute("SELECT hospital_id FROM users WHERE id = ?", (confirming_user_id,)).fetchone()
    if not staff_user or not staff_user['hospital_id']:
        return {
            'success': False,
            'error': 'Medical staff account is not assigned to an authorized hospital.',
            'status': 403
        }
    if req['hospital_id'] != staff_user['hospital_id']:
        return {
            'success': False,
            'error': 'Forbidden: Medical staff can only confirm donations for their assigned hospital.',
            'status': 403
        }

    # Duplicate guard
    dup = db.execute(
        "SELECT id, confirmation_ref FROM donation_confirmations WHERE donor_id = ? AND request_id = ?",
        (donor_id, request_id)
    ).fetchone()
    if dup:
        return {
            'success': False,
            'error': f"This donation has already been confirmed (Ref: {dup['confirmation_ref']}). Points cannot be awarded twice for the same donation.",
            'status': 409
        }

    # Validate inputs
    clean_doctor = (doctor_name or '').strip()
    if not clean_doctor:
        return {'success': False, 'error': 'Doctor name is required for donation confirmation.', 'status': 400}

    clean_date = (donation_date or '').strip()
    if not clean_date:
        return {'success': False, 'error': 'Donation date is required.', 'status': 400}

    try:
        units_donated = int(units_donated)
        if units_donated < 1 or units_donated > 5:
            return {'success': False, 'error': 'Units donated must be between 1 and 5.', 'status': 400}
    except (ValueError, TypeError):
        return {'success': False, 'error': 'Units donated must be an integer.', 'status': 400}

    points_to_award = _calculate_points(db, donor_id, request_id, units_donated)
    confirmation_ref = _unique_ref(db, 'donation_confirmations', 'confirmation_ref', 'CONF')

    try:
        # 1. Insert confirmation record
        db.execute(
            """INSERT INTO donation_confirmations
               (donor_id, request_id, confirmation_ref, confirmed_by_user_id, doctor_name,
                donation_date, units_donated, points_awarded, confirmation_status, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED', ?)""",
            (donor_id, request_id, confirmation_ref, confirming_user_id, clean_doctor,
             clean_date, units_donated, points_to_award, (notes or '').strip())
        )
        conf_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

        # 2. Calculate new balance
        current_balance = donor['reward_points']
        new_balance = current_balance + points_to_award

        # 3. Write immutable ledger entry
        desc = (f"Donation confirmed by {clean_doctor} for request {req['request_code']} "
                f"({units_donated} unit(s) donated on {clean_date}). "
                f"Non-monetary recognition award — voluntary unpaid donation.")
        db.execute(
            """INSERT INTO points_transactions
               (donor_id, transaction_type, points, balance_after, description, related_confirmation_id)
               VALUES (?, 'DONATION_AWARD', ?, ?, ?, ?)""",
            (donor_id, points_to_award, new_balance, desc, conf_id)
        )

        # 4. Update donor balance column
        db.execute(
            "UPDATE donors SET reward_points = ? WHERE id = ?",
            (new_balance, donor_id)
        )

        # 5. Append to request timeline
        timeline_detail = (f"[Objective 5] Donation confirmed by {clean_doctor} for Donor "
                           f"{donor['full_name']} ({donor['blood_group']}). "
                           f"{points_to_award} non-monetary recognition points awarded.")
        db.execute(
            """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
               VALUES (?, 'DONATION_CONFIRMED', ?, ?, 'medical_staff')""",
            (request_id, timeline_detail, confirming_user_id)
        )

        # 6. Audit log
        db.execute(
            """INSERT INTO rewards_audit_log (actor_user_id, actor_role, action, target_type, target_id, details)
               VALUES (?, 'medical_staff', 'DONATION_CONFIRMED', 'confirmation', ?, ?)""",
            (confirming_user_id, conf_id, f"Points {points_to_award} awarded for {confirmation_ref}")
        )

        # 7. Certificate Policy Evaluation (First Donation or Milestone 10/20/30/40/50)
        from certificates import issue_certificate_for_confirmation
        cert_result = issue_certificate_for_confirmation(db, conf_id, commit=False)

        db.commit()

        from notifications import notify_donor, notify_hospital_medical_staff
        notify_donor(
            db,
            donor_id=donor_id,
            event_type='DONATION_CONFIRMED',
            category='DONATIONS',
            title='Blood Donation Confirmed',
            message=f'Your blood donation for request {req["request_code"]} has been confirmed by medical staff.',
            priority='IMPORTANT',
            related_entity_type='donation_confirmation',
            related_entity_id=conf_id,
            navigation_target='/donor-dashboard.html#donation-history',
            deduplication_key=f'donor_conf_{conf_id}',
            actor_user_id=confirming_user_id,
            commit=True,
        )
        notify_donor(
            db,
            donor_id=donor_id,
            event_type='REWARD_POINTS_CREDITED',
            category='REWARDS',
            title='Reward Points Credited',
            message=f'{points_to_award} non-monetary recognition points were credited to your donor wallet.',
            priority='NORMAL',
            related_entity_type='donation_confirmation',
            related_entity_id=conf_id,
            navigation_target='/donor/rewards',
            deduplication_key=f'donor_pts_{conf_id}',
            actor_user_id=confirming_user_id,
            commit=True,
        )
        notify_hospital_medical_staff(
            db,
            hospital_id=req['hospital_id'],
            event_type='DONATION_CONFIRMATION_COMPLETED',
            category='DONATIONS',
            title=f'Donation Confirmed ({req["request_code"]})',
            message=f'Completed donation confirmation ({confirmation_ref}) was recorded for request {req["request_code"]}.',
            priority='NORMAL',
            related_entity_type='donation_confirmation',
            related_entity_id=conf_id,
            navigation_target='/medical-staff-dashboard.html#confirmation-history',
            deduplication_key=f'med_conf_{conf_id}',
            actor_user_id=confirming_user_id,
            commit=True,
        )

        msg = f"Donation confirmed. {points_to_award} recognition points awarded."
        if cert_result.get('issued'):
            msg += f" {cert_result.get('message', '')}"

        return {
            'success': True,
            'message': msg,
            'confirmation_ref': confirmation_ref,
            'confirmation_id': conf_id,
            'points_awarded': points_to_award,
            'new_balance': new_balance,
            'certificate': cert_result
        }

    except Exception as e:
        db.rollback()
        return {'success': False, 'error': f"Database error: {str(e)}", 'status': 500}


def revoke_donation_confirmation(db, confirmation_id, revoking_user_id, revoking_role, reason):
    """
    Medical staff revokes a confirmed donation and reverses the points award.
    Uses a separate ADJUSTMENT_DEBIT ledger entry — never edits the original transaction.
    """
    if revoking_role != 'medical_staff':
        return {'success': False, 'error': 'Only authorized medical staff can revoke donation confirmations.', 'status': 403}

    conf = db.execute(
        """SELECT dc.*, br.hospital_id
           FROM donation_confirmations dc
           JOIN blood_requests br ON dc.request_id = br.id
           WHERE dc.id = ? AND dc.confirmation_status = 'CONFIRMED'""",
        (confirmation_id,)
    ).fetchone()
    if not conf:
        return {'success': False, 'error': 'Confirmation not found or already revoked.', 'status': 404}

    staff_hosp_id = _get_medical_staff_hospital_id(db, revoking_user_id)
    if not staff_hosp_id or conf['hospital_id'] != staff_hosp_id:
        return {'success': False, 'error': 'Forbidden: You can only revoke confirmations for your assigned hospital.', 'status': 403}

    donor = db.execute("SELECT * FROM donors WHERE id = ?", (conf['donor_id'],)).fetchone()
    if not donor:
        return {'success': False, 'error': 'Donor not found.', 'status': 404}

    points_to_reverse = conf['points_awarded']
    current_balance = donor['reward_points']
    new_balance = max(0, current_balance - points_to_reverse)
    now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    clean_reason = (reason or 'Donation confirmation revoked by medical staff.').strip()

    try:
        db.execute(
            """UPDATE donation_confirmations SET confirmation_status = 'REVOKED',
               revoked_by_user_id = ?, revoked_at = ?, revoke_reason = ? WHERE id = ?""",
            (revoking_user_id, now_str, clean_reason, confirmation_id)
        )
        db.execute(
            """INSERT INTO points_transactions
               (donor_id, transaction_type, points, balance_after, description, related_confirmation_id)
               VALUES (?, 'ADJUSTMENT_DEBIT', ?, ?, ?, ?)""",
            (conf['donor_id'], -points_to_reverse, new_balance,
             f"Donation confirmation {conf['confirmation_ref']} revoked: {clean_reason}", confirmation_id)
        )
        db.execute("UPDATE donors SET reward_points = ? WHERE id = ?", (new_balance, conf['donor_id']))
        db.execute(
            """INSERT INTO rewards_audit_log (actor_user_id, actor_role, action, target_type, target_id, details)
               VALUES (?, 'medical_staff', 'CONFIRMATION_REVOKED', 'confirmation', ?, ?)""",
            (revoking_user_id, confirmation_id, clean_reason)
        )
        db.commit()
        return {'success': True, 'message': f"Confirmation revoked. {points_to_reverse} points reversed.", 'new_balance': new_balance}

    except Exception as e:
        db.rollback()
        return {'success': False, 'error': f"Database error: {str(e)}", 'status': 500}


# ---------------------------------------------------------------------------
# Donor Wallet
# ---------------------------------------------------------------------------

def get_donor_wallet(db, donor_id, requesting_user_id=None, requesting_role=None):
    """
    Returns wallet summary (balances), recent transactions, and confirmation history.
    Enforces donor ownership: only the donor themselves or medical_staff/admin can view.
    """
    donor = db.execute(
        "SELECT d.*, u.email FROM donors d JOIN users u ON d.user_id = u.id WHERE d.id = ?",
        (donor_id,)
    ).fetchone()
    if not donor:
        return {'success': False, 'error': 'Donor not found.', 'status': 404}

    # Ownership check: donor can only see their own wallet
    if requesting_role == 'donor' and requesting_user_id != donor['user_id']:
        return {'success': False, 'error': "Forbidden: You can only access your own rewards wallet.", 'status': 403}

    # Total earned (sum of positive credit transactions)
    total_earned_row = db.execute(
        "SELECT COALESCE(SUM(points), 0) AS total FROM points_transactions WHERE donor_id = ? AND points > 0",
        (donor_id,)
    ).fetchone()
    total_earned = total_earned_row['total'] if total_earned_row else 0

    # Total redeemed (sum of debit amounts)
    total_redeemed_row = db.execute(
        "SELECT COALESCE(SUM(ABS(points)), 0) AS total FROM points_transactions WHERE donor_id = ? AND points < 0",
        (donor_id,)
    ).fetchone()
    total_redeemed = total_redeemed_row['total'] if total_redeemed_row else 0

    available_balance = donor['reward_points']

    # Recent transactions
    transactions = db.execute(
        """SELECT * FROM points_transactions WHERE donor_id = ?
           ORDER BY created_at DESC, id DESC LIMIT 20""",
        (donor_id,)
    ).fetchall()

    # Donation confirmations
    confirmations = db.execute(
        """SELECT dc.*, br.request_code, br.blood_group, br.urgency_level, h.hospital_name
           FROM donation_confirmations dc
           JOIN blood_requests br ON dc.request_id = br.id
           JOIN hospitals h ON br.hospital_id = h.id
           WHERE dc.donor_id = ?
           ORDER BY dc.confirmed_at DESC""",
        (donor_id,)
    ).fetchall()

    # Redemption history
    redemptions = db.execute(
        """SELECT rr.*, rc.category, rc.description AS reward_description
           FROM reward_redemptions rr
           JOIN rewards_catalogue rc ON rr.reward_id = rc.id
           WHERE rr.donor_id = ?
           ORDER BY rr.created_at DESC""",
        (donor_id,)
    ).fetchall()

    tx_list = []
    for t in transactions:
        item = dict(t)
        if item.get('created_at') is not None:
            item['created_at'] = str(item['created_at'])
        tx_list.append(item)

    conf_list = []
    for c in confirmations:
        item = dict(c)
        if item.get('confirmed_at') is not None:
            item['confirmed_at'] = str(item['confirmed_at'])
        conf_list.append(item)

    rdm_list = []
    for r in redemptions:
        item = dict(r)
        if item.get('created_at') is not None:
            item['created_at'] = str(item['created_at'])
        rdm_list.append(item)

    return {
        'success': True,
        'donor_id': donor_id,
        'donor_name': donor['full_name'],
        'available_balance': available_balance,
        'available_points': available_balance,
        'total_earned': total_earned,
        'total_redeemed': total_redeemed,
        'wallet': {
            'available_points': available_balance,
            'available_balance': available_balance,
            'total_earned': total_earned,
            'total_redeemed': total_redeemed
        },
        'transactions': tx_list,
        'confirmations': conf_list,
        'redemptions': rdm_list
    }


# ---------------------------------------------------------------------------
# Rewards Catalogue
# ---------------------------------------------------------------------------

def get_rewards_catalogue(db, active_only=True, category=None):
    """Return rewards catalogue, optionally filtered by active status and category."""
    q = "SELECT * FROM rewards_catalogue WHERE 1=1"
    params = []
    if active_only:
        q += " AND is_active = 1"
    if category and category in VALID_REWARD_CATEGORIES:
        q += " AND category = ?"
        params.append(category)
    q += " ORDER BY category ASC, points_required ASC"
    rows = db.execute(q, params).fetchall()
    return [dict(r) for r in rows]


def create_reward(db, admin_user_id, reward_name, description, category, points_required,
                  stock_quantity=-1, is_demo=1, demo_disclaimer=None):
    """Administrator creates a new demonstration reward in the catalogue."""
    if not reward_name or not reward_name.strip():
        return {'success': False, 'error': 'Reward name is required.', 'status': 400}
    if category not in VALID_REWARD_CATEGORIES:
        return {'success': False, 'error': f"Invalid category. Must be one of: {', '.join(sorted(VALID_REWARD_CATEGORIES))}", 'status': 400}
    try:
        pts = int(points_required)
        if pts < 1:
            raise ValueError
    except (ValueError, TypeError):
        return {'success': False, 'error': 'Points required must be a positive integer.', 'status': 400}

    try:
        stock = int(stock_quantity)
        if stock < -1:
            stock = -1
    except (ValueError, TypeError):
        stock = -1

    disclaimer = (demo_disclaimer or 'Academic Demonstration Reward — not a real commercial offering.').strip()

    try:
        db.execute(
            """INSERT INTO rewards_catalogue
               (reward_name, description, category, points_required, stock_quantity, is_active, is_demo, demo_disclaimer, created_by_user_id)
               VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)""",
            (reward_name.strip(), (description or '').strip(), category, pts, stock, is_demo, disclaimer, admin_user_id)
        )
        reward_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']
        db.execute(
            """INSERT INTO rewards_audit_log (actor_user_id, actor_role, action, target_type, target_id, details)
               VALUES (?, 'admin', 'REWARD_CREATED', 'reward', ?, ?)""",
            (admin_user_id, reward_id, f"Created reward '{reward_name.strip()}' — {pts} pts, category {category}")
        )
        db.commit()
        return {'success': True, 'message': 'Reward created.', 'reward_id': reward_id, 'status': 201}
    except Exception as e:
        db.rollback()
        return {'success': False, 'error': str(e), 'status': 500}


def update_reward(db, admin_user_id, reward_id, **kwargs):
    """Administrator updates a reward's fields (name, description, points, stock, active status)."""
    reward = db.execute("SELECT * FROM rewards_catalogue WHERE id = ?", (reward_id,)).fetchone()
    if not reward:
        return {'success': False, 'error': 'Reward not found.', 'status': 404}

    allowed = {'reward_name', 'description', 'points_required', 'stock_quantity', 'is_active', 'demo_disclaimer', 'category'}
    updates = {}
    for k, v in kwargs.items():
        if k not in allowed or v is None:
            continue
        if k == 'reward_name':
            val = str(v).strip()
            if not val:
                return {'success': False, 'error': 'Reward name cannot be empty.', 'status': 400}
            updates[k] = val
        elif k == 'category':
            val = str(v).strip().upper()
            if val not in VALID_REWARD_CATEGORIES:
                return {'success': False, 'error': f"Invalid category. Must be one of: {', '.join(sorted(VALID_REWARD_CATEGORIES))}", 'status': 400}
            updates[k] = val
        elif k == 'points_required':
            try:
                pts = int(v)
                if pts < 1:
                    raise ValueError
            except (ValueError, TypeError):
                return {'success': False, 'error': 'Points required must be a positive integer.', 'status': 400}
            updates[k] = pts
        elif k == 'stock_quantity':
            try:
                stock = int(v)
                if stock < -1:
                    return {'success': False, 'error': 'Stock quantity must be -1 (unlimited) or >= 0.', 'status': 400}
            except (ValueError, TypeError):
                return {'success': False, 'error': 'Stock quantity must be an integer.', 'status': 400}
            updates[k] = stock
        elif k == 'is_active':
            try:
                active = int(v)
                if active not in (0, 1):
                    raise ValueError
            except (ValueError, TypeError):
                return {'success': False, 'error': 'is_active must be 0 or 1.', 'status': 400}
            updates[k] = active
        else:
            updates[k] = str(v).strip()

    if not updates:
        return {'success': False, 'error': 'No valid fields provided to update.', 'status': 400}

    try:
        set_clause = ', '.join(f"{k} = ?" for k in updates)
        set_clause += ', updated_at = CURRENT_TIMESTAMP'
        db.execute(
            f"UPDATE rewards_catalogue SET {set_clause} WHERE id = ?",
            list(updates.values()) + [reward_id]
        )
        db.execute(
            """INSERT INTO rewards_audit_log (actor_user_id, actor_role, action, target_type, target_id, details)
               VALUES (?, 'admin', 'REWARD_UPDATED', 'reward', ?, ?)""",
            (admin_user_id, reward_id, f"Updated fields: {list(updates.keys())}")
        )
        db.commit()
        return {'success': True, 'message': 'Reward updated.'}
    except Exception as e:
        db.rollback()
        return {'success': False, 'error': str(e), 'status': 500}


# ---------------------------------------------------------------------------
# Redemption Workflow
# ---------------------------------------------------------------------------

def create_redemption(db, donor_id, reward_id):
    """
    Donor initiates a reward redemption.
    - Verifies donor balance server-side.
    - Prevents negative balance.
    - Atomically deducts points and reduces stock.
    - Creates immutable REDEMPTION_DEBIT ledger entry.
    """
    donor = db.execute("SELECT * FROM donors WHERE id = ?", (donor_id,)).fetchone()
    if not donor:
        return {'success': False, 'error': 'Donor not found.', 'status': 404}

    reward = db.execute(
        "SELECT * FROM rewards_catalogue WHERE id = ? AND is_active = 1",
        (reward_id,)
    ).fetchone()
    if not reward:
        return {'success': False, 'error': 'Reward not found or not currently available.', 'status': 404}

    # Check sufficient points
    if donor['reward_points'] < reward['points_required']:
        return {
            'success': False,
            'error': f"Insufficient points. You have {donor['reward_points']} pts but need {reward['points_required']} pts.",
            'status': 400
        }

    # Check stock
    if reward['stock_quantity'] != -1 and reward['stock_quantity'] < 1:
        return {'success': False, 'error': 'This reward is currently out of stock.', 'status': 400}

    # Check for a pending duplicate from same donor for same reward
    pending_dup = db.execute(
        "SELECT id FROM reward_redemptions WHERE donor_id = ? AND reward_id = ? AND status = 'PENDING'",
        (donor_id, reward_id)
    ).fetchone()
    if pending_dup:
        return {'success': False, 'error': 'You already have a pending redemption for this reward.', 'status': 409}

    pts_cost = reward['points_required']
    new_balance = donor['reward_points'] - pts_cost
    redemption_ref = _unique_ref(db, 'reward_redemptions', 'redemption_ref', 'RDM')

    try:
        # Deduct points from donor wallet
        db.execute("UPDATE donors SET reward_points = ? WHERE id = ?", (new_balance, donor_id))

        # Insert redemption record
        db.execute(
            """INSERT INTO reward_redemptions
               (redemption_ref, donor_id, reward_id, reward_name_snapshot, points_deducted, status)
               VALUES (?, ?, ?, ?, ?, 'PENDING')""",
            (redemption_ref, donor_id, reward_id, reward['reward_name'], pts_cost)
        )
        redemption_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

        # Reduce stock if limited
        if reward['stock_quantity'] != -1:
            db.execute(
                "UPDATE rewards_catalogue SET stock_quantity = stock_quantity - 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (reward_id,)
            )

        # Immutable ledger entry
        db.execute(
            """INSERT INTO points_transactions
               (donor_id, transaction_type, points, balance_after, description, related_redemption_id)
               VALUES (?, 'REDEMPTION_DEBIT', ?, ?, ?, ?)""",
            (donor_id, -pts_cost, new_balance,
             f"Redeemed '{reward['reward_name']}' (Ref: {redemption_ref}). Non-monetary recognition reward.",
             redemption_id)
        )

        # Audit log
        db.execute(
            """INSERT INTO rewards_audit_log (actor_user_id, actor_role, action, target_type, target_id, details)
               VALUES (?, 'donor', 'REDEMPTION_CREATED', 'redemption', ?, ?)""",
            (donor['user_id'], redemption_id, f"Ref {redemption_ref}, reward '{reward['reward_name']}', {pts_cost} pts")
        )
        db.commit()

        from notifications import notify_admins
        notify_admins(
            db,
            event_type='REDEMPTION_REQUIRES_ATTENTION',
            category='REWARDS',
            title='Reward Redemption Requires Review',
            message=f'Donor reward redemption {redemption_ref} ({reward["reward_name"]}) is pending administrator review.',
            priority='NORMAL',
            related_entity_type='reward_redemption',
            related_entity_id=redemption_id,
            navigation_target='/administrator-dashboard.html',
            deduplication_key=f'admin_rdm_{redemption_id}',
            actor_user_id=donor['user_id'],
            commit=True,
        )

        return {
            'success': True,
            'message': f"Redemption submitted (Ref: {redemption_ref}). Status: PENDING administrator review.",
            'redemption_ref': redemption_ref,
            'redemption_id': redemption_id,
            'points_deducted': pts_cost,
            'new_balance': new_balance
        }

    except Exception as e:
        db.rollback()
        return {'success': False, 'error': f"Database error: {str(e)}", 'status': 500}


def process_redemption(db, redemption_id, admin_user_id, new_status, notes=None):
    """
    Administrator approves, rejects, fulfils or cancels a redemption.
    - Rejected and cancelled redemptions trigger a REFUND_CREDIT ledger entry.
    - Never edits the original REDEMPTION_DEBIT transaction.
    """
    rdm = db.execute(
        """SELECT rr.*, d.reward_points, d.user_id AS donor_user_id
           FROM reward_redemptions rr
           JOIN donors d ON rr.donor_id = d.id
           WHERE rr.id = ?""",
        (redemption_id,)
    ).fetchone()
    if not rdm:
        return {'success': False, 'error': 'Redemption not found.', 'status': 404}

    cur_status = rdm['status']
    new_status = new_status.upper()

    # Valid status transitions
    valid_transitions = {
        'PENDING': {'APPROVED', 'REJECTED', 'CANCELLED'},
        'APPROVED': {'FULFILLED', 'CANCELLED'},
        'REJECTED': set(),
        'FULFILLED': set(),
        'CANCELLED': set()
    }

    if new_status not in VALID_REDEMPTION_STATUSES:
        return {'success': False, 'error': f"Invalid status: {new_status}", 'status': 400}

    if new_status not in valid_transitions.get(cur_status, set()):
        return {
            'success': False,
            'error': f"Cannot transition from {cur_status} to {new_status}.",
            'status': 400
        }

    now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    clean_notes = (notes or '').strip()

    try:
        db.execute(
            """UPDATE reward_redemptions SET status = ?, admin_notes = ?,
               rejection_reason = ?, reviewed_by_user_id = ?, reviewed_at = ?
               WHERE id = ?""",
            (new_status, clean_notes,
             clean_notes if new_status == 'REJECTED' else rdm['rejection_reason'],
             admin_user_id, now_str, redemption_id)
        )

        # Refund on REJECTED or CANCELLED
        if new_status in ('REJECTED', 'CANCELLED'):
            pts_refund = rdm['points_deducted']
            new_balance = rdm['reward_points'] + pts_refund
            db.execute("UPDATE donors SET reward_points = ? WHERE id = ?", (new_balance, rdm['donor_id']))
            db.execute(
                """INSERT INTO points_transactions
                   (donor_id, transaction_type, points, balance_after, description, related_redemption_id)
                   VALUES (?, 'REFUND_CREDIT', ?, ?, ?, ?)""",
                (rdm['donor_id'], pts_refund, new_balance,
                 f"Refund for {new_status.lower()} redemption Ref {rdm['redemption_ref']}. {clean_notes}",
                 redemption_id)
            )

            # Restore stock if limited
            if new_status in ('REJECTED', 'CANCELLED'):
                reward_stock = db.execute(
                    "SELECT stock_quantity FROM rewards_catalogue WHERE id = ?", (rdm['reward_id'],)
                ).fetchone()
                if reward_stock and reward_stock['stock_quantity'] != -1:
                    db.execute(
                        "UPDATE rewards_catalogue SET stock_quantity = stock_quantity + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (rdm['reward_id'],)
                    )

        db.execute(
            """INSERT INTO rewards_audit_log (actor_user_id, actor_role, action, target_type, target_id, details)
               VALUES (?, 'admin', ?, 'redemption', ?, ?)""",
            (admin_user_id, f"REDEMPTION_{new_status}", redemption_id,
             f"Redemption {rdm['redemption_ref']} → {new_status}. {clean_notes}")
        )
        from notifications import notify_donor
        notify_donor(
            db,
            donor_id=rdm['donor_id'],
            event_type=f'REDEMPTION_{new_status}',
            category='REWARDS',
            title=f'Reward Redemption {new_status.title()}',
            message=f'Your reward redemption {rdm["redemption_ref"]} ({rdm["reward_name_snapshot"]}) is now {new_status}.',
            priority='IMPORTANT' if new_status in ('APPROVED', 'REJECTED') else 'NORMAL',
            related_entity_type='reward_redemption',
            related_entity_id=redemption_id,
            navigation_target='/donor/rewards',
            deduplication_key=f'donor_rdm_{redemption_id}_{new_status}',
            actor_user_id=admin_user_id,
        )
        db.commit()

        return {
            'success': True,
            'message': f"Redemption {rdm['redemption_ref']} updated to {new_status}.",
            'new_status': new_status
        }

    except Exception as e:
        db.rollback()
        return {'success': False, 'error': f"Database error: {str(e)}", 'status': 500}


# ---------------------------------------------------------------------------
# Admin Helpers
# ---------------------------------------------------------------------------

def get_all_redemptions(db, status_filter=None, limit=50):
    """Administrator view of all redemption requests."""
    q = """SELECT rr.*, d.full_name AS donor_name, d.blood_group,
                  rc.category, rc.description AS reward_description
           FROM reward_redemptions rr
           JOIN donors d ON rr.donor_id = d.id
           JOIN rewards_catalogue rc ON rr.reward_id = rc.id"""
    params = []
    if status_filter and status_filter.upper() in VALID_REDEMPTION_STATUSES:
        q += " WHERE rr.status = ?"
        params.append(status_filter.upper())
    q += " ORDER BY rr.created_at DESC LIMIT ?"
    params.append(limit)
    rows = db.execute(q, params).fetchall()
    return [dict(r) for r in rows]


def seed_demo_rewards(db, admin_user_id=None):
    """Seed demonstration rewards catalogue entries (academic demo only)."""
    existing = db.execute("SELECT COUNT(*) AS cnt FROM rewards_catalogue").fetchone()
    if existing['cnt'] > 0:
        return  # Already seeded

    demo_rewards = [
        # Goodies
        ("BLOODCY Hero T-Shirt (Demo)", "Limited-edition BLOODCY blood donor hero T-shirt. Academic demonstration item — not a real product.", "GOODIE", 200, 50),
        ("Donor Water Bottle (Demo)", "Stainless steel insulated water bottle with BLOODCY branding. Academic demonstration item.", "GOODIE", 150, 100),
        ("Gratitude Gift Hamper (Demo)", "Appreciation hamper with snacks and wellness items. Academic demonstration item.", "GOODIE", 300, 20),
        # Certificates
        ("Voluntary Donor Certificate (Demo)", "Personalized certificate recognizing your voluntary blood donation contribution. Academic demonstration — not an official certificate.", "CERTIFICATE", 50, -1),
        ("Emergency Response Hero Certificate (Demo)", "Certificate honouring your O- / AB- emergency response donation. Academic demonstration.", "CERTIFICATE", 100, -1),
        ("Lifetime Donor Recognition (Demo)", "Special recognition certificate for cumulative donation milestones. Academic demonstration.", "CERTIFICATE", 500, -1),
        # Health Coupons
        ("Free CBC Blood Test Coupon (Demo)", "Complimentary complete blood count test voucher at partnered demonstration clinic. Academic demo — not a real medical coupon.", "HEALTH_COUPON", 150, 30),
        ("Wellness Checkup Voucher (Demo)", "Comprehensive wellness screening voucher. Academic demonstration — not a real healthcare agreement.", "HEALTH_COUPON", 250, 25),
        ("Nutrition Consultation Coupon (Demo)", "One-hour session with fictional demonstration nutritionist. Academic demo — not a real service.", "HEALTH_COUPON", 180, 40),
    ]

    for name, desc, cat, pts, stock in demo_rewards:
        db.execute(
            """INSERT OR IGNORE INTO rewards_catalogue
               (reward_name, description, category, points_required, stock_quantity, is_active, is_demo, demo_disclaimer, created_by_user_id)
               VALUES (?, ?, ?, ?, ?, 1, 1, 'Academic Demonstration Reward — not a real commercial offering.', ?)""",
            (name, desc, cat, pts, stock, admin_user_id)
        )
