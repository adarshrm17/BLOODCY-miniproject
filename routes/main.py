from flask import render_template, redirect, url_for, session, jsonify, request, g, make_response
from . import bp
from db import get_db
from auth import (
    login_required,
    donor_required,
    hospital_required,
    medical_staff_required,
    hospital_or_medical_staff_required,
    admin_required
)

# 1. Public Landing & Login Screen
@bp.route('/')
@bp.route('/index.html')
@bp.route('/landing-login.html')
@bp.route('/login')
def index():
    # If already logged in, redirect to respective dashboard
    if 'user_id' in session:
        role = session.get('role')
        if role == 'donor':
            return redirect(url_for('main.donor_dashboard'))
        elif role == 'hospital':
            return redirect(url_for('main.hospital_dashboard'))
        elif role == 'medical_staff':
            return redirect(url_for('main.medical_dashboard'))
        elif role == 'admin':
            return redirect(url_for('main.admin_dashboard'))
    resp = make_response(render_template('landing-login.html'))
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    return resp


# 2. Donor Registration Screen (Public)
@bp.route('/register/donor')
@bp.route('/donor-registration.html')
def donor_registration():
    return render_template('donor-registration.html')


# 3. Hospital Registration Screen (Public)
@bp.route('/register/hospital')
@bp.route('/hospital-registration.html')
def hospital_registration():
    return render_template('hospital-registration.html')


