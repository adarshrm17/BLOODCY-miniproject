import random
import string
from datetime import datetime, timezone
from flask import Blueprint, request, jsonify, session, g, current_app
from db import get_db
from notifications import (
    notify_donor,
    notify_hospital_coordinators,
    notify_hospital_medical_staff,
)
from auth import (
    login_required,
    hospital_required,
    donor_required,
    medical_staff_required,
    validate_csrf_token
)
from escalation import (
    escalate_request,
    process_all_pending_escalations,
    get_donor_notifications,
    mark_notification_as_read,
    mark_all_notifications_as_read,
    get_eligible_donors_for_request
)
from backup_donor import (
    report_donor_ineligibility,
    get_nearby_blood_bank_suggestions,
    get_backup_activation_history,
    VALID_REASON_CATEGORIES
)

requests_bp = Blueprint('requests', __name__, url_prefix='/api')

VALID_BLOOD_GROUPS = {'A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-'}
VALID_URGENCY_LEVELS = {'CRITICAL', 'URGENT', 'STANDARD'}
VALID_STATUSES = {'ACTIVE', 'OPEN', 'FULFILLED', 'ESCALATED', 'EXPIRED', 'CANCELLED', 'CLOSED'}
VALID_RESPONSES = {'ACCEPT', 'DECLINE', 'UNAVAILABLE'}


def generate_unique_request_code(db):
    """Generate a human-readable unique request code such as REQ-2026-0842."""
    year = datetime.now(timezone.utc).year
    for _ in range(100):
        suffix = f"{random.randint(100, 9999):04d}"
        code = f"REQ-{year}-{suffix}"
        cur = db.execute("SELECT 1 FROM blood_requests WHERE request_code = ?", (code,))
        if not cur.fetchone():
            return code
    # Fallback with random alphanumeric
    rand_chars = ''.join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"REQ-{year}-{rand_chars}"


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


def log_request_event(db, request_id, event_type, details, actor_id=None, actor_role=None):
    """Record an immutable chronological event in request_logs."""
    db.execute(
        """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role, timestamp)
           VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)""",
        (request_id, event_type, details, actor_id, actor_role)
    )


# -------------------------------------------------------------------------
# HOSPITAL ENDPOINTS
# -------------------------------------------------------------------------

