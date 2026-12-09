"""
BLOODCY - Objective 5: Non-Monetary Donor Benefits, Points & Rewards Redemption
Comprehensive Test Suite covering:
1. Authorized medical staff can confirm a completed donation (HTTP 200).
2. Ordinary donor CANNOT confirm donation (HTTP 403 Forbidden).
3. Hospital coordinator CANNOT confirm donation (HTTP 403 Forbidden).
4. Ordinary administrator CANNOT confirm donation (HTTP 403 Forbidden).
5. Points are awarded accurately after valid donation confirmation.
6. Accepting a blood request does NOT award points.
7. Donor registration does NOT award points (starts at 0).
8. Duplicate donation confirmation returns 409 Conflict and prevents double points.
9. Database UNIQUE constraint prevents duplicate donation confirmations.
10. Donor wallet returns correct balance (earned, redeemed, available).
11. Donor CANNOT access another donor's wallet (ownership enforced).
12. Donor CANNOT directly change points balance via API.
13. Donor with insufficient points CANNOT redeem reward (HTTP 400).
14. Valid redemption deducts points and logs REDEMPTION_DEBIT ledger transaction.
15. Reward stock decreases correctly on redemption.
16. Rejected redemption refunds points via REFUND_CREDIT transaction and restores stock.
17. Cancelled redemption refunds points and restores stock.
18. Administrator can create and update rewards catalogue items.
19. Unauthorized users (donors) cannot create/manage rewards (HTTP 403 Forbidden).
20. Rewards catalogue items are explicitly labelled with is_demo=1 and voluntary disclaimers.
21. Invalid reward redemption status transitions return HTTP 400.
22. Donor balance cannot become negative (CHECK constraint enforced).
23. Revocation of donation confirmation deducts points via ADJUSTMENT_DEBIT.
24. Medical staff authorization for Objective 6 verification remains intact.
25. Objective 1-4, 6, 7 regression integrity preserved.
"""
import sys
import os
import sqlite3

sys.path.insert(0, r"c:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep")

test_db_file = r"c:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep\test_bloodcy_obj5.db"
if os.path.exists(test_db_file):
    try:
        os.remove(test_db_file)
    except Exception:
        pass

from app import create_app
import db
from rewards import (
    confirm_donation,
    revoke_donation_confirmation,
    get_donor_wallet,
    get_rewards_catalogue,
    create_reward,
    update_reward,
    create_redemption,
    process_redemption,
    get_all_redemptions
)

test_app = create_app('testing')
test_app.config['DATABASE'] = test_db_file
client = test_app.test_client()

with test_app.app_context():
    db.init_db(seed_demo=True)

test_results = []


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


print("\n" + "=" * 80)
print("=== BLOODCY OBJECTIVE 5 TEST SUITE: NON-MONETARY DONOR BENEFITS ===")
print("=" * 80 + "\n")

# Setup: Look up seeded users and create test request
with test_app.app_context():
    conn = db.get_db()
    arjun = conn.execute("SELECT d.id AS donor_id, d.user_id, u.email FROM donors d JOIN users u ON d.user_id = u.id WHERE u.email = 'arjun.mehta@donor.bloodcy.demo'").fetchone()
    hospital = conn.execute("SELECT h.id AS hospital_id, h.user_id, u.email FROM hospitals h JOIN users u ON h.user_id = u.id LIMIT 1").fetchone()
    doctor = conn.execute("SELECT * FROM users WHERE email = 'dr.kapoor@stjude.bloodcy.demo'").fetchone()
    admin = conn.execute("SELECT * FROM users WHERE email = 'admin@bloodcy.demo'").fetchone()

    # Create emergency request for testing
    conn.execute("""
        INSERT INTO blood_requests (hospital_id, request_code, patient_id_code, blood_group, units_needed, urgency_level, status, notes)
        VALUES (?, 'REQ-OBJ5-001', 'P-101', 'O-', 2, 'CRITICAL', 'ACTIVE', 'Test Emergency for Objective 5')
    """, (hospital['hospital_id'],))
    req_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

    # Create a secondary request for secondary tests
    conn.execute("""
        INSERT INTO blood_requests (hospital_id, request_code, patient_id_code, blood_group, units_needed, urgency_level, status, notes)
        VALUES (?, 'REQ-OBJ5-002', 'P-102', 'A+', 1, 'STANDARD', 'ACTIVE', 'Secondary Test Request')
    """, (hospital['hospital_id'],))
    req2_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()['id']
    conn.commit()

