"""
BLOODCY - Objective 2: Automated Blood Request Escalation Engine
Handles detection of pending blood requests, eligibility calculation,
donor selection, notification generation, and audit logging.
"""
import threading
import time
from datetime import datetime, timezone
from flask import current_app
from db import get_db
from notifications import notify_donor, notify_hospital_coordinators

# Thread-safe lock to prevent concurrent duplicate escalation runs
_escalation_lock = threading.Lock()

# Standard Red Blood Cell compatibility dictionary (Recipient -> Compatible Donors)
COMPATIBLE_DONOR_GROUPS = {
    'O-': ['O-'],
    'O+': ['O+', 'O-'],
    'A-': ['A-', 'O-'],
    'A+': ['A+', 'A-', 'O+', 'O-'],
    'B-': ['B-', 'O-'],
    'B+': ['B+', 'B-', 'O+', 'O-'],
    'AB-': ['AB-', 'A-', 'B-', 'O-'],
    'AB+': ['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-']
}

# Inverse Red Blood Cell compatibility dictionary (Donor -> Compatible Recipients)
RECIPIENT_GROUPS_FOR_DONOR = {
    'O-': ['O-', 'O+', 'A-', 'A+', 'B-', 'B+', 'AB-', 'AB+'],
    'O+': ['O+', 'A+', 'B+', 'AB+'],
    'A-': ['A-', 'A+', 'AB-', 'AB+'],
    'A+': ['A+', 'AB+'],
    'B-': ['B-', 'B+', 'AB-', 'AB+'],
    'B+': ['B+', 'AB+'],
    'AB-': ['AB-', 'AB+'],
    'AB+': ['AB+']
}


def get_compatible_blood_groups(recipient_group):
    """Return list of compatible donor blood groups for a given recipient group."""
    return COMPATIBLE_DONOR_GROUPS.get(recipient_group, [recipient_group])


def get_compatible_recipient_groups(donor_group):
    """Return list of recipient blood groups that a given donor can donate red blood cells to."""
    return RECIPIENT_GROUPS_FOR_DONOR.get(donor_group, [donor_group])


def parse_db_timestamp(ts):
    """Safely parse SQLite ISO/UTC timestamp strings or datetime objects."""
    if ts is None:
        return None
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            return ts.replace(tzinfo=timezone.utc)
        return ts
    try:
        # Format: 'YYYY-MM-DD HH:MM:SS' or 'YYYY-MM-DDTHH:MM:SS'
        clean_str = str(ts).replace('T', ' ').split('.')[0]
        dt = datetime.strptime(clean_str, '%Y-%m-%d %H:%M:%S')
        return dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def get_eligible_donors_for_request(db, req_id, blood_group, limit=5, stage=1, min_verification_level=None):
    """
    Select eligible donors for escalation:
    1. Matching or compatible blood group.
    2. Available for donation (is_available = 1).
    3. Active registration status.
    4. Exclude donors who do not meet the configured verification requirement.
    5. Exclude donors who have already been notified for this request.
    6. Exclude donors who have already responded to this request.
    7. Ranked by exact blood group match first, then verification level descending.
    Note: Clinical medical eligibility decisions are strictly kept outside automated software.
    """
    if min_verification_level is None:
        min_verification_level = current_app.config.get('MINIMUM_DONOR_VERIFICATION_LEVEL', 2) if current_app else 2

    compatible_groups = get_compatible_blood_groups(blood_group)
    placeholders = ','.join(['?'] * len(compatible_groups))

    query = f"""
        SELECT d.id, d.user_id, d.full_name, d.blood_group, d.phone, d.city, d.verification_level,
               COALESCE(dv.verification_badge, 'UNVERIFIED') AS verification_badge
        FROM donors d
        LEFT JOIN donor_verifications dv ON d.id = dv.donor_id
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
          d.verification_level DESC,
          CASE WHEN d.blood_group = ? THEN 0 ELSE 1 END ASC,
          d.id ASC
        LIMIT ?
    """
    params = list(compatible_groups) + [min_verification_level, req_id, req_id, blood_group, limit]
    return db.execute(query, params).fetchall()


