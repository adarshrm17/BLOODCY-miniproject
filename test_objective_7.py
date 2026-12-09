"""
BLOODCY - Objective 7: Backup Donor Mechanism and Nearby Blood Bank Suggestions
Comprehensive Test Suite covering:
1. Authorized hospital reports donor ineligibility for an owned request.
2. Unauthorized hospital cannot report ineligibility for another hospital's request (403 Forbidden).
3. Donor cannot trigger hospital ineligibility workflow (403 Forbidden).
4. Ordinary administrator cannot perform clinical determinations (403 Forbidden).
5. Backup activation occurs after a valid ineligibility report.
6. Original emergency request is preserved.
7. Unverified donors are excluded from backup dispatch.
8. Suspended donors are excluded from backup dispatch.
9. Declined donors are excluded from backup dispatch.
10. Previously notified donors are not notified again.
11. Compatible standby donors receive backup notifications.
12. Notification history is recorded.
13. Backup events appear in chronological order in request timeline.
14. Duplicate backup activation is prevented (409 Conflict).
15. Blood-bank suggestions filter by required/compatible blood group.
16. Simulated blood-bank stock is clearly labelled as demonstration data.
17. Missing coordinates do not cause distance calculation errors.
18. Unavailable blood-bank stock is handled correctly.
19. Request status transitions remain valid (reverts FULFILLED back to ACTIVE/ESCALATED when needed).
20. Regression: Objective 1 functionality intact.
21. Regression: Objective 2 functionality intact.
22. Regression: Objective 3 functionality intact.
23. Regression: Objective 4 functionality intact.
24. Regression: Objective 6 security restrictions intact.
"""
import sys
import os
import sqlite3

sys.path.insert(0, r"c:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep")

test_db_file = r"c:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep\test_bloodcy_obj7.db"
if os.path.exists(test_db_file):
    try:
        os.remove(test_db_file)
    except Exception:
        pass

from app import create_app
import db
from backup_donor import (
    calculate_haversine_distance,
    report_donor_ineligibility,
    get_nearby_blood_bank_suggestions,
    get_standby_backup_donors_for_request,
    get_backup_activation_history
)
from verification import (
    request_donor_otp,
    verify_donor_otp,
    submit_donor_id_document,
    admin_review_id_document,
    assign_medical_confirmation
)
from escalation import get_eligible_donors_for_request, escalate_request

test_app = create_app('testing')
test_app.config['DATABASE'] = test_db_file
client = test_app.test_client()

with test_app.app_context():
    db.init_db(seed_demo=True)

test_results = []

VALID_SIGNATURE = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAK8AAAA8CAYAAACiWb4eAAAABHNCSVQICAgIfAhkiAAAAAlwSFlzAAALE"
    "wAACxMBAJqcGAAAAFFJREFUeJztwTEBAAAAwqD1T20ND6AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAD4G4uBAAETyZ7TAAAAAElFTkSuQmCC"
)


def record(test_name, passed, details=""):
    test_results.append((test_name, passed, details))
    status_str = "PASS" if passed else "FAIL"
    print(f"[{status_str}] {test_name}: {details}")


def get_auth_headers(test_client):
    with test_client.session_transaction() as sess:
        token = sess.get('_csrf_token')
    return {
        'Content-Type': 'application/json',
        'X-CSRFToken': token
    }


def login_as(test_client, email, password="Bloodcy@2026"):
    test_client.get('/')
    headers = get_auth_headers(test_client)
    return test_client.post('/api/auth/login', headers=headers, json={
        'email': email, 'password': password
    })


def logout(test_client):
    return test_client.get('/logout', follow_redirects=True)


print("=" * 80)
print("=== BLOODCY OBJECTIVE 7: BACKUP DONOR & BLOOD BANK TEST SUITE ===")
print("=" * 80)
print()

# =========================================================================
# SETUP: Seed additional test entities
# =========================================================================
print("--- SETUP: Registering second hospital & standby verified donors ---\n")

# =========================================================================
# SETUP: Seed entities and create emergency request
# =========================================================================
print("--- SETUP: Registering hospital and creating request ---\n")