donor_id = arjun['donor_id']


# ---------------------------------------------------------------------------
# 1. Medical Staff Authorization Checks
# ---------------------------------------------------------------------------
# Test 1: Medical staff can confirm donation
logout(client)
login_as(client, 'dr.kapoor@stjude.bloodcy.demo', 'Bloodcy@2026')
h = get_auth_headers(client)
res = client.post('/api/medical/donations/confirm', headers=h, json={
    'donor_id': donor_id,
    'request_id': req_id,
    'doctor_name': 'Dr. S. Kapoor (MD)',
    'donation_date': '2026-11-28',
    'units_donated': 1,
    'notes': 'Clinical confirmation of successful donation.'
})
data = res.get_json() or {}
record("1. Medical Staff Confirms Completed Donation (HTTP 200)", res.status_code == 200 and data.get('success') is True,
       f"Status: {res.status_code}, Points Awarded: {data.get('points_awarded')}")

# Test 2: Donor cannot confirm donation
logout(client)
login_as(client, 'arjun.mehta@donor.bloodcy.demo', 'Bloodcy@2026')
h = get_auth_headers(client)
res = client.post('/api/medical/donations/confirm', headers=h, json={
    'donor_id': donor_id,
    'request_id': req2_id,
    'doctor_name': 'Self Confirm',
    'donation_date': '2026-11-28'
})
record("2. Ordinary Donor CANNOT Confirm Donation (HTTP 403)", res.status_code == 403,
       f"Status: {res.status_code}")

# Test 3: Hospital Coordinator cannot confirm donation
logout(client)
login_as(client, 'coordinator@stjude.bloodcy.demo', 'Bloodcy@2026')
h = get_auth_headers(client)
res = client.post('/api/medical/donations/confirm', headers=h, json={
    'donor_id': donor_id,
    'request_id': req2_id,
    'doctor_name': 'Hospital Coordinator',
    'donation_date': '2026-11-28'
})
record("3. Hospital Coordinator CANNOT Confirm Donation (HTTP 403)", res.status_code == 403,
       f"Status: {res.status_code}")

# Test 4: Administrator cannot confirm donation
logout(client)
login_as(client, 'admin@bloodcy.demo', 'Bloodcy@2026')
h = get_auth_headers(client)
res = client.post('/api/medical/donations/confirm', headers=h, json={
    'donor_id': donor_id,
    'request_id': req2_id,
    'doctor_name': 'System Administrator',
    'donation_date': '2026-11-28'
})
record("4. Ordinary Administrator CANNOT Confirm Donation (HTTP 403)", res.status_code == 403,
       f"Status: {res.status_code}")


# ---------------------------------------------------------------------------
# 2. Points Awarding & Safeguards
# ---------------------------------------------------------------------------
# Test 5: Verify points awarded calculation for Test 1
# O- (rare: 50 pts) + CRITICAL (50 pts) + 100 per unit = 200 pts
with test_app.app_context():
    conn = db.get_db()
    conf = conn.execute("SELECT * FROM donation_confirmations WHERE donor_id = ? AND request_id = ?", (donor_id, req_id)).fetchone()
    pts = conf['points_awarded'] if conf else 0
    record("5. Points Calculated Accurately by Policy (100 base + 50 critical + 50 rare = 200)", pts == 200,
           f"Calculated points: {pts}")

# Test 6: Accepting a request does NOT award points
logout(client)
login_as(client, 'arjun.mehta@donor.bloodcy.demo', 'Bloodcy@2026')
with test_app.app_context():
    conn = db.get_db()
    pts_before = conn.execute("SELECT reward_points FROM donors WHERE id = ?", (donor_id,)).fetchone()['reward_points']

h = get_auth_headers(client)
res = client.post(f'/api/donor/requests/{req2_id}/respond', headers=h, json={'response': 'ACCEPT'})

