"""
BLOODCY - Objective 7: Backup Donor Mechanism & Nearby Blood Bank Engine
Handles donor ineligibility on arrival, automatic standby donor activation,
notification dispatch, request timeline logging, and simulated blood bank suggestions.
"""
import math
from datetime import datetime, timezone
from flask import current_app
from db import get_db
from notifications import notify_donor, notify_hospital_coordinators
from escalation import (
    get_compatible_blood_groups,
    get_compatible_recipient_groups
)

VALID_REASON_CATEGORIES = {
    'LOW_HEMOGLOBIN': 'Hemoglobin below pre-donation minimum threshold',
    'RECENT_MEDICATION': 'Temporary deferral due to recent anticoagulant/antibiotic usage',
    'ELEVATED_BP': 'Blood pressure reading outside safe donation window',
    'VEIN_ACCESS_ISSUE': 'Difficulty establishing peripheral venous access',
    'TEMPORARY_DEFERRAL': 'General temporary medical deferral per clinical assessment',
    'OTHER': 'Other clinical deferral observed by attending medical staff'
}


def calculate_haversine_distance(lat1, lon1, lat2, lon2):
    """
    Calculate the great-circle distance between two geographic coordinates in kilometers.
    Safely returns None if coordinates are missing, non-numeric, or incomplete.
    """
    if lat1 is None or lon1 is None or lat2 is None or lon2 is None:
        return None
    try:
        lat1, lon1, lat2, lon2 = map(float, (lat1, lon1, lat2, lon2))
    except (ValueError, TypeError):
        return None

    # Earth radius in kilometers
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(r * c, 1)


def get_standby_backup_donors_for_request(db, req_id, blood_group, limit=5, min_verification_level=None):
    """
    Select eligible standby backup donors for an emergency request:
    1. Matching or compatible blood group.
    2. Available for donation (is_available = 1).
    3. Active registration status (registration_status != 'SUSPENDED').
    4. Meets minimum verification requirements (verification_level >= min_verification_level, default 2).
    5. Excludes donors who have already responded with DECLINE or INELIGIBLE_ON_ARRIVAL.
    6. Excludes donors who have already been notified for this request.
    7. Prioritizes donors registered in the standby backup pool (backup_donors), then by
       verification level DESC (Medically Confirmed Level 3 before Verified Level 2),
       then exact blood group match ASC.
    """
    if min_verification_level is None:
        min_verification_level = current_app.config.get('MINIMUM_DONOR_VERIFICATION_LEVEL', 2) if current_app else 2

    compatible_groups = get_compatible_blood_groups(blood_group)
    placeholders = ','.join(['?'] * len(compatible_groups))

    query = f"""
        SELECT d.id, d.user_id, d.full_name, d.blood_group, d.phone, d.city, d.verification_level,
               COALESCE(dv.verification_badge, 'UNVERIFIED') AS verification_badge,
               COALESCE(bd.standby_status, 'OFFLINE') AS standby_status
        FROM donors d
        LEFT JOIN donor_verifications dv ON d.id = dv.donor_id
        LEFT JOIN backup_donors bd ON d.id = bd.donor_id
        WHERE d.blood_group IN ({placeholders})
          AND d.is_available = 1
          AND d.registration_status != 'SUSPENDED'
          AND d.verification_level >= ?
          AND d.id NOT IN (
              SELECT donor_id FROM request_notifications WHERE request_id = ?
          )
          AND d.id NOT IN (
              SELECT donor_id FROM donor_responses WHERE request_id = ?
          )
        ORDER BY 
          CASE WHEN bd.standby_status = 'STANDBY' THEN 0 ELSE 1 END ASC,
          d.verification_level DESC,
          CASE WHEN d.blood_group = ? THEN 0 ELSE 1 END ASC,
          d.id ASC
        LIMIT ?
    """
    params = list(compatible_groups) + [min_verification_level, req_id, req_id, blood_group, limit]
    return db.execute(query, params).fetchall()