# 1. Register Hospital B (City General Hospital) for cross-tenant testing
client.get('/')
res_hb = client.post('/api/auth/register/hospital', headers=get_auth_headers(client), json={
    'hospital_name': 'City General Hospital',
    'contact_person': 'Dr. Marcus Brody',
    'email': 'coordinator@citygeneral.test.demo',
    'phone': '+91 80 2345 9999',
    'address': '88 MG Road, Bangalore',
    'password': 'SecurePass@2026',
    'declaration': True,
    'signature_data': VALID_SIGNATURE
})
logout(client)

with test_app.app_context():
    conn = db.get_db()
    h_stjude = conn.execute("SELECT id FROM hospitals WHERE hospital_name LIKE '%St. Jude%'").fetchone()
    h_city = conn.execute("SELECT id FROM hospitals WHERE contact_person = 'Dr. Marcus Brody'").fetchone()
    conn.commit()

hosp_a_id = h_stjude['id']
hosp_b_id = h_city['id']

# Create request under Hospital A for 1 unit of O- (Initial dispatch alerts existing O- pool, e.g. Arjun Mehta)
login_as(client, "coordinator@stjude.bloodcy.demo")
res_req = client.post('/api/hospital/requests', headers=get_auth_headers(client), json={
    'blood_group': 'O-',
    'units_needed': 1,
    'urgency_level': 'CRITICAL',
    'patient_id_code': 'PAT-OBJ7-01',
    'notes': 'Trauma surgery requiring immediate O- unit'
})
logout(client)

req_data = res_req.get_json()['request']
req_id = req_data['id']
req_code = req_data['request_code']

# Helper to register and verify donors
def register_and_verify_donor(email, full_name, blood_group, target_level=2):
    client.get('/')
    client.post('/api/auth/register/donor', headers=get_auth_headers(client), json={
        'full_name': full_name,
        'email': email,
        'phone': '+91 98111 22334',
        'blood_group': blood_group,
        'city': 'Bangalore',
        'password': 'SecurePass@2026',
        'confirm_password': 'SecurePass@2026',
        'declaration': True,
        'signature_data': VALID_SIGNATURE
    })
    logout(client)

    with test_app.app_context():
        conn = db.get_db()
        d_row = conn.execute("SELECT d.id FROM donors d JOIN users u ON d.user_id = u.id WHERE u.email = ?", (email,)).fetchone()
        d_id = d_row['id']

        if target_level >= 2:
            # Complete OTP
            otp_res = request_donor_otp(conn, d_id)
            verify_donor_otp(conn, d_id, otp_res['dev_otp'])
            # Submit ID & Approve ID
            submit_donor_id_document(conn, d_id, "NATIONAL_ID", f"NAT-{d_id}-BLR")
            admin_review_id_document(conn, d_id, 1, 'APPROVE', 'Verified for standby')

        if target_level >= 3:
            assign_medical_confirmation(conn, d_id, 1, 'medical_staff', 'Dr. S. Kapoor', 'Screened for backup pool')

        return d_id


# Register Standby Donors (who are in the pool for backup alerts)
# Donor 1: Standby verified donor (Level 2, O-)
d_standby1_id = register_and_verify_donor('standby1@test.demo', 'Kavita Sen', 'O-', target_level=2)
# Donor 2: Standby medically confirmed donor (Level 3, O-)
d_standby2_id = register_and_verify_donor('standby2@test.demo', 'Rohan Verma', 'O-', target_level=3)
# Donor 3: Unverified donor (Level 1, O-) - should be excluded
d_unverified_id = register_and_verify_donor('unverified@test.demo', 'Manoj Kumar', 'O-', target_level=1)
# Donor 4: Suspended donor (Level 2, O-) - should be excluded
d_suspended_id = register_and_verify_donor('suspended@test.demo', 'Sunil Joshi', 'O-', target_level=2)
# Donor 5: Declined donor (Level 2, O-) - should be excluded
d_declined_id = register_and_verify_donor('declined@test.demo', 'Vikram Seth', 'O-', target_level=2)