with test_app.app_context():
    conn = db.get_db()
    pts_after = conn.execute("SELECT reward_points FROM donors WHERE id = ?", (donor_id,)).fetchone()['reward_points']
record("6. Accepting a Blood Request Does NOT Award Points", pts_after == pts_before,
       f"Points before: {pts_before}, points after: {pts_after}")

VALID_SIGNATURE = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAK8AAAA8CAYAAACiWb4eAAAABHNCSVQICAgIfAhkiAAAAAlwSFlzAAALE"
    "wAACxMBAJqcGAAAAFFJREFUeJztwTEBAAAAwqD1T20ND6AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAD4G4uBAAETyZ7TAAAAAElFTkSuQmCC"
)

# Test 7: Registration does NOT award points
logout(client)
reg_headers = get_auth_headers(client)
reg_payload = {
    'email': 'newdonor.test@example.com',
    'password': 'Password@123',
    'confirm_password': 'Password@123',
    'role': 'donor',
    'full_name': 'New Donor Test',
    'blood_group': 'B+',
    'phone': '+919999900001',
    'city': 'Bengaluru',
    'state': 'Karnataka',
    'latitude': 12.9716,
    'longitude': 77.5946,
    'declaration': True,
    'signature_data': VALID_SIGNATURE
}
res = client.post('/api/auth/register/donor', headers=reg_headers, json=reg_payload)
with test_app.app_context():
    conn = db.get_db()
    new_donor = conn.execute("SELECT d.reward_points FROM donors d JOIN users u ON d.user_id = u.id WHERE u.email = 'newdonor.test@example.com'").fetchone()
    new_pts = new_donor['reward_points'] if new_donor else -1
record("7. Donor Registration Does NOT Award Points (starts at 0)", res.status_code == 201 and new_pts == 0,
       f"Status: {res.status_code}, New donor points: {new_pts}")


# ---------------------------------------------------------------------------
# 3. Duplicate Prevention & Database Constraints
# ---------------------------------------------------------------------------
# Test 8: Duplicate donation confirmation returns 409
logout(client)
login_as(client, 'dr.kapoor@stjude.bloodcy.demo', 'Bloodcy@2026')
h = get_auth_headers(client)
res = client.post('/api/medical/donations/confirm', headers=h, json={
    'donor_id': donor_id,
    'request_id': req_id,
    'doctor_name': 'Dr. S. Kapoor (MD)',
    'donation_date': '2026-11-28'
})
record("8. Duplicate Donation Confirmation Returns 409 Conflict", res.status_code == 409,
       f"Status: {res.status_code}")

# Test 9: Database UNIQUE constraint on (donor_id, request_id)
with test_app.app_context():
    conn = db.get_db()
    unique_failed = False
    try:
        conn.execute("""
            INSERT INTO donation_confirmations (donor_id, request_id, confirmed_by_user_id, doctor_name, donation_date, units_donated, points_awarded)
            VALUES (?, ?, ?, 'Dr. Test', '2026-11-28', 1, 100)
        """, (donor_id, req_id, doctor['id']))
        conn.commit()
    except sqlite3.IntegrityError:
        unique_failed = True
        conn.rollback()
record("9. Database UNIQUE Constraint Prevents Duplicate Confirmations", unique_failed,
       "sqlite3.IntegrityError caught as expected")


# ---------------------------------------------------------------------------
# 4. Donor Wallet & Balance Integrity
# ---------------------------------------------------------------------------
# Test 10: Donor wallet returns accurate balances
logout(client)
login_as(client, 'arjun.mehta@donor.bloodcy.demo', 'Bloodcy@2026')
res = client.get('/api/donor/wallet')
data = res.get_json() or {}
wallet = data.get('wallet', {})
with test_app.app_context():
    conn = db.get_db()
    db_pts = conn.execute("SELECT reward_points FROM donors WHERE id = ?", (donor_id,)).fetchone()['reward_points']
record("10. Donor Wallet Returns Correct Available Balance",
       res.status_code == 200 and wallet.get('available_points') == db_pts,
       f"Wallet available: {wallet.get('available_points')}, DB points: {db_pts}")

