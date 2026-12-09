"""
BLOODCY - Donation Completion Certificate Test Suite
Tests all 16 required certificate policy, security, QR verification, and PDF export scenarios.
"""
import io
import os
import sys
from pypdf import PdfReader

sys.path.insert(0, r"c:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep")

test_db_file = r"c:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep\test_bloodcy_certs.db"
if os.path.exists(test_db_file):
    try:
        os.remove(test_db_file)
    except Exception:
        pass

from app import create_app
import db
from certificates import issue_certificate_for_confirmation

test_app = create_app('testing')
test_app.config['DATABASE'] = test_db_file
client = test_app.test_client()

with test_app.app_context():
    db.init_db(seed_demo=True)

results = []

def record(name, passed, details=""):
    results.append((name, bool(passed), details))
    print(f"[{'PASS' if passed else 'FAIL'}] {name}: {details}")

def csrf_headers(c):
    with c.session_transaction() as sess:
        tok = sess.get('_csrf_token')
    return {'Content-Type': 'application/json', 'X-CSRFToken': tok}

def login_as(c, email, pwd="Bloodcy@2026"):
    c.get('/')
    return c.post('/api/auth/login', headers=csrf_headers(c), json={'email': email, 'password': pwd})

def logout(c):
    return c.get('/logout', follow_redirects=True)

VALID_SIG = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAK8AAAA8CAYAAACiWb4eAAAABHNCSVQICAgIfAhkiAAAAAlwSFlzAAALE"
    "wAACxMBAJqcGAAAAFFJREFUeJztwTEBAAAAwqD1T20ND6AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAD4G4uBAAETyZ7TAAAAAElFTkSuQmCC"
)

# Register a second donor with a long name for tests 9, 15, 16 and 50-donation milestone tests
client.get('/')
res_reg = client.post('/api/auth/register/donor', headers=csrf_headers(client), json={
    'full_name': 'Thiruvananthapuram Venkatasubramanian Krishnamurthy',
    'email': 'longname.donor@demo.test',
    'phone': '+91 98765 11223',
    'blood_group': 'O-',
    'city': 'Bangalore',
    'password': 'Password@123',
    'confirm_password': 'Password@123',
    'declaration': True,
    'signature_data': VALID_SIG
})
logout(client)

with test_app.app_context():
    conn = db.get_db()
    arjun = conn.execute("SELECT d.id, d.user_id FROM donors d JOIN users u ON d.user_id = u.id WHERE u.email = 'arjun.mehta@donor.bloodcy.demo'").fetchone()
    long_donor = conn.execute("SELECT d.id, d.user_id FROM donors d JOIN users u ON d.user_id = u.id WHERE u.email = 'longname.donor@demo.test'").fetchone()
    hosp = conn.execute("SELECT id FROM hospitals LIMIT 1").fetchone()
    arjun_id = arjun['id']
    long_donor_id = long_donor['id']
    hosp_id = hosp['id']

    # Create 51 blood requests so we can test donations 1..50 cleanly
    req_ids = []
    for i in range(1, 52):
        conn.execute(
            """INSERT INTO blood_requests (hospital_id, request_code, patient_id_code, blood_group, units_needed, urgency_level, status)
               VALUES (?, ?, ?, 'O-', 1, 'CRITICAL', 'ACTIVE')""",
            (hosp_id, f'REQ-CERT-{i:03d}', f'PAT-C-{i:03d}')
        )
        req_ids.append(conn.execute("SELECT last_insert_rowid() AS id").fetchone()['id'])
    conn.commit()

# Test 6 & 7: Donor responses and unconfirmed donations do not produce certificates
login_as(client, 'arjun.mehta@donor.bloodcy.demo')
client.post(f'/api/donor/requests/{req_ids[0]}/respond', headers=csrf_headers(client), json={'response': 'ACCEPT'})
res_certs_empty = client.get('/api/donor/certificates')
dd_empty_html = client.get('/donor/dashboard').get_data(as_text=True)
record("6 & 7. Unconfirmed Donations & Donor Request Acceptance Produce No Certificates",
       res_certs_empty.get_json()['count'] == 0 and 'No certificates earned yet.' in dd_empty_html,
       f"count={res_certs_empty.get_json()['count']}")