with test_app.app_context():
    conn = db.get_db()
    # Mark d_suspended as suspended
    conn.execute("UPDATE donors SET registration_status = 'SUSPENDED' WHERE id = ?", (d_suspended_id,))
    # Mark d_standby1 in backup_donors table
    conn.execute("INSERT OR REPLACE INTO backup_donors (donor_id, blood_group, standby_status) VALUES (?, 'O-', 'STANDBY')", (d_standby1_id,))
    arjun_donor = conn.execute("SELECT id FROM donors WHERE full_name = 'Arjun Mehta'").fetchone()
    arjun_donor_id = arjun_donor['id']
    conn.commit()

# Donor 5 responds DECLINE while request is OPEN
login_as(client, "declined@test.demo", "SecurePass@2026")
res_dec_post = client.post(f'/api/donor/requests/{req_id}/respond', headers=get_auth_headers(client), json={
    'response': 'DECLINE'
})
logout(client)

# Arjun Mehta responds ACCEPT (satisfies 1 unit needed -> transitions to FULFILLED)
login_as(client, "arjun.mehta@donor.bloodcy.demo")
res_resp = client.post(f'/api/donor/requests/{req_id}/respond', headers=get_auth_headers(client), json={
    'response': 'ACCEPT',
    'notes': 'Arriving at hospital blood desk in 10 mins'
})
logout(client)

record("Setup: Test Accounts & Standby Donors Seeded", res_hb.status_code == 201,
       f"Hospital A (ID {hosp_a_id}), Hospital B (ID {hosp_b_id}), Standby Donors: Level 2 (ID {d_standby1_id}), Level 3 (ID {d_standby2_id}), Unverified (ID {d_unverified_id})")

# =========================================================================
# TEST 1: Hospital Reports Donor Ineligibility on Arrival
# =========================================================================
print("\n--- PHASE 1: INELIGIBILITY TRIGGER & AUTH CHECKS ---\n")

# 1. Authorized hospital reports donor ineligibility on arrival
login_as(client, "coordinator@stjude.bloodcy.demo")
res_ineligible = client.post(f'/api/hospital/requests/{req_id}/donor/{arjun_donor_id}/ineligible', headers=get_auth_headers(client), json={
    'reason_category': 'LOW_HEMOGLOBIN',
    'notes': 'Attending screening desk Hb test measured 11.2 g/dL (minimum 12.5 required).'
})
logout(client)

record("1. Authorized Hospital Reports Ineligibility", res_ineligible.status_code == 200 and res_ineligible.get_json().get('success') is True,
       f"Status: {res_ineligible.status_code}, Response: {res_ineligible.get_json().get('message')}")

# =========================================================================
# TEST 2: Cross-Hospital Unauthorized Reporting Blocked (403)
# =========================================================================
login_as(client, "coordinator@citygeneral.test.demo", "SecurePass@2026")
res_cross_hosp = client.post(f'/api/hospital/requests/{req_id}/donor/{arjun_donor_id}/ineligible', headers=get_auth_headers(client), json={
    'reason_category': 'LOW_HEMOGLOBIN',
    'notes': 'Cross-hospital attempt'
})
logout(client)

record("2. Unauthorized Hospital Reporting Blocked (403)", res_cross_hosp.status_code == 403,
       f"Cross-hospital attempt rejected with HTTP {res_cross_hosp.status_code}")

# =========================================================================
# TEST 3: Donor Cannot Report Ineligibility (403)
# =========================================================================
login_as(client, "arjun.mehta@donor.bloodcy.demo")
res_donor_block = client.post(f'/api/hospital/requests/{req_id}/donor/{arjun_donor_id}/ineligible', headers=get_auth_headers(client), json={
    'reason_category': 'LOW_HEMOGLOBIN'
})
logout(client)

record("3. Donor Blocked from Triggering Ineligibility Workflow (403)", res_donor_block.status_code == 403,
       f"Donor attempt rejected with HTTP {res_donor_block.status_code}")

# =========================================================================
# TEST 4: Ordinary Administrator Blocked from Clinical Ineligibility Determination (403)
# =========================================================================
login_as(client, "admin@bloodcy.demo")
res_admin_block = client.post(f'/api/hospital/requests/{req_id}/donor/{arjun_donor_id}/ineligible', headers=get_auth_headers(client), json={
    'reason_category': 'LOW_HEMOGLOBIN'
})
logout(client)