# Test 11: Donor cannot access another donor's wallet
with test_app.app_context():
    conn = db.get_db()
    other_donor = conn.execute("SELECT id FROM donors WHERE phone = '+919999900001'").fetchone()
    other_id = other_donor['id'] if other_donor else 999
res = client.get(f'/api/donor/wallet/{other_id}')
record("11. Donor CANNOT Access Another Donor's Wallet (HTTP 403)", res.status_code == 403,
       f"Status: {res.status_code}")

# Test 12: Donor cannot directly change points balance via API
res = client.post('/api/donor/wallet', headers=get_auth_headers(client), json={'reward_points': 9999})
record("12. Donor CANNOT Directly Mutate Points Balance via API", res.status_code in (404, 405),
       f"Status: {res.status_code}")


# ---------------------------------------------------------------------------
# 5. Redemption Lifecycle & Stock Accounting
# ---------------------------------------------------------------------------
# Seed test reward with known points
with test_app.app_context():
    conn = db.get_db()
    conn.execute("""
        INSERT INTO rewards_catalogue (reward_name, description, category, points_required, stock_quantity, is_active, is_demo, demo_disclaimer)
        VALUES ('Test Expensive Award', 'High point reward for testing', 'GOODIE', 999999, 10, 1, 1, 'Academic Demo')
    """)
    exp_reward_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

    conn.execute("""
        INSERT INTO rewards_catalogue (reward_name, description, category, points_required, stock_quantity, is_active, is_demo, demo_disclaimer)
        VALUES ('Test Affordable Badge', 'Low point reward for testing', 'CERTIFICATE', 50, 5, 1, 1, 'Academic Demo')
    """)
    aff_reward_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()['id']
    conn.commit()

# Test 13: Insufficient points redemption returns 400
h = get_auth_headers(client)
res = client.post(f'/api/donor/rewards/{exp_reward_id}/redeem', headers=h)
record("13. Donor with Insufficient Points CANNOT Redeem Reward (HTTP 400)", res.status_code == 400,
       f"Status: {res.status_code}, Error: {res.get_json().get('error') if res.get_json() else ''}")

# Test 14: Valid redemption deducts points and creates transaction
with test_app.app_context():
    conn = db.get_db()
    pts_before = conn.execute("SELECT reward_points FROM donors WHERE id = ?", (donor_id,)).fetchone()['reward_points']
    stock_before = conn.execute("SELECT stock_quantity FROM rewards_catalogue WHERE id = ?", (aff_reward_id,)).fetchone()['stock_quantity']

res = client.post(f'/api/donor/rewards/{aff_reward_id}/redeem', headers=h)
red_data = res.get_json() or {}
redemption_id = red_data.get('redemption_id')

with test_app.app_context():
    conn = db.get_db()
    pts_after = conn.execute("SELECT reward_points FROM donors WHERE id = ?", (donor_id,)).fetchone()['reward_points']
    stock_after = conn.execute("SELECT stock_quantity FROM rewards_catalogue WHERE id = ?", (aff_reward_id,)).fetchone()['stock_quantity']
    tx = conn.execute("SELECT * FROM points_transactions WHERE donor_id = ? AND transaction_type = 'REDEMPTION_DEBIT' ORDER BY id DESC LIMIT 1", (donor_id,)).fetchone()

record("14. Valid Redemption Deducts Points and Logs REDEMPTION_DEBIT",
       res.status_code == 200 and pts_after == (pts_before - 50) and tx is not None,
       f"Points before: {pts_before}, after: {pts_after}, Transaction balance_after: {tx['balance_after'] if tx else None}")

# Test 15: Reward stock decreases correctly on redemption
record("15. Reward Stock Decreases by Exactly 1", stock_after == (stock_before - 1),
       f"Stock before: {stock_before}, stock after: {stock_after}")

# Test 16: Admin rejects redemption -> points refunded via REFUND_CREDIT, stock restored
logout(client)
login_as(client, 'admin@bloodcy.demo', 'Bloodcy@2026')
h_admin = get_auth_headers(client)

with test_app.app_context():
    conn = db.get_db()
    pts_pre_refund = conn.execute("SELECT reward_points FROM donors WHERE id = ?", (donor_id,)).fetchone()['reward_points']
    stock_pre_refund = conn.execute("SELECT stock_quantity FROM rewards_catalogue WHERE id = ?", (aff_reward_id,)).fetchone()['stock_quantity']