@requests_bp.route('/hospital/requests', methods=['POST'])
@hospital_required
def create_hospital_request():
    """
    Objective 1: Hospital creates an emergency blood request.
    Validates blood group, units needed, urgency level.
    Generates unique request code, stores UTC timestamp and audit log.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    data = request.get_json(silent=True) or request.form.to_dict()

    # Retrieve current hospital profile
    hospital = db.execute(
        "SELECT id, hospital_name, city FROM hospitals WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not hospital:
        return jsonify({"error": "Hospital profile not found", "status": 404}), 404

    blood_group = (data.get('blood_group') or '').strip().upper()
    units_raw = data.get('units_needed') or data.get('units') or 1
    urgency_level = (data.get('urgency_level') or data.get('urgency') or 'CRITICAL').strip().upper()
    patient_id_code = (data.get('patient_id_code') or '').strip()
    notes = (data.get('notes') or '').strip()
    location_details = (data.get('location_details') or data.get('location') or '').strip()

    # Validation
    if blood_group not in VALID_BLOOD_GROUPS:
        return jsonify({
            "error": f"Invalid blood group. Must be one of {sorted(list(VALID_BLOOD_GROUPS))}",
            "status": 400
        }), 400

    try:
        units_needed = int(units_raw)
        if units_needed < 1 or units_needed > 20:
            return jsonify({"error": "Units needed must be between 1 and 20", "status": 400}), 400
    except (ValueError, TypeError):
        return jsonify({"error": "Units needed must be an integer", "status": 400}), 400

    if urgency_level not in VALID_URGENCY_LEVELS:
        return jsonify({
            "error": f"Invalid urgency level. Must be one of {sorted(list(VALID_URGENCY_LEVELS))}",
            "status": 400
        }), 400

    if not patient_id_code:
        patient_id_code = f"PAT-EMERG-{random.randint(1000, 9999)}"

    # Generate unique request code
    request_code = generate_unique_request_code(db)

    # Insert blood request
    db.execute(
        """INSERT INTO blood_requests 
           (request_code, hospital_id, patient_id_code, blood_group, units_needed, 
            urgency_level, status, current_escalation_stage, last_escalated_at, notes, location_details)
           VALUES (?, ?, ?, ?, ?, ?, 'OPEN', 1, CURRENT_TIMESTAMP, ?, ?)""",
        (request_code, hospital['id'], patient_id_code, blood_group, units_needed,
         urgency_level, notes, location_details)
    )
    request_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

    # Chronological Audit Trail Entry
    log_details = f"Hospital '{hospital['hospital_name']}' created emergency request for {units_needed} units of {blood_group} (Urgency: {urgency_level})."
    log_request_event(db, request_id, 'REQUEST_CREATED', log_details, session['user_id'], 'hospital')

    # Objective 2: Dispatch initial notifications to Stage 1 donors
    batch_size = current_app.config.get('ESCALATION_BATCH_SIZE', 5) if current_app else 5
    stage1_donors = get_eligible_donors_for_request(db, request_id, blood_group, limit=batch_size, stage=1)
    for d in stage1_donors:
        title = f"Emergency Alert (Stage 1): {blood_group} Blood Needed"
        msg = f"{hospital['hospital_name']} requires {units_needed} units of {blood_group} blood ({urgency_level} urgency)."
        db.execute(
            """INSERT OR IGNORE INTO request_notifications 
               (request_id, donor_id, escalation_level, notification_type, delivery_status, is_read, title, message)
               VALUES (?, ?, 1, 'IN_APP', 'DELIVERED', 0, ?, ?)""",
            (request_id, d['id'], title, msg)
        )
        notify_donor(
            db,
            donor_id=d['id'],
            event_type='URGENT_BLOOD_REQUEST' if urgency_level in ('CRITICAL', 'URGENT') else 'NEW_BLOOD_REQUEST',
            category='REQUESTS',
            title=title,
            message=msg,
            priority='URGENT' if urgency_level == 'CRITICAL' else ('IMPORTANT' if urgency_level == 'URGENT' else 'NORMAL'),
            related_entity_type='blood_request',
            related_entity_id=request_id,
            navigation_target='/donor-dashboard.html#emergency-requests',
            deduplication_key=f'req_{request_id}_stage1_donor_{d["id"]}',
            actor_user_id=session.get('user_id'),
        )

    # Record Stage 1 escalation log
    db.execute(
        """INSERT INTO request_escalations (request_id, escalation_level, donors_targeted, escalation_status, notes)
           VALUES (?, 1, ?, 'TRIGGERED', 'Initial Stage 1 notification dispatched.')""",
        (request_id, len(stage1_donors))
    )

    if stage1_donors:
        log_request_event(
            db, request_id, 'DONORS_NOTIFIED',
            f"{len(stage1_donors)} Stage 1 compatible donors alerted in initial dispatch.",
            session['user_id'], 'hospital'
        )

    db.commit()

    created_req = db.execute(
        "SELECT * FROM blood_requests WHERE id = ?", (request_id,)
    ).fetchone()

    return jsonify({
        "success": True,
        "message": "Blood request created successfully",
        "request": {
            "id": created_req['id'],
            "request_code": created_req['request_code'],
            "hospital_id": created_req['hospital_id'],
            "patient_id_code": created_req['patient_id_code'],
            "blood_group": created_req['blood_group'],
            "units_needed": created_req['units_needed'],
            "urgency_level": created_req['urgency_level'],
            "status": created_req['status'],
            "notes": created_req['notes'],
            "location_details": created_req['location_details'],
            "created_at": created_req['created_at']
        }
    }), 201


@requests_bp.route('/hospital/requests', methods=['GET'])
@hospital_required
def get_hospital_requests():
    """
    Objective 1: Hospital retrieves all their own blood requests.
    Strict tenant isolation: Only returns requests for the logged-in hospital.
    """
    db = get_db()
    hospital = db.execute(
        "SELECT id, hospital_name, latitude, longitude FROM hospitals WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not hospital:
        return jsonify({"error": "Hospital profile not found", "status": 404}), 404

    # Fetch all requests belonging to this hospital
    requests_cur = db.execute(
        """SELECT br.*, 
                  (SELECT COUNT(*) FROM donor_responses dr WHERE dr.request_id = br.id) AS total_responses,
                  (SELECT COUNT(*) FROM donor_responses dr WHERE dr.request_id = br.id AND dr.response = 'ACCEPT') AS accepted_responses,
                  (SELECT COUNT(*) FROM donor_responses dr WHERE dr.request_id = br.id AND dr.response = 'DECLINE') AS declined_responses,
                  (SELECT COUNT(*) FROM donor_responses dr WHERE dr.request_id = br.id AND dr.response = 'UNAVAILABLE') AS unavailable_responses,
                  (SELECT COUNT(DISTINCT donor_id) FROM request_notifications rn WHERE rn.request_id = br.id) AS donors_notified_count
           FROM blood_requests br
           WHERE br.hospital_id = ?
           ORDER BY br.created_at DESC, br.id DESC""",
        (hospital['id'],)
    ).fetchall()

    requests_list = []
    total_count = len(requests_cur)
    open_count = 0
    fulfilled_count = 0
    total_responses_count = 0

    for r in requests_cur:
        if r['status'] in ('OPEN', 'ACTIVE', 'ESCALATED'):
            open_count += 1
        elif r['status'] in ('FULFILLED', 'CLOSED'):
            fulfilled_count += 1
        total_responses_count += r['total_responses']

        requests_list.append({
            "id": r['id'],
            "request_code": r['request_code'],
            "hospital_id": r['hospital_id'],
            "patient_id_code": r['patient_id_code'],
            "blood_group": r['blood_group'],
            "units_needed": r['units_needed'],
            "urgency_level": r['urgency_level'],
            "status": r['status'],
            "current_escalation_stage": r['current_escalation_stage'],
            "last_escalated_at": r['last_escalated_at'],
            "notes": r['notes'],
            "location_details": r['location_details'],
            "created_at": r['created_at'],
            "total_responses": r['total_responses'],
            "accepted_responses": r['accepted_responses'],
            "declined_responses": r['declined_responses'],
            "unavailable_responses": r['unavailable_responses'],
            "donors_notified_count": r['donors_notified_count']
        })

    return jsonify({
        "success": True,
        "hospital_name": hospital['hospital_name'],
        "requests": requests_list,
        "stats": {
            "total_requests": total_count,
            "open_requests": open_count,
            "fulfilled_requests": fulfilled_count,
            "total_donor_responses": total_responses_count
        }
    }), 200


@requests_bp.route('/hospital/requests/<int:req_id>', methods=['GET'])
@hospital_required
def get_hospital_request_detail(req_id):
    """
    Objective 1: Hospital views details, chronological timeline, and donor responses
    for a specific request owned by them.
    Cross-tenant isolation enforced: Rejects access if request belongs to another hospital.
    """
    db = get_db()
    hospital = db.execute(
        "SELECT id, hospital_name, latitude, longitude FROM hospitals WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not hospital:
        return jsonify({"error": "Hospital profile not found", "status": 404}), 404

    # Fetch request
    req = db.execute(
        """SELECT br.*, h.hospital_name, h.phone AS hospital_phone, h.city AS hospital_city
           FROM blood_requests br
           JOIN hospitals h ON br.hospital_id = h.id
           WHERE br.id = ?""",
        (req_id,)
    ).fetchone()

    if not req:
        return jsonify({"error": "Blood request not found", "status": 404}), 404

    # Strict Tenant Isolation Check
    if req['hospital_id'] != hospital['id']:
        return jsonify({
            "error": "Forbidden: You do not have permission to view requests belonging to another hospital",
            "status": 403
        }), 403

    # Fetch Chronological Event Logs (Ordered chronologically ASC)
    logs_cur = db.execute(
        """SELECT id, event_type, details, actor_id, actor_role, timestamp
           FROM request_logs
           WHERE request_id = ?
           ORDER BY timestamp ASC, id ASC""",
        (req_id,)
    ).fetchall()

    logs_list = [
        {
            "id": l['id'],
            "event_type": l['event_type'],
            "details": l['details'],
            "actor_id": l['actor_id'],
            "actor_role": l['actor_role'],
            "timestamp": l['timestamp']
        }
        for l in logs_cur
    ]

    # Fetch Donor Responses
    resp_cur = db.execute(
        """SELECT dr.id, dr.response, dr.response_notes, dr.responded_at,
                  d.id AS donor_id, d.full_name, d.blood_group, d.city, d.verification_level
           FROM donor_responses dr
           JOIN donors d ON dr.donor_id = d.id
           WHERE dr.request_id = ?
           ORDER BY dr.responded_at ASC, dr.id ASC""",
        (req_id,)
    ).fetchall()

    responses_list = [
        {
            "id": r['id'],
            "donor_id": r['donor_id'],
            "donor_name": r['full_name'],
            "blood_group": r['blood_group'],
            "city": r['city'],
            "verification_level": r['verification_level'],
            "response": r['response'],
            "response_notes": r['response_notes'],
            "responded_at": r['responded_at']
        }
        for r in resp_cur
    ]

    # Fetch Escalation History (Objective 2)
    esc_cur = db.execute(
        """SELECT id, escalation_level, donors_targeted, escalation_status, notes, triggered_at
           FROM request_escalations
           WHERE request_id = ?
           ORDER BY triggered_at ASC, id ASC""",
        (req_id,)
    ).fetchall()
    escalations_list = [
        {
            "id": e['id'],
            "escalation_level": e['escalation_level'],
            "donors_targeted": e['donors_targeted'],
            "escalation_status": e['escalation_status'],
            "notes": e['notes'],
            "triggered_at": e['triggered_at']
        }
        for e in esc_cur
    ]

    # Fetch Notified Donors (Objective 2)
    notif_cur = db.execute(
        """SELECT rn.id, rn.donor_id, rn.escalation_level, rn.delivery_status, rn.is_read, rn.created_at,
                  d.full_name, d.blood_group, d.city
           FROM request_notifications rn
           JOIN donors d ON rn.donor_id = d.id
           WHERE rn.request_id = ?
           ORDER BY rn.created_at ASC""",
        (req_id,)
    ).fetchall()
    notifications_list = [
        {
            "id": n['id'],
            "donor_id": n['donor_id'],
            "donor_name": n['full_name'],
            "blood_group": n['blood_group'],
            "city": n['city'],
            "escalation_level": n['escalation_level'],
            "delivery_status": n['delivery_status'],
            "is_read": bool(n['is_read']),
            "created_at": n['created_at']
        }
        for n in notif_cur
    ]

    # Fetch Backup Activations and Blood Bank Suggestions (Objective 7)
    backup_activations_list = get_backup_activation_history(db, req_id)
    blood_bank_suggestions = get_nearby_blood_bank_suggestions(
        db, req['blood_group'],
        hospital_lat=hospital['latitude'] if 'latitude' in hospital.keys() else 12.9667,
        hospital_lon=hospital['longitude'] if 'longitude' in hospital.keys() else 77.6000
    )

    return jsonify({
        "success": True,
        "request": {
            "id": req['id'],
            "request_code": req['request_code'],
            "hospital_id": req['hospital_id'],
            "hospital_name": req['hospital_name'],
            "patient_id_code": req['patient_id_code'],
            "blood_group": req['blood_group'],
            "units_needed": req['units_needed'],
            "urgency_level": req['urgency_level'],
            "status": req['status'],
            "current_escalation_stage": req['current_escalation_stage'],
            "last_escalated_at": req['last_escalated_at'],
            "notes": req['notes'],
            "location_details": req['location_details'],
            "created_at": req['created_at'],
            "expires_at": req['expires_at']
        },
        "timeline": logs_list,
        "responses": responses_list,
        "escalations": escalations_list,
        "notifications": notifications_list,
        "backup_activations": backup_activations_list,
        "suggested_blood_banks": blood_bank_suggestions
    }), 200


@requests_bp.route('/hospital/requests/<int:req_id>/status', methods=['POST'])
@hospital_required
def update_request_status(req_id):
    """
    Objective 1: Hospital updates blood request status (e.g. FULFILLED, CANCELLED, CLOSED).
    Enforces tenant isolation and records status change in chronological audit trail.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    hospital = db.execute(
        "SELECT id, hospital_name, latitude, longitude FROM hospitals WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not hospital:
        return jsonify({"error": "Hospital profile not found", "status": 404}), 404

    req = db.execute("SELECT * FROM blood_requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        return jsonify({"error": "Blood request not found", "status": 404}), 404

    # Strict Tenant Isolation Check
    if req['hospital_id'] != hospital['id']:
        return jsonify({
            "error": "Forbidden: You cannot modify requests belonging to another hospital",
            "status": 403
        }), 403

    data = request.get_json(silent=True) or request.form.to_dict()
    new_status = (data.get('status') or '').strip().upper()

    if new_status not in VALID_STATUSES:
        return jsonify({
            "error": f"Invalid status. Must be one of {sorted(list(VALID_STATUSES))}",
            "status": 400
        }), 400

    old_status = req['status']
    db.execute(
        "UPDATE blood_requests SET status = ? WHERE id = ?",
        (new_status, req_id)
    )

    # Log status change in chronological timeline
    details = f"Request status transitioned from {old_status} to {new_status} by hospital coordinator."
    log_request_event(db, req_id, 'STATUS_UPDATED', details, session['user_id'], 'hospital')

    # Objective 2: If request is terminal, halt escalation
    if new_status in ('FULFILLED', 'CANCELLED', 'CLOSED', 'EXPIRED'):
        db.execute(
            """INSERT INTO request_escalations (request_id, escalation_level, donors_targeted, escalation_status, notes)
               VALUES (?, ?, 0, 'HALTED', ?)""",
            (req_id, req['current_escalation_stage'], f"Escalation halted: request status updated to {new_status}.")
        )

    db.commit()

    # D05: Notify donors who responded or were notified for this request
    notified_donors = db.execute(
        """SELECT DISTINCT donor_id FROM request_notifications WHERE request_id = ?
           UNION SELECT DISTINCT donor_id FROM donor_responses WHERE request_id = ?""",
        (req_id, req_id),
    ).fetchall()
    for nd in notified_donors:
        notify_donor(
            db,
            donor_id=nd['donor_id'],
            event_type='REQUEST_STATUS_UPDATED',
            category='REQUESTS',
            title=f'Blood Request {req["request_code"]} Updated',
            message=f'Request {req["request_code"]} ({req["blood_group"]}) status changed to {new_status}.',
            priority='IMPORTANT' if new_status in ('CANCELLED', 'EXPIRED') else 'NORMAL',
            related_entity_type='blood_request',
            related_entity_id=req_id,
            navigation_target='/donor-dashboard.html#emergency-requests',
            deduplication_key=f'req_{req_id}_status_{new_status}_donor_{nd["donor_id"]}',
            actor_user_id=session.get('user_id'),
        )
    if new_status in ('EXPIRED', 'CANCELLED'):
        notify_hospital_coordinators(
            db,
            hospital_id=hospital['id'],
            event_type='REQUEST_TERMINAL_STATUS',
            category='REQUESTS',
            title=f'Request {req["request_code"]} {new_status.capitalize()}',
            message=f'Blood request {req["request_code"]} ({req["blood_group"]}) is now {new_status}.',
            priority='IMPORTANT',
            related_entity_type='blood_request',
            related_entity_id=req_id,
            navigation_target='/hospital/requests',
            deduplication_key=f'hosp_req_{req_id}_status_{new_status}',
            actor_user_id=session.get('user_id'),
        )
    notify_hospital_medical_staff(
        db,
        hospital_id=hospital['id'],
        event_type='HOSPITAL_REQUEST_UPDATED',
        category='REQUESTS',
        title=f'Hospital Request {req["request_code"]} Updated',
        message=f'Request {req["request_code"]} ({req["blood_group"]}) transitioned to {new_status}.',
        priority='NORMAL',
        related_entity_type='blood_request',
        related_entity_id=req_id,
        navigation_target='/medical-staff-dashboard.html#medical-confirmation',
        deduplication_key=f'med_req_{req_id}_status_{new_status}',
        actor_user_id=session.get('user_id'),
    )
    db.commit()

    return jsonify({
        "success": True,
        "message": f"Request status updated to {new_status}",
        "request_id": req_id,
        "old_status": old_status,
        "new_status": new_status
    }), 200


@requests_bp.route('/hospital/requests/<int:req_id>/escalate', methods=['POST'])
@hospital_required
def manual_escalate_request(req_id):
    """
    Objective 2: Hospital coordinator manually triggers escalation step.
    Strict tenant isolation enforced: Rejects access if request belongs to another hospital.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    hospital = db.execute(
        "SELECT id, hospital_name, latitude, longitude FROM hospitals WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not hospital:
        return jsonify({"error": "Hospital profile not found", "status": 404}), 404

    req = db.execute("SELECT * FROM blood_requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        return jsonify({"error": "Blood request not found", "status": 404}), 404

    # Tenant isolation check
    if req['hospital_id'] != hospital['id']:
        return jsonify({
            "error": "Forbidden: You cannot escalate requests belonging to another hospital",
            "status": 403
        }), 403

    # Check terminal status
    if req['status'] in ('FULFILLED', 'CANCELLED', 'CLOSED', 'EXPIRED'):
        return jsonify({
            "error": f"Cannot escalate request in '{req['status']}' status",
            "status": 400
        }), 400

    result = escalate_request(
        db, req_id, force=True, notes="Manual escalation triggered from hospital portal."
    )
    return jsonify(result), 200 if result.get('success') else 400


@requests_bp.route('/escalation/check', methods=['POST'])
@login_required
def trigger_escalation_check():
    """
    Objective 2: Trigger periodic automatic escalation check across all pending requests.
    Enforces concurrency lock and returns summary.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    waiting_seconds = request.args.get('waiting_seconds', type=int)
    result = process_all_pending_escalations(current_app, waiting_seconds=waiting_seconds)
    return jsonify(result), 200


# -------------------------------------------------------------------------
# OBJECTIVE 7: BACKUP DONOR MECHANISM & BLOOD BANK ENDPOINTS
# -------------------------------------------------------------------------

@requests_bp.route('/hospital/requests/<int:req_id>/donor/<int:donor_id>/ineligible', methods=['POST'])
@login_required
def report_donor_ineligibility_endpoint(req_id, donor_id):
    """
    Objective 7: Hospital or authorized medical staff reports a donor ineligible on arrival:
    - Strictly blocks ordinary administrators (403) and donors (403).
    - Validates request ownership when invoked by hospital coordinators.
    - Captures reason category & clinical explanation.
    - Updates donor response to INELIGIBLE_ON_ARRIVAL.
    - Activates backup donor mechanism and dispatches notifications to verified standby donors.
    - Appends events to request timeline.
    - Returns suggested nearby blood banks.
    """
    role = session.get('role')
    if role not in ('hospital', 'medical_staff'):
        return jsonify({
            "error": "Forbidden: Clinical ineligibility determination and backup coordination requires hospital coordinator or authorized medical staff credentials. Administrators and donors are not permitted.",
            "status": 403
        }), 403

    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err

    db = get_db()
    req = db.execute("SELECT * FROM blood_requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        return jsonify({"error": "Blood request not found", "status": 404}), 404

    # Enforce strict hospital tenant isolation for hospital coordinators and medical staff
    if role == 'hospital':
        hospital = db.execute("SELECT id, hospital_name FROM hospitals WHERE user_id = ?", (session['user_id'],)).fetchone()
        if not hospital:
            return jsonify({"error": "Hospital profile not found", "status": 404}), 404
        if req['hospital_id'] != hospital['id']:
            return jsonify({
                "error": "Forbidden: You do not have permission to report ineligibility for requests belonging to another hospital",
                "status": 403
            }), 403
    elif role == 'medical_staff':
        staff_user = db.execute("SELECT hospital_id FROM users WHERE id = ?", (session['user_id'],)).fetchone()
        if not staff_user or not staff_user['hospital_id'] or req['hospital_id'] != staff_user['hospital_id']:
            return jsonify({
                "error": "Forbidden: You do not have permission to record clinical ineligibility for another hospital's request",
                "status": 403
            }), 403

    data = request.get_json(silent=True) or request.form.to_dict()
    reason_category = (data.get('reason_category') or data.get('reason') or '').strip().upper()
    notes = (data.get('notes') or data.get('explanation') or '').strip()

    if not reason_category:
        return jsonify({
            "error": f"Reason category is required. Valid categories: {', '.join(sorted(VALID_REASON_CATEGORIES.keys()))}",
            "status": 400
        }), 400

    res = report_donor_ineligibility(
        db, req_id, donor_id, reason_category, notes=notes,
        reporter_user_id=session['user_id'], reporter_role=role
    )
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code


@requests_bp.route('/medical/requests/<int:req_id>/donor/<int:donor_id>/clinical-ineligibility', methods=['POST'])
@medical_staff_required
def medical_staff_ineligibility_endpoint(req_id, donor_id):
    """
    Objective 7: Dedicated authorized medical staff clinical ineligibility determination:
    - Strictly requires role == 'medical_staff' (403 for hospital coordinators, admins, donors).
    - Records medical assessment, triggers backup mobilisation, and logs clinical audit trail.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    req = db.execute("SELECT * FROM blood_requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        return jsonify({"error": "Blood request not found", "status": 404}), 404

    staff_user = db.execute("SELECT hospital_id FROM users WHERE id = ?", (session['user_id'],)).fetchone()
    if not staff_user or not staff_user['hospital_id'] or req['hospital_id'] != staff_user['hospital_id']:
        return jsonify({
            "error": "Forbidden: You do not have permission to record clinical ineligibility for another hospital's request",
            "status": 403
        }), 403

    data = request.get_json(silent=True) or request.form.to_dict()
    reason_category = (data.get('reason_category') or data.get('reason') or '').strip().upper()
    notes = (data.get('notes') or data.get('explanation') or '').strip()

    if not reason_category:
        return jsonify({
            "error": f"Reason category is required. Valid categories: {', '.join(sorted(VALID_REASON_CATEGORIES.keys()))}",
            "status": 400
        }), 400

    res = report_donor_ineligibility(
        db, req_id, donor_id, reason_category, notes=notes,
        reporter_user_id=session['user_id'], reporter_role='medical_staff'
    )
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code


@requests_bp.route('/hospital/requests/<int:req_id>/backup-status', methods=['GET'])
@hospital_required
def get_backup_status_endpoint(req_id):
    """
    Objective 7: Retrieve backup donor status, activation history, and nearby blood banks for a request.
    Strict tenant isolation enforced.
    """
    db = get_db()
    hospital = db.execute("SELECT * FROM hospitals WHERE user_id = ?", (session['user_id'],)).fetchone()
    if not hospital:
        return jsonify({"error": "Hospital profile not found", "status": 404}), 404

    req = db.execute("SELECT * FROM blood_requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        return jsonify({"error": "Blood request not found", "status": 404}), 404

    if req['hospital_id'] != hospital['id']:
        return jsonify({"error": "Forbidden: Access denied to another hospital's request", "status": 403}), 403

    history = get_backup_activation_history(db, req_id)
    suggestions = get_nearby_blood_bank_suggestions(
        db, req['blood_group'],
        hospital_lat=hospital['latitude'] if 'latitude' in hospital.keys() else 12.9667,
        hospital_lon=hospital['longitude'] if 'longitude' in hospital.keys() else 77.6000
    )

    return jsonify({
        "success": True,
        "request_id": req_id,
        "request_code": req['request_code'],
        "blood_group": req['blood_group'],
        "backup_active": len(history) > 0,
        "activations": history,
        "suggested_blood_banks": suggestions
    }), 200


@requests_bp.route('/blood-banks/suggestions', methods=['GET'])
@login_required
def query_blood_banks_endpoint():
    """
    Objective 7: Query demonstration blood bank stock suggestions by blood group and coordinates.
    """
    blood_group = (request.args.get('blood_group') or '').strip().upper()
    if not blood_group or blood_group not in VALID_BLOOD_GROUPS:
        return jsonify({
            "error": f"Valid blood group required. Allowed: {sorted(list(VALID_BLOOD_GROUPS))}",
            "status": 400
        }), 400

    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)

    db = get_db()
    suggestions = get_nearby_blood_bank_suggestions(db, blood_group, hospital_lat=lat, hospital_lon=lon)

    return jsonify({
        "success": True,
        "blood_group": blood_group,
        "count": len(suggestions),
        "suggestions": suggestions,
        "is_simulated": True,
        "disclaimer": "Simulated demonstration records — for academic testing purposes only."
    }), 200


# -------------------------------------------------------------------------
# DONOR ENDPOINTS
# -------------------------------------------------------------------------

@requests_bp.route('/donor/notifications', methods=['GET'])
@donor_required
def get_notifications():
    """
    Objective 2: Donor retrieves in-app notifications.
    Strict tenant isolation enforced: Only returns notifications for logged-in donor.
    """
    db = get_db()
    donor = db.execute(
        "SELECT id FROM donors WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not donor:
        return jsonify({"error": "Donor profile not found", "status": 404}), 404

    unread_only = request.args.get('unread') in ('1', 'true', 'True')
    raw_notifs = get_donor_notifications(db, donor['id'], unread_only=unread_only)

    notifs_list = []
    unread_count = 0
    for n in raw_notifs:
        if not n['is_read']:
            unread_count += 1
        notifs_list.append({
            "id": n['id'],
            "request_id": n['request_id'],
            "request_code": n['request_code'],
            "blood_group": n['blood_group'],
            "units_needed": n['units_needed'],
            "urgency_level": n['urgency_level'],
            "request_status": n['request_status'],
            "hospital_name": n['hospital_name'],
            "hospital_address": n['hospital_address'],
            "hospital_phone": n['hospital_phone'],
            "escalation_level": n['escalation_level'],
            "delivery_status": n['delivery_status'],
            "is_read": bool(n['is_read']),
            "title": n['title'],
            "message": n['message'],
            "created_at": n['created_at'],
            "read_at": n['read_at']
        })

    return jsonify({
        "success": True,
        "unread_count": unread_count,
        "notifications": notifs_list
    }), 200


@requests_bp.route('/donor/notifications/<int:notif_id>/read', methods=['POST'])
@donor_required
def mark_notification_read(notif_id):
    """
    Objective 2: Donor marks a specific in-app notification as read.
    Enforces donor ownership: 404/403 if notification does not belong to caller.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    donor = db.execute(
        "SELECT id FROM donors WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not donor:
        return jsonify({"error": "Donor profile not found", "status": 404}), 404

    success, message = mark_notification_as_read(db, notif_id, donor['id'])
    if not success:
        return jsonify({"error": message, "status": 404}), 404

    return jsonify({
        "success": True,
        "message": message,
        "notification_id": notif_id
    }), 200


@requests_bp.route('/donor/notifications/read-all', methods=['POST'])
@donor_required
def mark_all_notifications_read():
    """
    Objective 2: Donor marks all their unread notifications as read.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    donor = db.execute(
        "SELECT id FROM donors WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not donor:
        return jsonify({"error": "Donor profile not found", "status": 404}), 404

    mark_all_notifications_as_read(db, donor['id'])
    return jsonify({
        "success": True,
        "message": "All notifications marked as read"
    }), 200


@requests_bp.route('/donor/requests', methods=['GET'])
@donor_required
def get_donor_matching_requests():
    """
    Objective 1 & 2: Donor retrieves active blood requests matching their blood group
    or compatible requests they have received an escalation notification for.
    Returns request details and the donor's existing response if any.
    """
    db = get_db()
    donor = db.execute(
        "SELECT id, full_name, blood_group, city FROM donors WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not donor:
        return jsonify({"error": "Donor profile not found", "status": 404}), 404

    # Matching open/active/escalated blood requests (compatible blood groups or notified via escalation)
    from escalation import get_compatible_recipient_groups
    compatible_groups = get_compatible_recipient_groups(donor['blood_group'])
    placeholders = ','.join(['?'] * len(compatible_groups))

    query = f"""SELECT br.*, h.hospital_name, h.address AS hospital_address, h.phone AS hospital_phone, h.city AS hospital_city,
                       dr.response AS user_response, dr.responded_at AS user_responded_at
                FROM blood_requests br
                JOIN hospitals h ON br.hospital_id = h.id
                LEFT JOIN donor_responses dr ON dr.request_id = br.id AND dr.donor_id = ?
                WHERE (br.blood_group IN ({placeholders}) OR br.id IN (SELECT request_id FROM request_notifications WHERE donor_id = ?))
                  AND br.status IN ('OPEN', 'ACTIVE', 'ESCALATED')
                ORDER BY br.created_at DESC, br.id DESC"""
    params = [donor['id']] + list(compatible_groups) + [donor['id']]
    requests_cur = db.execute(query, params).fetchall()

    results = []
    for r in requests_cur:
        results.append({
            "id": r['id'],
            "request_code": r['request_code'],
            "hospital_name": r['hospital_name'],
            "hospital_address": r['hospital_address'],
            "hospital_phone": r['hospital_phone'],
            "blood_group": r['blood_group'],
            "units_needed": r['units_needed'],
            "urgency_level": r['urgency_level'],
            "status": r['status'],
            "current_escalation_stage": r['current_escalation_stage'],
            "notes": r['notes'],
            "location_details": r['location_details'],
            "created_at": r['created_at'],
            "user_response": r['user_response'],
            "user_responded_at": r['user_responded_at']
        })

    return jsonify({
        "success": True,
        "donor": {
            "id": donor['id'],
            "full_name": donor['full_name'],
            "blood_group": donor['blood_group'],
            "city": donor['city']
        },
        "requests": results
    }), 200


@requests_bp.route('/donor/requests/<int:req_id>/respond', methods=['POST'])
@donor_required
def submit_donor_response(req_id):
    """
    Objective 1 & 2: Donor responds to a blood request (ACCEPT, DECLINE, UNAVAILABLE).
    Enforces donor identity, verifies request state, prevents duplicate responses,
    appends event to the chronological timeline, and halts escalation if requirement fulfilled.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err
    db = get_db()
    donor = db.execute(
        "SELECT id, full_name, blood_group FROM donors WHERE user_id = ?",
        (session['user_id'],)
    ).fetchone()
    if not donor:
        return jsonify({"error": "Donor profile not found", "status": 404}), 404

    data = request.get_json(silent=True) or request.form.to_dict()
    response_type = (data.get('response') or '').strip().upper()
    response_notes = (data.get('notes') or data.get('response_notes') or '').strip()

    if response_type not in VALID_RESPONSES:
        return jsonify({
            "error": f"Invalid response. Must be one of {sorted(list(VALID_RESPONSES))}",
            "status": 400
        }), 400

    # Verify request exists
    req = db.execute("SELECT * FROM blood_requests WHERE id = ?", (req_id,)).fetchone()
    if not req:
        return jsonify({"error": "Blood request not found", "status": 404}), 404

    # Prevent responding to closed/fulfilled/cancelled requests
    if req['status'] not in ('OPEN', 'ACTIVE', 'ESCALATED'):
        return jsonify({
            "error": f"Request is not active (current status: {req['status']})",
            "status": 400
        }), 400

    # Duplicate Response Prevention
    existing = db.execute(
        "SELECT id, response, responded_at FROM donor_responses WHERE request_id = ? AND donor_id = ?",
        (req_id, donor['id'])
    ).fetchone()
    if existing:
        return jsonify({
            "error": "You have already responded to this request",
            "existing_response": existing['response'],
            "responded_at": existing['responded_at'],
            "status": 409
        }), 409

    # Record Donor Response
    db.execute(
        """INSERT INTO donor_responses (request_id, donor_id, response, response_notes)
           VALUES (?, ?, ?, ?)""",
        (req_id, donor['id'], response_type, response_notes)
    )

    # Append to Chronological Timeline
    details = f"Donor {donor['full_name']} ({donor['blood_group']}) responded: {response_type}."
    if response_notes:
        details += f" Note: {response_notes}"

    log_request_event(db, req_id, 'DONOR_RESPONDED', details, session['user_id'], 'donor')

    # Objective 2: If ACCEPT fulfills or exceeds units needed, transition request to FULFILLED and halt escalation
    request_fulfilled_now = False
    if response_type == 'ACCEPT':
        cur_accepted = db.execute(
            "SELECT COUNT(*) AS c FROM donor_responses WHERE request_id = ? AND response = 'ACCEPT'",
            (req_id,)
        ).fetchone()['c']

        if cur_accepted >= req['units_needed']:
            request_fulfilled_now = True
            db.execute(
                "UPDATE blood_requests SET status = 'FULFILLED' WHERE id = ?",
                (req_id,)
            )
            # Log fulfillment
            fulfill_msg = f"Request requirement satisfied ({cur_accepted}/{req['units_needed']} units confirmed). Status marked as FULFILLED."
            log_request_event(db, req_id, 'REQUEST_FULFILLED', fulfill_msg, session['user_id'], 'donor')

            # Halt escalation record
            db.execute(
                """INSERT INTO request_escalations (request_id, escalation_level, donors_targeted, escalation_status, notes)
                   VALUES (?, ?, 0, 'HALTED', 'Escalation halted: unit requirement fulfilled by donor acceptances.')""",
                (req_id, req['current_escalation_stage'])
            )

    # H01 / H02: Notify hospital coordinators of donor response
    notify_hospital_coordinators(
        db,
        hospital_id=req['hospital_id'],
        event_type='DONOR_ACCEPTED_REQUEST' if response_type == 'ACCEPT' else 'DONOR_RESPONDED',
        category='REQUESTS',
        title=f'Donor {"Accepted" if response_type == "ACCEPT" else "Responded to"} {req["request_code"]}',
        message=f'A verified donor ({donor["blood_group"]}) responded {response_type} for request {req["request_code"]}.',
        priority='IMPORTANT' if response_type == 'ACCEPT' else 'NORMAL',
        related_entity_type='blood_request',
        related_entity_id=req_id,
        navigation_target='/hospital/requests',
        deduplication_key=f'hosp_req_{req_id}_donor_{donor["id"]}_resp_{response_type}',
        actor_user_id=session.get('user_id'),
    )
    if request_fulfilled_now:
        notify_hospital_coordinators(
            db,
            hospital_id=req['hospital_id'],
            event_type='REQUEST_FULFILLED',
            category='REQUESTS',
            title=f'Request {req["request_code"]} Fulfilled',
            message=f'Donor acceptances met the required units for {req["request_code"]}.',
            priority='IMPORTANT',
            related_entity_type='blood_request',
            related_entity_id=req_id,
            navigation_target='/hospital/requests',
            deduplication_key=f'hosp_req_{req_id}_fulfilled',
            actor_user_id=session.get('user_id'),
        )
    if response_type == 'ACCEPT':
        # M05: Notify medical staff that donor accepted and donation confirmation is required after arrival
        notify_hospital_medical_staff(
            db,
            hospital_id=req['hospital_id'],
            event_type='DONATION_CONFIRMATION_PENDING',
            category='DONATIONS',
            title=f'Donation Confirmation Pending ({req["request_code"]})',
            message=f'A donor accepted {req["request_code"]} ({req["blood_group"]}). Confirm completed donation only after collection.',
            priority='NORMAL',
            related_entity_type='blood_request',
            related_entity_id=req_id,
            navigation_target='/medical-staff-dashboard.html#medical-confirmation',
            deduplication_key=f'med_req_{req_id}_donor_{donor["id"]}_accept',
            actor_user_id=session.get('user_id'),
        )

    db.commit()

    return jsonify({
        "success": True,
        "message": f"Response '{response_type}' recorded successfully",
        "request_id": req_id,
        "response": response_type,
        "donor_id": donor['id'],
        "donor_name": donor['full_name']
    }), 200