def report_donor_ineligibility(db, request_id, donor_id, reason_category, notes=None, reporter_user_id=None, reporter_role='hospital'):
    """
    Records that an accepted donor was evaluated as clinically ineligible on arrival:
    - Verifies request and donor relationship.
    - Prevents duplicate ineligibility reporting for the same donor and request.
    - Updates donor_responses status to 'INELIGIBLE_ON_ARRIVAL' with clinical audit details.
    - Re-checks fulfilled status: if previously FULFILLED, reverts request back to ACTIVE or ESCALATED.
    - Creates backup_activations record.
    - Appends event to request_logs with the actor's authorized role ('hospital' or 'medical_staff').
    - Automatically triggers backup donor activation.
    """
    # Validate request
    req = db.execute(
        """SELECT br.*, h.hospital_name, h.id AS hosp_id, h.latitude AS hosp_lat, h.longitude AS hosp_lon
           FROM blood_requests br
           JOIN hospitals h ON br.hospital_id = h.id
           WHERE br.id = ?""",
        (request_id,)
    ).fetchone()
    if not req:
        return {"success": False, "error": "Emergency blood request not found.", "status": 404}

    # Validate reason category
    clean_category = (reason_category or '').strip().upper()
    if clean_category not in VALID_REASON_CATEGORIES:
        return {
            "success": False,
            "error": f"Invalid reason category. Must be one of: {', '.join(sorted(VALID_REASON_CATEGORIES.keys()))}.",
            "status": 400
        }

    clean_notes = (notes or '').strip()
    category_desc = VALID_REASON_CATEGORIES[clean_category]

    # Validate donor
    donor = db.execute("SELECT * FROM donors WHERE id = ?", (donor_id,)).fetchone()
    if not donor:
        return {"success": False, "error": "Donor not found.", "status": 404}

    # Verify donor had responded or was assigned to this request
    existing_resp = db.execute(
        "SELECT * FROM donor_responses WHERE request_id = ? AND donor_id = ?",
        (request_id, donor_id)
    ).fetchone()

    # Check for duplicate backup activation
    dup_activation = db.execute(
        "SELECT * FROM backup_activations WHERE request_id = ? AND ineligible_donor_id = ?",
        (request_id, donor_id)
    ).fetchone()
    if dup_activation:
        return {
            "success": False,
            "error": "Backup donor mechanism has already been activated for this donor on this request.",
            "status": 409
        }

    # Atomic transaction
    try:
        now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')

        if existing_resp:
            db.execute(
                """UPDATE donor_responses 
                   SET response = 'INELIGIBLE_ON_ARRIVAL',
                       ineligible_reason = ?,
                       ineligible_notes = ?,
                       ineligible_reported_at = ?,
                       ineligible_reported_by = ?
                   WHERE id = ?""",
                (clean_category, clean_notes, now_str, reporter_user_id, existing_resp['id'])
            )
        else:
            db.execute(
                """INSERT INTO donor_responses 
                   (request_id, donor_id, response, response_notes, ineligible_reason, ineligible_notes, ineligible_reported_at, ineligible_reported_by)
                   VALUES (?, ?, 'INELIGIBLE_ON_ARRIVAL', 'Found ineligible upon physical hospital arrival', ?, ?, ?, ?)""",
                (request_id, donor_id, clean_category, clean_notes, now_str, reporter_user_id)
            )

        # Record backup activation event
        db.execute(
            """INSERT INTO backup_activations 
               (request_id, ineligible_donor_id, reason_category, notes, reported_by, activated_at, status)
               VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE')""",
            (request_id, donor_id, clean_category, clean_notes or category_desc, reporter_user_id, now_str)
        )
        activation_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

        # Check accepted count vs units needed; if requirement is no longer fulfilled, reopen request
        cur_accepted = db.execute(
            "SELECT COUNT(*) AS cnt FROM donor_responses WHERE request_id = ? AND response = 'ACCEPT'",
            (request_id,)
        ).fetchone()['cnt']

        if req['status'] == 'FULFILLED' and cur_accepted < req['units_needed']:
            new_req_status = 'ESCALATED' if req['current_escalation_stage'] > 1 else 'ACTIVE'
            db.execute(
                "UPDATE blood_requests SET status = ? WHERE id = ?",
                (new_req_status, request_id)
            )
            reopen_log = f"Request status reverted from FULFILLED to {new_req_status} because confirmed donor was deferred on arrival."
            db.execute(
                """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
                   VALUES (?, 'STATUS_UPDATED', ?, ?, ?)""",
                (request_id, reopen_log, reporter_user_id, reporter_role or 'hospital')
            )

        # Log timeline event
        clinician_label = "Attending medical staff" if reporter_role == 'medical_staff' else "Hospital screening desk"
        ineligibility_detail = (
            f"Donor {donor['full_name']} ({donor['blood_group']}) arrived at {req['hospital_name']} "
            f"but was evaluated as ineligible on arrival ({category_desc}) by {clinician_label}. "
            f"Clinical observation: {clean_notes or 'Recorded during screening.'}"
        )
        db.execute(
            """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
               VALUES (?, 'DONOR_INELIGIBLE_ON_ARRIVAL', ?, ?, ?)""",
            (request_id, ineligibility_detail, reporter_user_id, reporter_role or 'hospital')
        )

        # Step 2: Trigger automatic standby backup dispatch
        batch_size = current_app.config.get('ESCALATION_BATCH_SIZE', 5) if current_app else 5
        backup_dispatch_res = dispatch_backup_donor_alerts(
            db, req, ineligible_donor_id=donor_id, activation_id=activation_id, limit=batch_size
        )

        # Step 3: Fetch nearby blood bank suggestions for clinical staff review
        blood_bank_suggestions = get_nearby_blood_bank_suggestions(
            db, req['blood_group'],
            hospital_lat=req['hosp_lat'],
            hospital_lon=req['hosp_lon']
        )

        db.commit()

        return {
            "success": True,
            "message": "Donor ineligibility reported. Backup donor mechanism activated and nearby blood banks retrieved.",
            "request_id": request_id,
            "ineligible_donor_id": donor_id,
            "reason_category": clean_category,
            "backup_dispatch": backup_dispatch_res,
            "suggested_blood_banks": blood_bank_suggestions
        }

    except Exception:
        db.rollback()
        return {
            "success": False,
            "error": "An internal database error occurred during backup activation. Please try again or contact support.",
            "status": 500
        }