# 4. Donor Dashboard Screen (Donors Only)
@bp.route('/donor/dashboard')
@bp.route('/donor-dashboard.html')
@donor_required
def donor_dashboard():
    db = get_db()
    donor = db.execute("SELECT * FROM donors WHERE user_id = ?", (session['user_id'],)).fetchone()
    active_req = None
    user_response = None
    notifications = []
    unread_count = 0
    verification = None
    confirmed_donations_count = 0
    last_donation_date = None
    if donor:
        from verification import get_or_create_donor_verification
        verification = get_or_create_donor_verification(db, donor['id'])

        from escalation import get_compatible_recipient_groups
        compatible_groups = get_compatible_recipient_groups(donor['blood_group'])
        placeholders = ','.join(['?'] * len(compatible_groups))

        active_query = f"""
            SELECT br.*, h.hospital_name, h.address AS hospital_address, h.phone AS hospital_phone
            FROM blood_requests br
            JOIN hospitals h ON br.hospital_id = h.id
            WHERE (br.blood_group IN ({placeholders}) OR br.id IN (SELECT request_id FROM request_notifications WHERE donor_id = ?))
              AND br.status IN ('OPEN', 'ACTIVE', 'ESCALATED')
            ORDER BY br.created_at DESC LIMIT 1
        """
        active_params = list(compatible_groups) + [donor['id']]
        active_req = db.execute(active_query, active_params).fetchone()

        if active_req:
            user_response = db.execute(
                "SELECT * FROM donor_responses WHERE request_id = ? AND donor_id = ?",
                (active_req['id'], donor['id'])
            ).fetchone()

        # All active emergency requests compatible with donor
        all_reqs_query = f"""
            SELECT br.*, h.hospital_name, h.address AS hospital_address, h.phone AS hospital_phone,
                   dr.response AS my_response, dr.responded_at AS my_responded_at
            FROM blood_requests br
            JOIN hospitals h ON br.hospital_id = h.id
            LEFT JOIN donor_responses dr ON dr.request_id = br.id AND dr.donor_id = ?
            WHERE (br.blood_group IN ({placeholders}) OR br.id IN (SELECT request_id FROM request_notifications WHERE donor_id = ?))
              AND br.status IN ('OPEN', 'ACTIVE', 'ESCALATED')
            ORDER BY br.created_at DESC
        """
        all_requests = db.execute(all_reqs_query, [donor['id']] + list(compatible_groups) + [donor['id']]).fetchall()

        # Donation History
        donation_history = db.execute("""
            SELECT dr.id AS response_id, dr.response, dr.responded_at,
                   br.request_code, br.blood_group, br.units_needed, br.urgency_level, br.status AS request_status,
                   h.hospital_name, h.address AS hospital_address,
                   dc.id AS confirmation_id, dc.points_awarded, dc.doctor_name, dc.confirmed_at,
                   (dc.revoked_at IS NOT NULL) AS revoked
            FROM donor_responses dr
            JOIN blood_requests br ON dr.request_id = br.id
            JOIN hospitals h ON br.hospital_id = h.id
            LEFT JOIN donation_confirmations dc ON dc.request_id = br.id AND dc.donor_id = dr.donor_id
            WHERE dr.donor_id = ?
            ORDER BY dr.responded_at DESC
        """, (donor['id'],)).fetchall()

        notifications = db.execute("""
            SELECT rn.*, br.request_code, br.blood_group, br.units_needed, br.urgency_level, h.hospital_name
            FROM request_notifications rn
            JOIN blood_requests br ON rn.request_id = br.id
            JOIN hospitals h ON br.hospital_id = h.id
            WHERE rn.donor_id = ?
            ORDER BY rn.created_at DESC LIMIT 10
        """, (donor['id'],)).fetchall()

        unread_cur = db.execute(
            "SELECT COUNT(*) AS c FROM request_notifications WHERE donor_id = ? AND is_read = 0",
            (donor['id'],)
        ).fetchone()
        unread_count = unread_cur['c'] if unread_cur else 0

        conf_summary = db.execute(
            """SELECT COUNT(*) AS cnt, MAX(donation_date) AS last_date
               FROM donation_confirmations
               WHERE donor_id = ? AND confirmation_status = 'CONFIRMED'""",
            (donor['id'],)
        ).fetchone()
        confirmed_donations_count = conf_summary['cnt'] if conf_summary else 0
        last_donation_date = conf_summary['last_date'] if conf_summary else None

        from certificates import get_donor_certificates
        certificates = get_donor_certificates(db, donor['id'])

        # Real DB-backed Recent Activity (donations + reward redemptions, kept distinct from certificates)
        recent_activity = []
        for h in donation_history:
            if h['confirmation_id'] and not h['revoked']:
                recent_activity.append({
                    'kind': 'DONATION',
                    'icon': 'check_circle',
                    'icon_color': 'text-success',
                    'title': f"Completed Donation — {h['request_code']} ({h['blood_group']})",
                    'subtitle': f"{h['hospital_name']} • +{h['points_awarded'] or 0} non-monetary reward points",
                    'date': str(h['confirmed_at'] or h['responded_at'] or '')[:10]
                })
        redemption_rows = db.execute(
            """SELECT redemption_ref, reward_name_snapshot, points_deducted, status, created_at
               FROM reward_redemptions
               WHERE donor_id = ?
               ORDER BY created_at DESC, id DESC LIMIT 5""",
            (donor['id'],)
        ).fetchall()
        for rdm in redemption_rows:
            recent_activity.append({
                'kind': 'REWARD_REDEMPTION',
                'icon': 'redeem',
                'icon_color': 'text-primary',
                'title': f"Reward Redemption Voucher — {rdm['reward_name_snapshot']}",
                'subtitle': f"-{rdm['points_deducted']} points • Voucher {rdm['redemption_ref']} ({rdm['status']})",
                'date': str(rdm['created_at'] or '')[:10]
            })
        recent_activity.sort(key=lambda x: x['date'], reverse=True)
        recent_activity = recent_activity[:6]

    return render_template(
        'donor-dashboard.html',
        donor=donor,
        verification=verification,
        active_req=active_req,
        user_response=user_response,
        all_requests=all_requests if donor else [],
        donation_history=donation_history if donor else [],
        notifications=notifications,
        unread_count=unread_count,
        confirmed_donations_count=confirmed_donations_count,
        last_donation_date=last_donation_date,
        certificates=certificates if donor else [],
        recent_activity=recent_activity if donor else []
    )