logout(client)

# Test 10 & 11: Hospital coordinators and ordinary administrators cannot confirm donations
login_as(client, 'coordinator@stjude.bloodcy.demo')
r_hosp_conf = client.post('/api/medical/donations/confirm', headers=csrf_headers(client), json={
    'donor_id': arjun_id, 'request_id': req_ids[0], 'doctor_name': 'Coord', 'donation_date': '2026-12-05'
})
logout(client)
record("10. Hospital Coordinator CANNOT Confirm Donations (403)", r_hosp_conf.status_code == 403, f"status={r_hosp_conf.status_code}")

login_as(client, 'admin@bloodcy.demo')
r_adm_conf = client.post('/api/medical/donations/confirm', headers=csrf_headers(client), json={
    'donor_id': arjun_id, 'request_id': req_ids[0], 'doctor_name': 'Admin', 'donation_date': '2026-12-05'
})
logout(client)
record("11. Ordinary Administrator CANNOT Confirm Donations (403)", r_adm_conf.status_code == 403, f"status={r_adm_conf.status_code}")

# Test 1 & 12: Medical staff confirms 1st donation -> issues FIRST_DONATION certificate
login_as(client, 'dr.kapoor@stjude.bloodcy.demo')
r_c1 = client.post('/api/medical/donations/confirm', headers=csrf_headers(client), json={
    'donor_id': arjun_id, 'request_id': req_ids[0], 'doctor_name': 'Dr. S. Kapoor (MD)', 'donation_date': '2026-12-05', 'units_donated': 1
})
d_c1 = r_c1.get_json() or {}
first_cert_id = (d_c1.get('certificate') or {}).get('certificate_id')
record("1 & 12. Medical Staff Confirms 1st Donation & Issues First-Donation Certificate",
       r_c1.status_code == 200 and d_c1.get('certificate', {}).get('issued') is True and d_c1.get('certificate', {}).get('certificate_type') == 'FIRST_DONATION',
       f"status={r_c1.status_code}, cert={first_cert_id}")

# Test 8: Repeated confirmation does not create duplicates (API 409 + engine idempotency)
r_dup = client.post('/api/medical/donations/confirm', headers=csrf_headers(client), json={
    'donor_id': arjun_id, 'request_id': req_ids[0], 'doctor_name': 'Dr. S. Kapoor (MD)', 'donation_date': '2026-12-05', 'units_donated': 1
})
with test_app.app_context():
    conn = db.get_db()
    idemp_res = issue_certificate_for_confirmation(conn, d_c1['confirmation_id'], commit=True)
    cert_cnt_1 = conn.execute("SELECT COUNT(*) FROM donation_certificates WHERE donor_id = ?", (arjun_id,)).fetchone()[0]
record("8. Repeated Confirmation Does Not Create Duplicate Certificates",
       r_dup.status_code == 409 and idemp_res.get('issued') is False and cert_cnt_1 == 1,
       f"dup_status={r_dup.status_code}, cert_cnt={cert_cnt_1}")

# Test 2, 3, 4, 5: Donations 2..50 for long_donor_id
# Confirm 1..50 via medical_staff API
issued_milestones = []
no_cert_2_to_9 = True
for idx in range(50):
    r_m = client.post('/api/medical/donations/confirm', headers=csrf_headers(client), json={
        'donor_id': long_donor_id, 'request_id': req_ids[idx], 'doctor_name': 'Dr. S. Kapoor (MD)', 'donation_date': '2026-12-05', 'units_donated': 1
    })
    cert_info = (r_m.get_json() or {}).get('certificate', {})
    n = idx + 1
    if 2 <= n <= 9 and cert_info.get('issued'):
        no_cert_2_to_9 = False
    if cert_info.get('issued') and cert_info.get('certificate_type') == 'MILESTONE':
        issued_milestones.append(cert_info.get('milestone_count'))