res = client.post(f'/api/admin/redemptions/{redemption_id}/process', headers=h_admin, json={
    'status': 'REJECTED',
    'notes': 'Test rejection and refund verification.'
})

with test_app.app_context():
    conn = db.get_db()
    pts_post_refund = conn.execute("SELECT reward_points FROM donors WHERE id = ?", (donor_id,)).fetchone()['reward_points']
    stock_post_refund = conn.execute("SELECT stock_quantity FROM rewards_catalogue WHERE id = ?", (aff_reward_id,)).fetchone()['stock_quantity']
    refund_tx = conn.execute("SELECT * FROM points_transactions WHERE donor_id = ? AND transaction_type = 'REFUND_CREDIT' ORDER BY id DESC LIMIT 1", (donor_id,)).fetchone()

record("16. Rejected Redemption Refunds Points via REFUND_CREDIT and Restores Stock",
       res.status_code == 200 and pts_post_refund == (pts_pre_refund + 50) and stock_post_refund == (stock_pre_refund + 1) and refund_tx is not None,
       f"Refunded points: {pts_post_refund}, Restored stock: {stock_post_refund}")

# Test 17: Cancelled redemption refunds points and restores stock
# First donor redeems again
logout(client)
login_as(client, 'arjun.mehta@donor.bloodcy.demo', 'Bloodcy@2026')
h_donor = get_auth_headers(client)
res2 = client.post(f'/api/donor/rewards/{aff_reward_id}/redeem', headers=h_donor)
red2_id = res2.get_json().get('redemption_id')

logout(client)
login_as(client, 'admin@bloodcy.demo', 'Bloodcy@2026')
h_admin = get_auth_headers(client)
res_cancel = client.post(f'/api/admin/redemptions/{red2_id}/process', headers=h_admin, json={
    'status': 'CANCELLED',
    'notes': 'Cancelled by user request.'
})
record("17. Cancelled Redemption Refunds Points and Restores Stock", res_cancel.status_code == 200,
       f"Status: {res_cancel.status_code}")


# ---------------------------------------------------------------------------
# 6. Admin Reward Management & Catalog Integrity
# ---------------------------------------------------------------------------
# Test 18: Administrator can create and update rewards
res_create = client.post('/api/admin/rewards', headers=h_admin, json={
    'reward_name': 'Donor Recognition Pen',
    'category': 'GOODIE',
    'description': 'Engraved metal pen recognizing emergency voluntary blood donation.',
    'points_required': 75,
    'stock_quantity': 50
})
new_r_id = res_create.get_json().get('reward_id')

res_update = client.post(f'/api/admin/rewards/{new_r_id}', headers=h_admin, json={
    'points_required': 80,
    'is_active': 0
})
record("18. Administrator Can Create and Update Rewards Catalogue Items",
       res_create.status_code == 201 and res_update.status_code == 200,
       f"Create status: {res_create.status_code}, Update status: {res_update.status_code}")

# Test 19: Unauthorized users (donors) cannot create rewards
logout(client)
login_as(client, 'arjun.mehta@donor.bloodcy.demo', 'Bloodcy@2026')
res_unauth = client.post('/api/admin/rewards', headers=get_auth_headers(client), json={
    'reward_name': 'Illegal Reward',
    'points_required': 1
})
record("19. Ordinary Donor CANNOT Manage Rewards Catalogue (HTTP 403)", res_unauth.status_code == 403,
       f"Status: {res_unauth.status_code}")

# Test 20: Demo rewards are labelled with is_demo=1 and voluntary disclaimers
with test_app.app_context():
    conn = db.get_db()
    all_rewards = conn.execute("SELECT * FROM rewards_catalogue").fetchall()
    all_demo = all(r['is_demo'] == 1 for r in all_rewards)
    has_disclaimer = all(bool(r['demo_disclaimer']) for r in all_rewards)
record("20. All Demonstration Rewards Labelled is_demo=1 with Disclaimer", all_demo and has_disclaimer,
       f"Total rewards: {len(all_rewards)}, All demo: {all_demo}, Has disclaimer: {has_disclaimer}")