# 5. Donor Verification Screen (Donors Only)
@bp.route('/donor/verification')
@bp.route('/donor-verification.html')
@donor_required
def donor_verification():
    db = get_db()
    donor = db.execute("SELECT * FROM donors WHERE user_id = ?", (session['user_id'],)).fetchone()
    verification = None
    declaration = None
    logs = []
    if donor:
        from verification import get_donor_verification_details, mask_document_number
        details = get_donor_verification_details(db, donor['id'])
        raw_v = details['verification']
        if raw_v:
            v_dict = dict(raw_v)
            v_dict['id_document_number'] = mask_document_number(v_dict.get('id_document_number'))
            verification = v_dict
        else:
            verification = None
        declaration = details['declaration']
        logs = details['logs']

    return render_template(
        'donor-verification.html',
        donor=donor,
        verification=verification,
        declaration=declaration,
        logs=logs
    )


# 6. Donor Rewards & Recognition Screen (Donors Only)
@bp.route('/donor/rewards')
@bp.route('/donor-rewards.html')
@donor_required
def donor_rewards():
    db = get_db()
    donor = db.execute("SELECT * FROM donors WHERE user_id = ?", (session['user_id'],)).fetchone()
    wallet = None
    catalogue = []
    if donor:
        from rewards import get_donor_wallet, get_rewards_catalogue
        wallet_res = get_donor_wallet(
            db, donor['id'],
            requesting_user_id=session['user_id'],
            requesting_role='donor'
        )
        if wallet_res.get('success'):
            wallet = wallet_res
        catalogue = get_rewards_catalogue(db, active_only=True)
    return render_template(
        'donor-rewards.html',
        donor=donor,
        wallet=wallet,
        catalogue=catalogue
    )


# 7. Hospital Dashboard Screen (Hospital Coordinators Only)
@bp.route('/hospital/dashboard')
@bp.route('/hospital-dashboard.html')
@hospital_required
def hospital_dashboard():
    db = get_db()
    hospital = g.hospital or db.execute("SELECT * FROM hospitals WHERE user_id = ?", (session['user_id'],)).fetchone()
    reqs = []
    stats = {'total': 0, 'pending': 0, 'responses': 0, 'confirmed': 0}

    if hospital:
        reqs = db.execute("""
            SELECT br.*,
                   (SELECT COUNT(*) FROM donor_responses dr WHERE dr.request_id = br.id) AS total_responses,
                   (SELECT COUNT(*) FROM donor_responses dr WHERE dr.request_id = br.id AND dr.response = 'ACCEPT') AS accepted_responses,
                   (SELECT COUNT(DISTINCT donor_id) FROM request_notifications rn WHERE rn.request_id = br.id) AS donors_notified_count
            FROM blood_requests br
            WHERE br.hospital_id = ?
            ORDER BY br.created_at DESC
        """, (hospital['id'],)).fetchall()

        stats['total'] = len(reqs)
        stats['total_accepted'] = 0
        stats['pending_units'] = 0
        for r in reqs:
            stats['total_accepted'] += r['accepted_responses']
            if r['status'] in ('OPEN', 'ACTIVE', 'ESCALATED'):
                stats['pending'] += 1
                stats['pending_units'] += max(0, r['units_needed'] - r['accepted_responses'])
            elif r['status'] in ('FULFILLED', 'CLOSED'):
                stats['confirmed'] += 1
            stats['responses'] += r['total_responses']

    return render_template(
        'hospital-dashboard.html',
        hospital=hospital,
        requests=reqs,
        stats=stats,
        user_role='hospital',
        pending_confirmations=[],
        confirmation_history=[]
    )