with test_app.app_context():
    conn = db.get_db()
    all_long_certs = conn.execute("SELECT * FROM donation_certificates WHERE donor_id = ? ORDER BY id ASC", (long_donor_id,)).fetchall()
    long_first_cert = all_long_certs[0]['certificate_id']
    long_m10_cert = [c['certificate_id'] for c in all_long_certs if c['milestone_count'] == 10][0]

record("2. Second Through Ninth Donations Issue No Additional Certificate", no_cert_2_to_9, "0 certs issued for donations 2..9")
record("3 & 4. 10th, 20th, 30th, 40th, 50th Donations Each Issue One Milestone Certificate",
       issued_milestones == [10, 20, 30, 40, 50],
       f"milestones={issued_milestones}")
record("5. Fifty Confirmed Donations Produce Exactly Six Certificates",
       len(all_long_certs) == 6,
       f"total_certs={len(all_long_certs)}")
logout(client)

# Test 9: Donors cannot access another donor's certificates
login_as(client, 'arjun.mehta@donor.bloodcy.demo')
r_other_view = client.get(f'/donor/certificates/{long_first_cert}/view')
r_other_pdf = client.get(f'/donor/certificates/{long_first_cert}/pdf')
r_own_list = client.get('/api/donor/certificates').get_json()
own_ids = {c['certificate_id'] for c in r_own_list['certificates']}
record("9. Donors Cannot Access Another Donor's Certificates (403)",
       r_other_view.status_code == 403 and r_other_pdf.status_code == 403 and long_first_cert not in own_ids,
       f"view={r_other_view.status_code}, pdf={r_other_pdf.status_code}")

# Verify Arjun's dashboard displays his certificate
dd_arjun = client.get('/donor/dashboard').get_data(as_text=True)
record("UI. Donor Dashboard Displays Earned Certificate & PDF Link",
       first_cert_id in dd_arjun and f'/donor/certificates/{first_cert_id}/pdf' in dd_arjun,
       "certificate card and PDF link rendered")
logout(client)

# Test 15 & 16: PDF downloads contain correct donor & cert info, real QR SVG, and long names don't break layout
login_as(client, 'longname.donor@demo.test', 'Password@123')
r_html_first = client.get(f'/donor/certificates/{long_first_cert}/view')
r_html_m10 = client.get(f'/donor/certificates/{long_m10_cert}/view')
r_pdf_first = client.get(f'/donor/certificates/{long_first_cert}/pdf')
r_pdf_m10 = client.get(f'/donor/certificates/{long_m10_cert}/pdf')

pdf_first_bytes = r_pdf_first.data
pdf_m10_bytes = r_pdf_m10.data
reader1 = PdfReader(io.BytesIO(pdf_first_bytes))
reader2 = PdfReader(io.BytesIO(pdf_m10_bytes))
text1 = reader1.pages[0].extract_text() or ""
text2 = reader2.pages[0].extract_text() or ""
box1 = reader1.pages[0].mediabox
is_a4_landscape = float(box1.width) > float(box1.height)

html_m10_str = r_html_m10.get_data(as_text=True)
has_real_qr = '<svg ' in html_m10_str and f'/certificates/verify/{long_m10_cert}' in html_m10_str
has_neutral_wording = 'Your contribution supports voluntary blood donation through the BLOODCY platform.' in html_m10_str
has_disclaimer = 'not a medical fitness certificate' in html_m10_str

record("15. PDF Downloads Contain Correct Donor & Certificate Information (A4 Landscape + QR)",
       r_pdf_first.status_code == 200 and r_pdf_m10.status_code == 200 and pdf_first_bytes.startswith(b'%PDF') and
       len(reader1.pages) == 1 and len(reader2.pages) == 1 and is_a4_landscape and
       long_first_cert in text1 and long_m10_cert in text2 and has_real_qr and has_neutral_wording and has_disclaimer,
       f"pages=({len(reader1.pages)},{len(reader2.pages)}), landscape={is_a4_landscape}, sizes=({len(pdf_first_bytes)},{len(pdf_m10_bytes)})")