def dispatch_backup_donor_alerts(db, req, ineligible_donor_id, activation_id, limit=5):
    """
    Identify and notify verified standby compatible donors:
    - Reuses compatibility and verification filtering.
    - Excludes unverified donors (requires verification_level >= 2).
    - Excludes ineligible, declined, and already notified donors.
    - Dispatches in-app notifications.
    - Logs BACKUP_ACTIVATED event in request timeline.
    """
    standby_donors = get_standby_backup_donors_for_request(
        db, req['id'], req['blood_group'], limit=limit
    )

    count_alerted = 0
    alerted_ids = []

    for d in standby_donors:
        title = f"EMERGENCY BACKUP ALERT: {req['blood_group']} Blood Needed"
        message = (
            f"Standby activation for {req['hospital_name']}: An emergency donor was deferred upon arrival. "
            f"Your standby blood donation ({d['blood_group']} for {req['blood_group']} emergency) is needed immediately."
        )
        db.execute(
            """INSERT OR IGNORE INTO request_notifications 
               (request_id, donor_id, escalation_level, notification_type, delivery_status, is_read, title, message)
               VALUES (?, ?, ?, 'BACKUP_ALERT', 'DELIVERED', 0, ?, ?)""",
            (req['id'], d['id'], req['current_escalation_stage'], title, message)
        )
        notify_donor(
            db,
            donor_id=d['id'],
            event_type='BACKUP_DONOR_ALERT',
            category='REQUESTS',
            title=title,
            message=message,
            priority='URGENT',
            related_entity_type='blood_request',
            related_entity_id=req['id'],
            navigation_target='/donor-dashboard.html#emergency-requests',
            deduplication_key=f'req_{req["id"]}_backup_{ineligible_donor_id}_donor_{d["id"]}',
        )
        # Update standby status in backup_donors if registered
        db.execute(
            """UPDATE backup_donors 
               SET standby_status = 'ACTIVATED', last_notified_at = CURRENT_TIMESTAMP 
               WHERE donor_id = ?""",
            (d['id'],)
        )
        count_alerted += 1
        alerted_ids.append(d['id'])

    # Update activation record
    db.execute(
        "UPDATE backup_activations SET donors_alerted = ? WHERE id = ?",
        (count_alerted, activation_id)
    )

    # H05 & H06: Notify hospital coordinators of backup activation and blood bank suggestions
    notify_hospital_coordinators(
        db,
        hospital_id=req['hospital_id'],
        event_type='BACKUP_ACTIVATED',
        category='REQUESTS',
        title=f'Backup Pool Activated for {req["request_code"]}',
        message=(
            f'Backup donor pool activated for {req["request_code"]} ({req["blood_group"]}): '
            f'{count_alerted} standby donor(s) alerted; nearby blood bank suggestions available.'
        ),
        priority='URGENT',
        related_entity_type='blood_request',
        related_entity_id=req['id'],
        navigation_target='/hospital/backup-donors',
        deduplication_key=f'hosp_req_{req["id"]}_backup_{ineligible_donor_id}',
    )

    # Timeline event
    if count_alerted > 0:
        timeline_msg = (
            f"Backup donor mechanism activated: {count_alerted} verified standby compatible donors "
            f"alerted immediately to replace deferred donor."
        )
        db.execute(
            """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
               VALUES (?, 'BACKUP_ACTIVATED', ?, NULL, 'system')""",
            (req['id'], timeline_msg)
        )
    else:
        timeline_msg = (
            f"Backup donor mechanism activated: No additional verified standby donors currently available in pool. "
            f"Nearby blood bank stock suggestions flagged for hospital coordinator."
        )
        db.execute(
            """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
               VALUES (?, 'BACKUP_ACTIVATED', ?, NULL, 'system')""",
            (req['id'], timeline_msg)
        )

    return {
        "donors_alerted_count": count_alerted,
        "alerted_donor_ids": alerted_ids,
        "stage": req['current_escalation_stage']
    }