# 7b. Medical Staff Dashboard Screen (Authorized Medical Staff Only)
@bp.route('/medical/dashboard')
@bp.route('/medical-staff-dashboard.html')
@medical_staff_required
def medical_dashboard():
    db = get_db()
    hospital = g.hospital
    pending_confirmations = []
    confirmation_history = []
    level3_queue = []

    if hospital:
        from verification import get_medical_level3_queue
        level3_queue = get_medical_level3_queue(db)

        pending_confirmations = db.execute("""
            SELECT dr.donor_id, d.full_name AS donor_name, d.blood_group,
                   br.id AS request_id, br.request_code, br.urgency_level, br.units_needed,
                   br.location_details, h.hospital_name, dr.responded_at
            FROM donor_responses dr
            JOIN donors d ON dr.donor_id = d.id
            JOIN blood_requests br ON dr.request_id = br.id
            JOIN hospitals h ON br.hospital_id = h.id
            LEFT JOIN donation_confirmations dc ON dc.donor_id = dr.donor_id AND dc.request_id = dr.request_id
            WHERE br.hospital_id = ?
              AND dr.response = 'ACCEPT'
              AND dc.id IS NULL
            ORDER BY dr.responded_at DESC
        """, (hospital['id'],)).fetchall()

        confirmation_history = db.execute("""
            SELECT dc.*, d.full_name AS donor_name, d.blood_group,
                   br.request_code, h.hospital_name,
                   dcert.certificate_id, dcert.certificate_type, dcert.milestone_count
            FROM donation_confirmations dc
            JOIN donors d ON dc.donor_id = d.id
            JOIN blood_requests br ON dc.request_id = br.id
            JOIN hospitals h ON br.hospital_id = h.id
            LEFT JOIN donation_certificates dcert ON dcert.confirmation_id = dc.id
            WHERE br.hospital_id = ?
            ORDER BY dc.confirmed_at DESC, dc.id DESC
            LIMIT 50
        """, (hospital['id'],)).fetchall()

    return render_template(
        'medical-staff-dashboard.html',
        hospital=hospital,
        level3_queue=level3_queue,
        pending_confirmations=pending_confirmations,
        confirmation_history=confirmation_history,
        user_role='medical_staff'
    )


# 8. Request Tracking & Escalation Screen (Hospitals Only)
@bp.route('/hospital/requests')
@bp.route('/request-tracking-escalation.html')
@hospital_required
def request_tracking():
    db = get_db()
    hospital = g.hospital or db.execute("SELECT * FROM hospitals WHERE user_id = ?", (session['user_id'],)).fetchone()
    req_id = request.args.get('id')
    req_code = request.args.get('code')
    current_req = None
    timeline = []
    responses = []
    escalations = []
    notifications = []
    backup_activations = []
    suggested_blood_banks = []

    if hospital:
        if req_id:
            current_req = db.execute(
                "SELECT br.*, h.hospital_name FROM blood_requests br JOIN hospitals h ON br.hospital_id = h.id WHERE br.id = ? AND br.hospital_id = ?",
                (req_id, hospital['id'])
            ).fetchone()
        elif req_code:
            current_req = db.execute(
                "SELECT br.*, h.hospital_name FROM blood_requests br JOIN hospitals h ON br.hospital_id = h.id WHERE br.request_code = ? AND br.hospital_id = ?",
                (req_code, hospital['id'])
            ).fetchone()
        else:
            current_req = db.execute(
                "SELECT br.*, h.hospital_name FROM blood_requests br JOIN hospitals h ON br.hospital_id = h.id WHERE br.hospital_id = ? ORDER BY br.created_at DESC LIMIT 1",
                (hospital['id'],)
            ).fetchone()

        if current_req:
            timeline = db.execute(
                "SELECT * FROM request_logs WHERE request_id = ? ORDER BY timestamp ASC, id ASC",
                (current_req['id'],)
            ).fetchall()
            responses = db.execute("""
                SELECT dr.*, d.full_name, d.blood_group, d.city, d.phone
                FROM donor_responses dr
                JOIN donors d ON dr.donor_id = d.id
                WHERE dr.request_id = ?
                ORDER BY dr.responded_at ASC
            """, (current_req['id'],)).fetchall()
            escalations = db.execute("""
                SELECT * FROM request_escalations
                WHERE request_id = ?
                ORDER BY triggered_at ASC, id ASC
            """, (current_req['id'],)).fetchall()
            notifications = db.execute("""
                SELECT rn.*, d.full_name, d.blood_group
                FROM request_notifications rn
                JOIN donors d ON rn.donor_id = d.id
                WHERE rn.request_id = ?
                ORDER BY rn.created_at ASC
            """, (current_req['id'],)).fetchall()

            from backup_donor import get_backup_activation_history, get_nearby_blood_bank_suggestions
            backup_activations = get_backup_activation_history(db, current_req['id'])
            suggested_blood_banks = get_nearby_blood_bank_suggestions(
                db, current_req['blood_group'],
                hospital_lat=hospital['latitude'] if 'latitude' in hospital.keys() else 12.9667,
                hospital_lon=hospital['longitude'] if 'longitude' in hospital.keys() else 77.6000
            )

    return render_template(
        'request-tracking-escalation.html',
        hospital=hospital,
        current_req=current_req,
        timeline=timeline,
        responses=responses,
        escalations=escalations,
        notifications=notifications,
        backup_activations=backup_activations if current_req else [],
        suggested_blood_banks=suggested_blood_banks if current_req else []
    )