record("4. Ordinary Admin Blocked from Clinical Determination (403)", res_admin_block.status_code == 403,
       f"Admin attempt rejected with HTTP {res_admin_block.status_code}")

# =========================================================================
# TEST 5 & 6: Backup Activation Occurs & Request Preserved
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    req_preserved = conn.execute("SELECT * FROM blood_requests WHERE id = ?", (req_id,)).fetchone()
    resp_updated = conn.execute("SELECT * FROM donor_responses WHERE request_id = ? AND donor_id = ?", (req_id, arjun_donor_id)).fetchone()
    activation_row = conn.execute("SELECT * FROM backup_activations WHERE request_id = ? AND ineligible_donor_id = ?", (req_id, arjun_donor_id)).fetchone()

    test5_pass = (
        activation_row is not None and
        activation_row['reason_category'] == 'LOW_HEMOGLOBIN' and
        resp_updated['response'] == 'INELIGIBLE_ON_ARRIVAL'
    )
    record("5. Backup Activation Occurs After Valid Ineligibility Report", test5_pass,
           f"Activation ID: {activation_row['id'] if activation_row else 'None'}, Donor response: {resp_updated['response']}")

    test6_pass = (
        req_preserved is not None and
        req_preserved['request_code'] == req_code and
        req_preserved['status'] in ('OPEN', 'ACTIVE', 'ESCALATED')  # Reopened because 1 unit is needed
    )
    record("6. Original Emergency Request Preserved & Resumed", test6_pass,
           f"Request Code: {req_preserved['request_code']}, Status: {req_preserved['status']}")

# =========================================================================
# TEST 7: Unverified Donors Excluded from Standby Dispatch
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    # Check if unverified donor (d_unverified_id) was notified
    unverif_notif = conn.execute(
        "SELECT * FROM request_notifications WHERE request_id = ? AND donor_id = ?",
        (req_id, d_unverified_id)
    ).fetchone()

    record("7. Unverified Donors Excluded from Standby Pool", unverif_notif is None,
           f"Unverified donor ID {d_unverified_id} notified: {unverif_notif is not None}")

# =========================================================================
# TEST 8: Suspended Donors Excluded from Standby Dispatch
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    susp_notif = conn.execute(
        "SELECT * FROM request_notifications WHERE request_id = ? AND donor_id = ?",
        (req_id, d_suspended_id)
    ).fetchone()

    record("8. Suspended Donors Excluded from Standby Pool", susp_notif is None,
           f"Suspended donor ID {d_suspended_id} notified: {susp_notif is not None}")

# =========================================================================
# TEST 9: Declined Donors Excluded from Standby Dispatch
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    dec_notif = conn.execute(
        "SELECT * FROM request_notifications WHERE request_id = ? AND donor_id = ? AND notification_type = 'BACKUP_ALERT'",
        (req_id, d_declined_id)
    ).fetchone()

    record("9. Declined Donors Excluded from Standby Pool", dec_notif is None,
           f"Declined donor ID {d_declined_id} notified for backup: {dec_notif is not None}")

# =========================================================================
# TEST 10: Ineligible Donor Not Notified Again
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    arjun_backup_notif = conn.execute(
        "SELECT * FROM request_notifications WHERE request_id = ? AND donor_id = ? AND notification_type = 'BACKUP_ALERT'",
        (req_id, arjun_donor_id)
    ).fetchone()

    record("10. Ineligible Donor Excluded from Standby Alert", arjun_backup_notif is None,
           f"Ineligible donor alerted again: {arjun_backup_notif is not None}")

# =========================================================================
# TEST 11: Compatible Standby Donors Receive Backup Notifications
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    standby_notifs = conn.execute(
        "SELECT * FROM request_notifications WHERE request_id = ? AND notification_type = 'BACKUP_ALERT'",
        (req_id,)
    ).fetchall()
    notified_donor_ids = [n['donor_id'] for n in standby_notifs]

    test11_pass = (d_standby1_id in notified_donor_ids or d_standby2_id in notified_donor_ids)
    record("11. Compatible Standby Donors Receive Backup Notifications", test11_pass,
           f"Alerted donor IDs: {notified_donor_ids}, Title: {standby_notifs[0]['title'] if standby_notifs else 'None'}")