record("16. Long Donor Names Do Not Break the PDF Layout (Single Page, Full Name Preserved)",
       len(reader1.pages) == 1 and len(reader2.pages) == 1 and
       'Krishnamurthy' in text1 and 'Krishnamurthy' in text2,
       "50-char donor name scaled cleanly on 1 A4 landscape page")
logout(client)

# Test 14: QR public verification page displays ONLY permitted public information
r_qr_pub = client.get(f'/certificates/verify/{long_m10_cert}')
qr_html = r_qr_pub.get_data(as_text=True)
no_private_leak = (
    'Krishnamurthy' not in qr_html and
    'longname.donor@demo.test' not in qr_html and
    '98765' not in qr_html and
    'Bangalore' not in qr_html and
    'Dr. S. Kapoor' not in qr_html
)
has_public_fields = (
    long_m10_cert in qr_html and
    '10-Donation Milestone Certificate' in qr_html and
    '10 Confirmed Donations' in qr_html and
    'VALID' in qr_html and
    'BLOODCY' in qr_html
)
record("14. QR Verification Displays Only Permitted Public Information",
       r_qr_pub.status_code == 200 and has_public_fields and no_private_leak,
       f"status={r_qr_pub.status_code}, public_ok={has_public_fields}, no_pii={no_private_leak}")

# Test 13: Revoked certificates cannot be presented as valid
login_as(client, 'admin@bloodcy.demo')
r_rev_missing_reason = client.post(f'/api/admin/certificates/{first_cert_id}/revoke', headers=csrf_headers(client), json={'reason': ''})
r_rev = client.post(f'/api/admin/certificates/{first_cert_id}/revoke', headers=csrf_headers(client), json={'reason': 'Issued in error during audit test'})
logout(client)

r_qr_rev = client.get(f'/certificates/verify/{first_cert_id}')
qr_rev_html = r_qr_rev.get_data(as_text=True)

login_as(client, 'arjun.mehta@donor.bloodcy.demo')
r_pdf_rev = client.get(f'/donor/certificates/{first_cert_id}/pdf')
dd_rev = client.get('/donor/dashboard').get_data(as_text=True)
logout(client)

with test_app.app_context():
    conn = db.get_db()
    rev_row = conn.execute("SELECT * FROM donation_certificates WHERE certificate_id = ?", (first_cert_id,)).fetchone()
    audit_rows = conn.execute("SELECT action FROM certificate_audit_log WHERE certificate_code = ? ORDER BY id ASC", (first_cert_id,)).fetchall()
    audit_actions = [a['action'] for a in audit_rows]

record("13. Revoked Certificates Cannot Be Presented as Valid & Audit Preserved",
       r_rev_missing_reason.status_code == 400 and r_rev.status_code == 200 and
       'REVOKED' in qr_rev_html and r_pdf_rev.status_code == 403 and
       'Unavailable for valid use' in dd_rev and
       rev_row is not None and rev_row['status'] == 'REVOKED' and
       audit_actions == ['CERTIFICATE_ISSUED', 'CERTIFICATE_REVOKED'],
       f"rev_missing={r_rev_missing_reason.status_code}, rev={r_rev.status_code}, qr_rev={'REVOKED' in qr_rev_html}, pdf_rev={r_pdf_rev.status_code}, dd_rev={'Unavailable for valid use' in dd_rev}, status={rev_row['status'] if rev_row else None}, audit={audit_actions}")