# 9. Backup Donors Screen (Hospitals Only)
@bp.route('/hospital/backup-donors')
@bp.route('/backup-donors.html')
@hospital_required
def backup_donors():
    db = get_db()
    hospital = g.hospital or db.execute("SELECT * FROM hospitals WHERE user_id = ?", (session['user_id'],)).fetchone()
    req_id = request.args.get('id')
    req_code = request.args.get('code')
    current_req = None
    activations = []
    standby_donors = []
    suggested_blood_banks = []

    if hospital:
        if req_id:
            current_req = db.execute(
                "SELECT br.*, h.hospital_name FROM blood_requests br JOIN hospitals h ON br.hospital_id = h.id WHERE br.id = ? AND br.hospital_id = ?",
                (req_id, hospital['id'])
            ).fetchone()
        elif req_code:
            current_req = db.execute(
                "SELECT br.*, h.hospital_name FROM blood_requests br JOIN hospitals h ON br.hospital_id = h.id WHERE br.request_code = ? AND br.hospital_id = ?",
                (req_code, hospital['id'])
            ).fetchone()
        else:
            current_req = db.execute(
                "SELECT br.*, h.hospital_name FROM blood_requests br JOIN hospitals h ON br.hospital_id = h.id WHERE br.hospital_id = ? ORDER BY br.created_at DESC LIMIT 1",
                (hospital['id'],)
            ).fetchone()

        if current_req:
            from backup_donor import (
                get_backup_activation_history,
                get_standby_backup_donors_for_request,
                get_nearby_blood_bank_suggestions
            )
            activations = get_backup_activation_history(db, current_req['id'])
            standby_donors = get_standby_backup_donors_for_request(
                db, current_req['id'], current_req['blood_group'], limit=6
            )
            suggested_blood_banks = get_nearby_blood_bank_suggestions(
                db, current_req['blood_group'],
                hospital_lat=hospital['latitude'] if 'latitude' in hospital.keys() else 12.9667,
                hospital_lon=hospital['longitude'] if 'longitude' in hospital.keys() else 77.6000
            )

    return render_template(
        'backup-donors.html',
        hospital=hospital,
        current_req=current_req,
        activations=activations,
        standby_donors=standby_donors,
        suggested_blood_banks=suggested_blood_banks
    )