def is_request_eligible_for_escalation(db, req, current_time=None, waiting_seconds=None, max_stage=None):
    """
    Verify if a blood request is eligible for escalation:
    1. Status must be OPEN, ACTIVE, or ESCALATED.
    2. Not fulfilled, cancelled, closed, or expired.
    3. Has not received sufficient accepted donor responses.
    4. Current escalation stage is below max_stage.
    5. Waiting period has elapsed since created_at or last_escalated_at.
    """
    if current_time is None:
        current_time = datetime.now(timezone.utc)

    status = (req['status'] or '').upper()
    if status in ('FULFILLED', 'CANCELLED', 'CLOSED', 'EXPIRED'):
        return False, f"Request is in terminal status: {status}"

    if status not in ('OPEN', 'ACTIVE', 'ESCALATED'):
        return False, f"Request status '{status}' is not eligible for escalation"

    # Check accepted donor units
    accepted_cur = db.execute(
        "SELECT COUNT(*) AS accepted_count FROM donor_responses WHERE request_id = ? AND response = 'ACCEPT'",
        (req['id'],)
    ).fetchone()
    accepted_count = accepted_cur['accepted_count'] if accepted_cur else 0

    if accepted_count >= req['units_needed']:
        return False, f"Request requirement already satisfied ({accepted_count}/{req['units_needed']} units accepted)"

    # Check maximum escalation stage
    if max_stage is None:
        max_stage = current_app.config.get('MAX_ESCALATION_STAGE', 3) if current_app else 3

    if req['current_escalation_stage'] >= max_stage:
        return False, f"Request reached maximum escalation stage ({req['current_escalation_stage']}/{max_stage})"

    # Check waiting duration
    if waiting_seconds is None:
        waiting_seconds = current_app.config.get('ESCALATION_WAITING_SECONDS', 300) if current_app else 300

    last_time_raw = req['last_escalated_at'] if req['last_escalated_at'] else req['created_at']
    last_time = parse_db_timestamp(last_time_raw)

    if last_time:
        elapsed = (current_time - last_time).total_seconds()
        if elapsed < waiting_seconds:
            remaining = int(waiting_seconds - elapsed)
            return False, f"Waiting window still active ({remaining}s remaining before next stage)"

    return True, "Eligible for escalation"