def get_nearby_blood_bank_suggestions(db, blood_group, hospital_lat=None, hospital_lon=None, max_distance_km=None):
    """
    Retrieve nearby blood banks with stock for the requested or compatible blood groups:
    - Filters blood banks with units_available > 0 for compatible groups.
    - Calculates distance using calculate_haversine_distance when coordinates are present.
    - Sorts suggestions by distance ascending (when coordinates exist), then units available DESC.
    - Missing coordinates do not cause calculation errors (safely tagged as 'Distance unavailable').
    - Returns clearly labelled demonstration records with simulated indicators.
    """
    compatible_groups = get_compatible_blood_groups(blood_group)
    placeholders = ','.join(['?'] * len(compatible_groups))

    query = f"""
        SELECT bb.id AS blood_bank_id, bb.name, bb.license_number, bb.address, bb.city,
               bb.latitude, bb.longitude, bb.phone, bb.email, bb.operating_hours,
               bbs.blood_group, bbs.units_available, bbs.last_updated,
               bb.is_simulated, bbs.is_simulated AS stock_simulated
        FROM blood_banks bb
        JOIN blood_bank_stock bbs ON bb.id = bbs.blood_bank_id
        WHERE bbs.blood_group IN ({placeholders})
          AND bbs.units_available > 0
          AND bb.is_active = 1
        ORDER BY 
          CASE WHEN bbs.blood_group = ? THEN 0 ELSE 1 END ASC,
          bbs.units_available DESC
    """
    params = list(compatible_groups) + [blood_group]
    rows = db.execute(query, params).fetchall()

    suggestions = []
    for r in rows:
        dist = calculate_haversine_distance(hospital_lat, hospital_lon, r['latitude'], r['longitude'])
        if dist is not None:
            dist_display = f"{dist} km away"
        else:
            dist_display = "Distance unavailable (coordinates not provided)"

        suggestions.append({
            "blood_bank_id": r['blood_bank_id'],
            "name": r['name'],
            "license_number": r['license_number'],
            "address": r['address'],
            "city": r['city'],
            "phone": r['phone'],
            "email": r['email'],
            "operating_hours": r['operating_hours'],
            "blood_group": r['blood_group'],
            "is_exact_match": (r['blood_group'] == blood_group),
            "units_available": r['units_available'],
            "last_updated": str(r['last_updated']),
            "distance_km": dist,
            "distance_display": dist_display,
            "is_simulated": True,
            "simulation_label": "Simulated Demonstration Stock (Academic Demo)"
        })

    # Sort suggestions: items with distance first (sorted by distance ASC), then items without distance
    def sort_key(item):
        d = item['distance_km']
        return (0 if d is not None else 1, d if d is not None else 0, -item['units_available'])

    suggestions.sort(key=sort_key)

    if max_distance_km and hospital_lat and hospital_lon:
        suggestions = [s for s in suggestions if s['distance_km'] is None or s['distance_km'] <= max_distance_km]

    return suggestions


def get_backup_activation_history(db, request_id):
    """Retrieve full backup activation audit history for a blood request."""
    activations = db.execute(
        """SELECT ba.*, d.full_name AS donor_name, d.blood_group AS donor_blood_group,
                  u.email AS reporter_email, h.hospital_name
           FROM backup_activations ba
           JOIN donors d ON ba.ineligible_donor_id = d.id
           JOIN users u ON ba.reported_by = u.id
           JOIN blood_requests br ON ba.request_id = br.id
           JOIN hospitals h ON br.hospital_id = h.id
           WHERE ba.request_id = ?
           ORDER BY ba.activated_at DESC""",
        (request_id,)
    ).fetchall()

    return [dict(a) for a in activations]