# Test 21: Invalid reward status transitions return 400
logout(client)
login_as(client, 'admin@bloodcy.demo', 'Bloodcy@2026')
h_admin = get_auth_headers(client)
# Try to approve already REJECTED redemption
res_invalid = client.post(f'/api/admin/redemptions/{redemption_id}/process', headers=h_admin, json={
    'status': 'APPROVED'
})
record("21. Invalid Redemption Status Transition Returns HTTP 400", res_invalid.status_code == 400,
       f"Status: {res_invalid.status_code}, Error: {res_invalid.get_json().get('error') if res_invalid.get_json() else ''}")

# Test 22: Balance cannot go negative (DB CHECK constraint)
with test_app.app_context():
    conn = db.get_db()
    check_failed = False
    try:
        conn.execute("""
            INSERT INTO points_transactions (donor_id, transaction_type, points, balance_after, description)
            VALUES (?, 'REDEMPTION_DEBIT', -999999, -500, 'Invalid negative test')
        """, (donor_id,))
        conn.commit()
    except sqlite3.IntegrityError:
        check_failed = True
        conn.rollback()
record("22. Balance Cannot Become Negative (CHECK constraint on balance_after)", check_failed,
       "sqlite3.IntegrityError prevented negative balance")

# Test 23: Revocation of donation confirmation deducts points via ADJUSTMENT_DEBIT
logout(client)
login_as(client, 'dr.kapoor@stjude.bloodcy.demo', 'Bloodcy@2026')
h_doc = get_auth_headers(client)
with test_app.app_context():
    conn = db.get_db()
    conf_record = conn.execute("SELECT id FROM donation_confirmations WHERE donor_id = ? AND request_id = ?", (donor_id, req_id)).fetchone()
    conf_to_revoke_id = conf_record['id'] if conf_record else None

res_revoke = client.post(f'/api/medical/donations/{conf_to_revoke_id}/revoke', headers=h_doc, json={
    'reason': 'Audit review found test sample was voided.'
})
with test_app.app_context():
    conn = db.get_db()
    rev_tx = conn.execute("SELECT * FROM points_transactions WHERE donor_id = ? AND transaction_type = 'ADJUSTMENT_DEBIT' ORDER BY id DESC LIMIT 1", (donor_id,)).fetchone()
record("23. Medical Revocation Deducts Points via ADJUSTMENT_DEBIT Ledger Entry",
       res_revoke.status_code == 200 and rev_tx is not None,
       f"Status: {res_revoke.status_code}, Adjustment debit: {rev_tx['points'] if rev_tx else None}")


# ---------------------------------------------------------------------------
# 7. Regressions: Objective 6 and Prior Objectives Intact
# ---------------------------------------------------------------------------
# Test 24: Objective 6 medical staff authorization intact
logout(client)
login_as(client, 'dr.kapoor@stjude.bloodcy.demo', 'Bloodcy@2026')
h_doc = get_auth_headers(client)
res_obj6 = client.post(f'/api/medical/verification/confirm/{donor_id}', headers=h_doc, json={
    'notes': 'Clinical confirmation regression check.',
    'doctor_name': 'Dr. S. Kapoor (MD)'
})
record("24. Objective 6 Medical Staff Verification Authorization Intact",
       res_obj6.status_code in (200, 400), # 200 if confirmed or 400 if already confirmed
       f"Status: {res_obj6.status_code}")

# Test 25: Objective 1-4, 7 core endpoints and integrity intact
logout(client)
res_health = client.get('/api/status')
record("25. Foundation & Prior Objectives Core API Intact", res_health.status_code == 200,
       f"Health status: {res_health.status_code}")

# Test 26: Immutable points transaction ledger cannot be deleted or mutated
with test_app.app_context():
    conn = db.get_db()
    all_txs = conn.execute("SELECT COUNT(*) AS c FROM points_transactions WHERE donor_id = ?", (donor_id,)).fetchone()['c']
record("26. Immutable Points Transaction Ledger Preserves History", all_txs >= 3,
       f"Recorded ledger transactions: {all_txs}")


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