# 10. Administrator Dashboard Screen (Admins Only)
@bp.route('/admin/dashboard')
@bp.route('/administrator-dashboard.html')
@admin_required
def admin_dashboard():
    db = get_db()
    
    # 1. Verification Queue for Objective 6 review
    raw_queue = db.execute("""
        SELECT d.id AS donor_id, d.full_name, d.blood_group, d.phone, d.city, d.verification_level,
               dv.otp_verified, dv.id_status, dv.id_document_type, dv.id_document_number,
               dv.id_submitted_at, dv.id_reviewed_at, dv.id_rejection_reason,
               dv.declaration_verified, dv.verification_badge,
               dv.medically_confirmed_at, dv.medical_reviewer_name, dv.medical_notes,
               rd.id AS declaration_id, rd.signature_data
        FROM donors d
        LEFT JOIN donor_verifications dv ON d.id = dv.donor_id
        LEFT JOIN registration_declarations rd ON d.user_id = rd.user_id AND rd.declaration_type = 'DONOR_VOLUNTARY'
        ORDER BY 
          CASE WHEN dv.id_status = 'PENDING_REVIEW' THEN 0 
               WHEN dv.verification_badge = 'UNVERIFIED' THEN 1 
               ELSE 2 END ASC,
          d.created_at DESC
    """).fetchall()

    from verification import mask_document_number
    queue = []
    for q in raw_queue:
        item = dict(q)
        item['id_status'] = item.get('id_status') or 'NOT_SUBMITTED'
        item['verification_badge'] = item.get('verification_badge') or 'UNVERIFIED'
        item['id_document_number'] = mask_document_number(item.get('id_document_number'))
        queue.append(item)

    # 2. Donors List (Donor Management)
    donors = db.execute("""
        SELECT d.*, u.email, COALESCE(dv.verification_badge, 'UNVERIFIED') AS verification_badge
        FROM donors d
        JOIN users u ON d.user_id = u.id
        LEFT JOIN donor_verifications dv ON d.id = dv.donor_id
        ORDER BY d.created_at DESC
    """).fetchall()

    # 3. Hospitals List (Hospital Management)
    hospitals = db.execute("""
        SELECT h.*, u.email
        FROM hospitals h
        JOIN users u ON h.user_id = u.id
        ORDER BY h.created_at DESC
    """).fetchall()

    # 4. Blood Requests List (Request Monitoring)
    requests = db.execute("""
        SELECT br.*, h.hospital_name,
               (SELECT COUNT(*) FROM donor_responses dr WHERE dr.request_id = br.id) AS response_count,
               (SELECT COUNT(DISTINCT donor_id) FROM request_notifications rn WHERE rn.request_id = br.id) AS notified_count
        FROM blood_requests br
        JOIN hospitals h ON br.hospital_id = h.id
        ORDER BY br.created_at DESC LIMIT 20
    """).fetchall()

    # 5. System KPIs
    total_donors = len(donors)
    medically_confirmed = sum(1 for d in donors if d['verification_badge'] == 'MEDICALLY_CONFIRMED')
    partner_hospitals = len(hospitals)
    pending_verifications = sum(1 for q in queue if (q['id_status'] == 'PENDING_REVIEW' or q['verification_badge'] == 'UNVERIFIED'))
    active_escalations = sum(1 for r in requests if r['status'] == 'ESCALATED')

    stats = {
        'total_donors': total_donors,
        'medically_confirmed': medically_confirmed,
        'partner_hospitals': partner_hospitals,
        'pending_verifications': pending_verifications,
        'active_escalations': active_escalations
    }

    # 6. Rewards Management Data (Objective 5)
    from rewards import get_rewards_catalogue, get_all_redemptions
    rewards = get_rewards_catalogue(db, active_only=False)
    redemptions = get_all_redemptions(db, limit=50)
    confirmations = db.execute("""
        SELECT dc.*, d.full_name, br.request_code, br.blood_group, br.urgency_level, h.hospital_name, u.email AS doctor_email
        FROM donation_confirmations dc
        JOIN donors d ON dc.donor_id = d.id
        JOIN blood_requests br ON dc.request_id = br.id
        JOIN hospitals h ON br.hospital_id = h.id
        JOIN users u ON dc.confirmed_by_user_id = u.id
        ORDER BY dc.confirmed_at DESC LIMIT 50
    """).fetchall()

    from certificates import get_all_certificates
    certificates = get_all_certificates(db, limit=100)

    return render_template(
        'administrator-dashboard.html',
        queue=queue,
        donors=donors,
        hospitals=hospitals,
        requests=requests,
        stats=stats,
        rewards=rewards,
        redemptions=redemptions,
        confirmations=confirmations,
        certificates=certificates
    )


# Logout Route
@bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('main.index'))


# Foundation API Health & Database Connectivity Check
@bp.route('/api/status')
def api_status():
    try:
        db = get_db()
        users_count = db.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()['cnt']
        return jsonify({
            'status': 'healthy',
            'application': 'BLOODCY Smart Blood Emergency Coordination System',
            'database': 'connected',
            'total_users': users_count,
            'foundation_ready': True
        }), 200
    except Exception as e:
        return jsonify({
            'status': 'error',
            'database': 'disconnected',
            'error': str(e)
        }), 500