# 17. Public Dev Tunnel URL in Certificate QR & Localhost Fallback
import re as _re
import certificates as _certs
prev_public_url = os.environ.get('BLOODCY_PUBLIC_BASE_URL')
try:
    test_public_base = 'https://ffz5q7hs-5000.inc1.devtunnels.ms'
    os.environ['BLOODCY_PUBLIC_BASE_URL'] = test_public_base
    target_cert_id = long_m10_cert  # Valid fictional test certificate from isolated test DB
    expected_public_url = f"{test_public_base}/certificates/verify/{target_cert_id}"
    expected_qr_svg = _certs.generate_qr_svg(expected_public_url)
    localhost_qr_svg = _certs.generate_qr_svg(f"http://127.0.0.1:5000/certificates/verify/{target_cert_id}")

    login_as(client, 'longname.donor@demo.test', 'Password@123')
    r_view_pub = client.get(f'/donor/certificates/{target_cert_id}/view')
    view_pub_html = r_view_pub.get_data(as_text=True)
    logout(client)

    # Verify public verification route still reports VALID for this cert
    r_pub_verify = client.get(f'/certificates/verify/{target_cert_id}')
    pub_verify_html = r_pub_verify.get_data(as_text=True)

    # Verify localhost fallback when BLOODCY_PUBLIC_BASE_URL is unset/empty
    os.environ['BLOODCY_PUBLIC_BASE_URL'] = ''
    with test_app.test_request_context(base_url='http://127.0.0.1:5000'):
        fallback_url = _certs.build_verify_url(target_cert_id)

    qr_svg_matches = expected_qr_svg in view_pub_html and localhost_qr_svg not in view_pub_html
    record(
        "17. Public Dev Tunnel URL Used in Certificate QR & Localhost Fallback",
        r_view_pub.status_code == 200
        and expected_public_url in view_pub_html
        and '127.0.0.1' not in view_pub_html
        and f'/certificates/verify/{target_cert_id}' in expected_public_url
        and '/pdf' not in expected_public_url
        and qr_svg_matches
        and r_pub_verify.status_code == 200
        and 'VALID' in pub_verify_html
        and fallback_url == f'http://127.0.0.1:5000/certificates/verify/{target_cert_id}',
        f"url={expected_public_url}, qr_svg_matches={qr_svg_matches}, fallback={fallback_url}"
    )
finally:
    if prev_public_url is None:
        os.environ.pop('BLOODCY_PUBLIC_BASE_URL', None)
    else:
        os.environ['BLOODCY_PUBLIC_BASE_URL'] = prev_public_url

# 18. Revocation Short-Reason Guard & Unauthorized Restoration Blocked
login_as(client, 'admin@bloodcy.demo')
r_short_rev = client.post(
    f'/api/admin/certificates/{long_m10_cert}/revoke',
    headers=csrf_headers(client),
    json={'reason': 'yjkt'}
)
logout(client)

unauth_restore_ok = True
for u_email in ('arjun.mehta@donor.bloodcy.demo', 'coordinator@stjude.bloodcy.demo', 'dr.kapoor@stjude.bloodcy.demo'):
    login_as(client, u_email)
    ru = client.post(
        f'/api/admin/certificates/{first_cert_id}/restore',
        headers=csrf_headers(client),
        json={'reason': 'Authorized restoration check should fail for non-admin'}
    )
    if ru.status_code != 403:
        unauth_restore_ok = False
    logout(client)

record(
    "18. Short Revocation Reason Blocked (400) & Unauthorized Restoration Blocked (403)",
    r_short_rev.status_code == 400 and unauth_restore_ok,
    f"short_rev={r_short_rev.status_code}, unauth_restore_ok={unauth_restore_ok}"
)

# 19. Audited Certificate Restoration, Validation, Duplicate Prevention, PDF/QR & History Preservation
login_as(client, 'admin@bloodcy.demo')
r_rest_empty = client.post(
    f'/api/admin/certificates/{first_cert_id}/restore',
    headers=csrf_headers(client),
    json={'reason': '   '}
)
r_rest_short = client.post(
    f'/api/admin/certificates/{first_cert_id}/restore',
    headers=csrf_headers(client),
    json={'reason': 'short'}
)

# Temporarily mark underlying confirmation REVOKED in isolated test DB to verify guard
with test_app.app_context():
    conn = db.get_db()
    orig_conf_id = conn.execute("SELECT confirmation_id, issue_date FROM donation_certificates WHERE certificate_id = ?", (first_cert_id,)).fetchone()
    conn.execute("UPDATE donation_confirmations SET confirmation_status = 'REVOKED' WHERE id = ?", (orig_conf_id['confirmation_id'],))
    conn.commit()