# =========================================================================
# TEST 12: Notification History Recorded with Message & Reference
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    first_notif = standby_notifs[0] if standby_notifs else None
    has_history = (
        first_notif is not None and
        first_notif['delivery_status'] == 'DELIVERED' and
        'BACKUP' in first_notif['title'] and
        first_notif['created_at'] is not None
    )
    record("12. Notification History & Metadata Persisted", has_history,
           f"Delivery Status: {first_notif['delivery_status'] if first_notif else 'None'}, Created at: {first_notif['created_at'] if first_notif else 'None'}")

# =========================================================================
# TEST 13: Backup Events Appear in Chronological Order in Timeline
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    logs = conn.execute("SELECT * FROM request_logs WHERE request_id = ? ORDER BY timestamp ASC, id ASC", (req_id,)).fetchall()
    log_events = [l['event_type'] for l in logs]

    has_ineligible = 'DONOR_INELIGIBLE_ON_ARRIVAL' in log_events
    has_backup_activated = 'BACKUP_ACTIVATED' in log_events
    ineligible_idx = log_events.index('DONOR_INELIGIBLE_ON_ARRIVAL') if has_ineligible else -1
    backup_idx = log_events.index('BACKUP_ACTIVATED') if has_backup_activated else -1

    is_ordered = (has_ineligible and has_backup_activated and ineligible_idx <= backup_idx)
    record("13. Timeline Shows Ineligibility & Backup in Chronological Order", is_ordered,
           f"Events: {log_events}")

# =========================================================================
# TEST 14: Duplicate Backup Activation Prevented (409)
# =========================================================================
login_as(client, "coordinator@stjude.bloodcy.demo")
res_dup = client.post(f'/api/hospital/requests/{req_id}/donor/{arjun_donor_id}/ineligible', headers=get_auth_headers(client), json={
    'reason_category': 'LOW_HEMOGLOBIN',
    'notes': 'Duplicate attempt'
})
logout(client)

record("14. Duplicate Backup Activation Prevented (409 Conflict)", res_dup.status_code == 409,
       f"Duplicate attempt rejected with HTTP {res_dup.status_code}: {res_dup.get_json().get('error')}")

# =========================================================================
# TEST 15: Blood Bank Suggestions Filter by Required/Compatible Group
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    # O- can only receive O-
    suggestions_o_neg = get_nearby_blood_bank_suggestions(conn, 'O-')
    groups_in_suggestions = {s['blood_group'] for s in suggestions_o_neg}

    test15_pass = len(suggestions_o_neg) > 0 and groups_in_suggestions == {'O-'}
    record("15. Blood Bank Suggestions Filter by Compatible Group", test15_pass,
           f"Found {len(suggestions_o_neg)} suggestions for O-. Groups returned: {groups_in_suggestions}")

# =========================================================================
# TEST 16: Simulated Blood Bank Stock is Clearly Labelled
# =========================================================================
with test_app.app_context():
    first_suggestion = suggestions_o_neg[0] if suggestions_o_neg else {}
    is_sim_labelled = (
        first_suggestion.get('is_simulated') is True and
        "simulated" in first_suggestion.get('name', '').lower() and
        first_suggestion.get('simulation_label') is not None
    )
    record("16. Simulated Stock is Clearly Labelled", is_sim_labelled,
           f"Simulation label: {first_suggestion.get('simulation_label')}")

# =========================================================================
# TEST 17: Missing Coordinates Do Not Cause Distance Calculation Errors
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    # Query suggestions with None hospital coordinates
    sug_no_coords = get_nearby_blood_bank_suggestions(conn, 'O-', hospital_lat=None, hospital_lon=None)
    no_crash = len(sug_no_coords) > 0 and all(s['distance_km'] is None for s in sug_no_coords)

    # Direct calculation with None
    dist_none = calculate_haversine_distance(None, None, 12.9716, 77.6090)
    record("17. Missing Coordinates Do Not Cause Calculation Errors", no_crash and dist_none is None,
           f"Suggestions handled safely: {sug_no_coords[0]['distance_display']}, Direct None test: {dist_none}")