def escalate_request(db, req_id, waiting_seconds=None, max_stage=None, batch_size=None, force=False, notes=None):
    """
    Escalate a single blood request to the next stage:
    - Finds eligible compatible donors not yet notified.
    - Increments current_escalation_stage.
    - Sets status to ESCALATED and updates last_escalated_at.
    - Records entry in request_escalations.
    - Creates in-app notifications in request_notifications.
    - Appends chronological event to request_logs.
    """
    req = db.execute(
        """SELECT br.*, h.hospital_name, h.address AS hospital_address, h.phone AS hospital_phone 
           FROM blood_requests br
           JOIN hospitals h ON br.hospital_id = h.id
           WHERE br.id = ?""",
        (req_id,)
    ).fetchone()

    if not req:
        return {"success": False, "error": "Request not found", "status": 404}

    if not force:
        eligible, reason = is_request_eligible_for_escalation(
            db, req, waiting_seconds=waiting_seconds, max_stage=max_stage
        )
        if not eligible:
            return {"success": False, "escalated": False, "reason": reason, "request_id": req_id}

    if batch_size is None:
        batch_size = current_app.config.get('ESCALATION_BATCH_SIZE', 5) if current_app else 5

    next_stage = req['current_escalation_stage'] + 1
    eligible_donors = get_eligible_donors_for_request(
        db, req['id'], req['blood_group'], limit=batch_size, stage=next_stage
    )

    donors_count = len(eligible_donors)

    if donors_count > 0:
        # Advance escalation stage and mark as ESCALATED
        db.execute(
            """UPDATE blood_requests 
               SET current_escalation_stage = ?, status = 'ESCALATED', last_escalated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (next_stage, req['id'])
        )

        escalation_note = notes or f"Stage {next_stage} escalation: Forwarded to {donors_count} additional compatible donors."
        db.execute(
            """INSERT INTO request_escalations (request_id, escalation_level, donors_targeted, escalation_status, notes)
               VALUES (?, ?, ?, 'TRIGGERED', ?)""",
            (req['id'], next_stage, donors_count, escalation_note)
        )

        # Dispatch in-app notifications to each selected donor
        for d in eligible_donors:
            title = f"Emergency Alert (Stage {next_stage}): {req['blood_group']} Blood Needed"
            msg = (
                f"{req['hospital_name']} requires {req['units_needed']} units of {req['blood_group']} blood "
                f"({req['urgency_level']} urgency). Escalated to Stage {next_stage} pool."
            )
            db.execute(
                """INSERT OR IGNORE INTO request_notifications 
                   (request_id, donor_id, escalation_level, notification_type, delivery_status, is_read, title, message)
                   VALUES (?, ?, ?, 'IN_APP', 'DELIVERED', 0, ?, ?)""",
                (req['id'], d['id'], next_stage, title, msg)
            )
            notify_donor(
                db,
                donor_id=d['id'],
                event_type='REQUEST_ESCALATION_ALERT',
                category='REQUESTS',
                title=title,
                message=msg,
                priority='URGENT' if req['urgency_level'] == 'CRITICAL' else 'IMPORTANT',
                related_entity_type='blood_request',
                related_entity_id=req['id'],
                navigation_target='/donor-dashboard.html#emergency-requests',
                deduplication_key=f'req_{req["id"]}_stage{next_stage}_donor_{d["id"]}',
            )

        # H03 / H04: Notify hospital coordinators of escalation stage update
        notify_hospital_coordinators(
            db,
            hospital_id=req['hospital_id'],
            event_type='ESCALATION_STAGE_UPDATED',
            category='REQUESTS',
            title=f'Request {req["request_code"]} Escalated (Stage {next_stage})',
            message=f'Request {req["request_code"]} ({req["blood_group"]}) had insufficient responses and escalated to Stage {next_stage} ({donors_count} donors alerted).',
            priority='URGENT' if next_stage >= 3 else 'IMPORTANT',
            related_entity_type='blood_request',
            related_entity_id=req['id'],
            navigation_target='/hospital/requests',
            deduplication_key=f'hosp_req_{req["id"]}_esc_stage_{next_stage}',
        )

        # Append to chronological timeline (Objective 1 & 2 integration)
        log_details = f"Automated escalation to Stage {next_stage}: {donors_count} additional compatible donors notified."
        db.execute(
            """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
               VALUES (?, 'ESCALATION_TRIGGERED', ?, NULL, 'system')""",
            (req['id'], log_details)
        )

        db.commit()

        return {
            "success": True,
            "escalated": True,
            "request_id": req['id'],
            "request_code": req['request_code'],
            "new_stage": next_stage,
            "donors_notified_count": donors_count,
            "notified_donor_ids": [d['id'] for d in eligible_donors]
        }
    else:
        # No additional donors found: update last_escalated_at so the waiting window is respected,
        # and avoid flooding request_escalations / request_logs with identical SKIPPED rows for the same stage.
        db.execute(
            "UPDATE blood_requests SET last_escalated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (req['id'],)
        )
        last_esc = db.execute(
            """SELECT escalation_level, escalation_status FROM request_escalations
               WHERE request_id = ? ORDER BY id DESC LIMIT 1""",
            (req['id'],)
        ).fetchone()
        skip_note = f"Stage {next_stage} escalation attempted, but no additional compatible active donors are available."
        if not (last_esc and last_esc['escalation_level'] == next_stage and last_esc['escalation_status'] == 'SKIPPED'):
            db.execute(
                """INSERT INTO request_escalations (request_id, escalation_level, donors_targeted, escalation_status, notes)
                   VALUES (?, ?, 0, 'SKIPPED', ?)""",
                (req['id'], next_stage, skip_note)
            )
            db.execute(
                """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
                   VALUES (?, 'ESCALATION_SKIPPED', ?, NULL, 'system')""",
                (req['id'], skip_note)
            )
        db.commit()

        return {
            "success": True,
            "escalated": False,
            "reason": "No additional compatible donors found",
            "request_id": req['id']
        }


def process_all_pending_escalations(app=None, waiting_seconds=None):
    """
    Scan all active blood requests and escalate those whose waiting period has expired.
    Uses a thread lock to prevent simultaneous duplicate runs.
    """
    acquired = _escalation_lock.acquire(blocking=False)
    if not acquired:
        return {"success": False, "skipped": True, "reason": "Escalation check already running"}

    try:
        from flask import current_app
        target_app = app or (current_app._get_current_object() if current_app else None)
        if not target_app:
            return {"success": False, "error": "No Flask application context"}

        with target_app.app_context():
            db = get_db()
            active_requests = db.execute(
                """SELECT br.*, h.hospital_name 
                   FROM blood_requests br
                   JOIN hospitals h ON br.hospital_id = h.id
                   WHERE br.status IN ('OPEN', 'ACTIVE', 'ESCALATED')
                   ORDER BY br.created_at ASC"""
            ).fetchall()

            checked = 0
            escalated_count = 0
            results = []

            for req in active_requests:
                checked += 1
                res = escalate_request(db, req['id'], waiting_seconds=waiting_seconds)
                results.append(res)
                if res.get('escalated'):
                    escalated_count += 1

            return {
                "success": True,
                "requests_checked": checked,
                "requests_escalated": escalated_count,
                "details": results
            }
    finally:
        _escalation_lock.release()


# -------------------------------------------------------------------------
# IN-APP NOTIFICATIONS HELPERS
# -------------------------------------------------------------------------

def get_donor_notifications(db, donor_id, unread_only=False):
    """Retrieve in-app notifications for a specific donor with request metadata."""
    unread_filter = "AND rn.is_read = 0" if unread_only else ""
    query = f"""
        SELECT rn.*, 
               br.request_code, br.blood_group, br.units_needed, br.urgency_level, br.status AS request_status,
               h.hospital_name, h.address AS hospital_address, h.phone AS hospital_phone
        FROM request_notifications rn
        JOIN blood_requests br ON rn.request_id = br.id
        JOIN hospitals h ON br.hospital_id = h.id
        WHERE rn.donor_id = ? {unread_filter}
        ORDER BY rn.created_at DESC, rn.id DESC
    """
    return db.execute(query, (donor_id,)).fetchall()


def mark_notification_as_read(db, notification_id, donor_id):
    """Mark a notification as read, strictly enforcing donor ownership."""
    notif = db.execute(
        "SELECT * FROM request_notifications WHERE id = ? AND donor_id = ?",
        (notification_id, donor_id)
    ).fetchone()

    if not notif:
        return False, "Notification not found or access denied"

    db.execute(
        """UPDATE request_notifications 
           SET is_read = 1, read_at = CURRENT_TIMESTAMP, delivery_status = 'READ' 
           WHERE id = ?""",
        (notification_id,)
    )
    db.commit()
    return True, "Notification marked as read"


def mark_all_notifications_as_read(db, donor_id):
    """Mark all unread notifications for a donor as read."""
    db.execute(
        """UPDATE request_notifications 
           SET is_read = 1, read_at = CURRENT_TIMESTAMP, delivery_status = 'READ' 
           WHERE donor_id = ? AND is_read = 0""",
        (donor_id,)
    )
    db.commit()
    return True, "All notifications marked as read"


# -------------------------------------------------------------------------
# BACKGROUND SCHEDULER
# -------------------------------------------------------------------------

class EscalationBackgroundScheduler:
    """
    Simple, safe background worker thread for periodic escalation checks.
    Runs only when app.config['AUTO_ESCALATION_ENABLED'] is True.
    """
    def __init__(self, app=None):
        self.app = app
        self._thread = None
        self._stop_event = threading.Event()

    def start(self, app=None):
        if app:
            self.app = app
        if not self.app or not self.app.config.get('AUTO_ESCALATION_ENABLED', False):
            return

        if self._thread and self._thread.is_alive():
            return

        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="BloodcyEscalationWorker")
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _run_loop(self):
        interval = self.app.config.get('ESCALATION_CHECK_INTERVAL_SECONDS', 60)
        while not self._stop_event.is_set():
            try:
                process_all_pending_escalations(self.app)
            except Exception as e:
                # Log without crashing the background worker
                print(f"[EscalationWorker] Error during check: {e}")
            self._stop_event.wait(interval)


# Global scheduler instance
scheduler = EscalationBackgroundScheduler()