r_rest_bad_conf = client.post(
    f'/api/admin/certificates/{first_cert_id}/restore',
    headers=csrf_headers(client),
    json={'reason': 'Attempting restore when confirmation is revoked'}
)
with test_app.app_context():
    conn = db.get_db()
    conn.execute("UPDATE donation_confirmations SET confirmation_status = 'CONFIRMED' WHERE id = ?", (orig_conf_id['confirmation_id'],))
    conn.commit()

# Valid restoration
restore_reason = 'Restoring certificate revoked accidentally during manual audit testing.'
r_rest_ok = client.post(
    f'/api/admin/certificates/{first_cert_id}/restore',
    headers=csrf_headers(client),
    json={'reason': restore_reason}
)
# Duplicate restoration must return 409
r_rest_dup = client.post(
    f'/api/admin/certificates/{first_cert_id}/restore',
    headers=csrf_headers(client),
    json={'reason': 'Duplicate restoration request should be rejected'}
)
admin_dash_html = client.get('/admin/dashboard').get_data(as_text=True)
logout(client)

# Verify donor dashboard, PDF download, and public QR verification after restoration
login_as(client, 'arjun.mehta@donor.bloodcy.demo')
r_pdf_restored = client.get(f'/donor/certificates/{first_cert_id}/pdf')
dd_restored = client.get('/donor/dashboard').get_data(as_text=True)
logout(client)

r_qr_restored = client.get(f'/certificates/verify/{first_cert_id}')
qr_restored_html = r_qr_restored.get_data(as_text=True)

with test_app.app_context():
    conn = db.get_db()
    rest_row = conn.execute("SELECT * FROM donation_certificates WHERE certificate_id = ?", (first_cert_id,)).fetchone()
    arjun_cert_cnt = conn.execute("SELECT COUNT(*) FROM donation_certificates WHERE donor_id = ?", (arjun_id,)).fetchone()[0]
    rest_audit = conn.execute("SELECT action, details FROM certificate_audit_log WHERE certificate_code = ? ORDER BY id ASC", (first_cert_id,)).fetchall()
    rest_actions = [a['action'] for a in rest_audit]

admin_modals_ok = (
    'id="revoke-cert-modal"' in admin_dash_html
    and 'id="restore-cert-modal"' in admin_dash_html
    and 'id="cert-audit-alert"' in admin_dash_html
    and 'window.prompt' not in admin_dash_html
)

record(
    "19. Audited Certificate Restoration, Guards, PDF/QR & Audit History Preserved",
    r_rest_empty.status_code == 400
    and r_rest_short.status_code == 400
    and r_rest_bad_conf.status_code == 400
    and r_rest_ok.status_code == 200
    and r_rest_dup.status_code == 409
    and rest_row['status'] == 'VALID'
    and rest_row['issue_date'] == orig_conf_id['issue_date']
    and arjun_cert_cnt == 1
    and rest_actions == ['CERTIFICATE_ISSUED', 'CERTIFICATE_REVOKED', 'CERTIFICATE_RESTORED']
    and rest_audit[-1]['details'] == restore_reason
    and r_pdf_restored.status_code == 200
    and r_pdf_restored.data.startswith(b'%PDF')
    and f'/donor/certificates/{first_cert_id}/pdf' in dd_restored
    and r_qr_restored.status_code == 200
    and 'VALID' in qr_restored_html
    and 'arjun.mehta@donor.bloodcy.demo' not in qr_restored_html
    and admin_modals_ok,
    f"empty={r_rest_empty.status_code}, short={r_rest_short.status_code}, bad_conf={r_rest_bad_conf.status_code}, ok={r_rest_ok.status_code}, dup={r_rest_dup.status_code}, pdf={r_pdf_restored.status_code}, audit={rest_actions}"
)

# Cleanup
if os.path.exists(test_db_file):
    try:
        os.remove(test_db_file)
    except Exception:
        pass

total = len(results)
passed = sum(1 for _, ok, _ in results if ok)
failed = total - passed
print(f"\nCertificate Test Summary: Total={total}, Passed={passed}, Failed={failed}")
sys.exit(1 if failed else 0)