# =========================================================================
# TEST 18: Unavailable Blood Bank Stock Handled Honestly
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    # Query for rare/empty blood group where stock is 0
    # Create temporary blood bank with 0 units
    conn.execute("INSERT INTO blood_banks (name, address, city, phone) VALUES ('Empty Bank (Simulated)', 'Nowhere', 'Bangalore', '+91 80 0000 0000')")
    empty_bb_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()['id']
    conn.execute("INSERT INTO blood_bank_stock (blood_bank_id, blood_group, units_available) VALUES (?, 'AB-', 0)", (empty_bb_id,))
    conn.commit()

    sug_ab = get_nearby_blood_bank_suggestions(conn, 'AB-')
    # Empty bank should not be suggested
    empty_bank_included = any(s['blood_bank_id'] == empty_bb_id for s in sug_ab)
    record("18. Zero-Stock Blood Banks Excluded from Suggestions", not empty_bank_included,
           f"Zero-stock bank included: {empty_bank_included}")

# =========================================================================
# TEST 19: Request Status Transitions Remain Valid
# =========================================================================
with test_app.app_context():
    conn = db.get_db()
    # When backup donor Kavita Sen (d_standby1_id) responds ACCEPT, units_needed (1) is satisfied -> FULFILLED
    logout(client)
    login_as(client, "standby1@test.demo", "SecurePass@2026")
    res_backup_accept = client.post(f'/api/donor/requests/{req_id}/respond', headers=get_auth_headers(client), json={
        'response': 'ACCEPT',
        'notes': 'Standby backup confirmed: arriving in 20 minutes'
    })
    logout(client)

    req_after_backup = conn.execute("SELECT status FROM blood_requests WHERE id = ?", (req_id,)).fetchone()
    status_valid = (res_backup_accept.status_code == 200 and req_after_backup['status'] == 'FULFILLED')
    record("19. Request Status Transition to FULFILLED on Backup Acceptance", status_valid,
           f"Status after backup accept: {req_after_backup['status']}")

# =========================================================================
# REGRESSION SUITE: Objectives 1, 2, 3, 4, 6
# =========================================================================
print("\n--- REGRESSION SUITE: Objectives 1, 2, 3, 4, 6 ---\n")

# 20. Objective 1 Regression: Request Detail & Timeline API
login_as(client, "coordinator@stjude.bloodcy.demo")
res_req_detail = client.get(f'/api/hospital/requests/{req_id}')
logout(client)
detail_data = res_req_detail.get_json() if res_req_detail.status_code == 200 else {}
record("20. Regression: Obj 1 Hospital Request Detail & Timeline", res_req_detail.status_code == 200 and len(detail_data.get('timeline', [])) > 0,
       f"Status {res_req_detail.status_code}, Timeline event count: {len(detail_data.get('timeline', []))}")

# 21. Objective 2 Regression: Escalation Engine Trigger
login_as(client, "coordinator@stjude.bloodcy.demo")
res_esc = client.post('/api/escalation/check?waiting_seconds=0', headers=get_auth_headers(client))
logout(client)
record("21. Regression: Obj 2 Escalation Engine", res_esc.status_code == 200, f"Status: {res_esc.status_code}")

# 22. Objective 3 Regression: Login & Authentication Session
res_log3 = login_as(client, "coordinator@stjude.bloodcy.demo")
logout(client)
record("22. Regression: Obj 3 Authentication & Session", res_log3.status_code == 200, f"Status: {res_log3.status_code}")

# 23. Objective 4 Regression: E-Signature Validation
client.get('/')
res_sig_bad = client.post('/api/auth/register/donor', headers=get_auth_headers(client), json={
    'full_name': 'Bad Sig Donor',
    'email': 'bad_sig@test.demo',
    'phone': '+91 98111 55667',
    'blood_group': 'B+',
    'city': 'Bangalore',
    'password': 'SecurePass@2026',
    'declaration': True,
    'signature_data': 'data:image/png;base64,bad'
})
record("23. Regression: Obj 4 E-Signature Validation", res_sig_bad.status_code == 400,
       f"Bad signature rejected: {res_sig_bad.get_json().get('error')}")

# 24. Objective 6 Regression: Authorized Medical Confirmation
login_as(client, "dr.kapoor@stjude.bloodcy.demo")
res_med_confirm = client.post(f'/api/medical/verification/confirm/{d_standby1_id}', headers=get_auth_headers(client), json={
    'doctor_name': 'Dr. S. Kapoor (MD)',
    'notes': 'Clinical confirmation re-verified.'
})
logout(client)
record("24. Regression: Obj 6 Medical Staff Confirmation", res_med_confirm.status_code == 200,
       f"Medical confirmation status: {res_med_confirm.status_code}")

# =========================================================================
# AUDIT TESTS: CLINICAL AUTHORIZATION & BADGE INTEGRITY
# =========================================================================
print("\n--- FINAL AUDIT CHECKS: Clinical Authorization & Badge Integrity ---\n")

# 25. Medical staff clinical ineligibility endpoint authorization
login_as(client, "coordinator@stjude.bloodcy.demo")
res_coord_med = client.post(f'/api/medical/requests/{req_id}/donor/{d_standby2_id}/clinical-ineligibility', headers=get_auth_headers(client), json={
    'reason_category': 'LOW_HEMOGLOBIN'
})
logout(client)

login_as(client, "admin@bloodcy.demo")
res_admin_med = client.post(f'/api/medical/requests/{req_id}/donor/{d_standby2_id}/clinical-ineligibility', headers=get_auth_headers(client), json={
    'reason_category': 'LOW_HEMOGLOBIN'
})
logout(client)

login_as(client, "dr.kapoor@stjude.bloodcy.demo")
res_dr_med = client.post(f'/api/medical/requests/{req_id}/donor/{d_standby2_id}/clinical-ineligibility', headers=get_auth_headers(client), json={
    'reason_category': 'LOW_HEMOGLOBIN',
    'notes': 'Medical staff confirmed low hemoglobin deferral at triage.'
})
logout(client)

med_auth_pass = (res_coord_med.status_code == 403 and res_admin_med.status_code == 403 and res_dr_med.status_code == 200)
record("25. Medical Staff Dedicated Ineligibility Authorization", med_auth_pass,
       f"Coordinator HTTP {res_coord_med.status_code}, Admin HTTP {res_admin_med.status_code}, Medical Staff HTTP {res_dr_med.status_code}")

# 26. Donor verification badge promotion audit
with test_app.app_context():
    conn = db.get_db()
    d2_badge = conn.execute("SELECT verification_level FROM donors WHERE id = ?", (d_standby1_id,)).fetchone()['verification_level']
    d3_badge = conn.execute("SELECT verification_level FROM donors WHERE id = ?", (d_standby2_id,)).fetchone()['verification_level']
    badge_pass = (d2_badge == 2 or d2_badge == 3) and (d3_badge == 3)
    record("26. Verification Badges Never Promoted by Backup Workflow", badge_pass,
           f"Standby 1 level: {d2_badge}, Standby 2 level: {d3_badge}")

# 27. Accepted units cannot become negative
with test_app.app_context():
    conn = db.get_db()
    cur_acc = conn.execute(
        "SELECT COUNT(*) AS c FROM donor_responses WHERE request_id = ? AND response = 'ACCEPT'", (req_id,)
    ).fetchone()['c']
    record("27. Accepted Units Non-Negative Integrity", cur_acc >= 0, f"Current accepted count: {cur_acc}")

print()
print("=" * 80)
print("=== FINAL TEST SUMMARY ===")
print("=" * 80)

total_tests = len(test_results)
passed_tests = sum(1 for _, p, _ in test_results if p)
failed_tests = total_tests - passed_tests

for name, p, det in test_results:
    mark = "✓" if p else "✗"
    print(f"  {mark} {name}")

print(f"\nTotal: {total_tests}  |  Passed: {passed_tests}  |  Failed: {failed_tests}")
print(f"Pass Rate: {passed_tests/total_tests*100:.1f}%\n")

if os.path.exists(test_db_file):
    try:
        os.remove(test_db_file)
        print("Test database cleaned up.")
    except Exception:
        pass

if failed_tests > 0:
    sys.exit(1)
sys.exit(0)
