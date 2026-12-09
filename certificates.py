"""
BLOODCY - Donation Completion Certificate Engine
Handles certificate eligibility policy, unique ID generation, QR SVG generation,
HTML/PDF A4 landscape rendering, donor queries, and admin revocation audit.

Certificate Policy:
- First Donation Completion Certificate: issued once on the donor's 1st confirmed donation.
- Donation Milestone Certificate: issued only at 10, 20, 30, 40, and 50 confirmed donations.
- Only authorized medical_staff donation confirmations can trigger issuance.
"""

import io
import os
import re
import secrets
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timezone

import qrcode
import qrcode.image.svg
from flask import current_app, has_app_context, render_template, url_for

MILESTONE_COUNTS = {10, 20, 30, 40, 50}
VALID_CERT_STATUSES = {'VALID', 'REVOKED'}

_BROWSER_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def _generate_cert_code():
    year = datetime.now(timezone.utc).year
    token = secrets.token_hex(5).upper()
    return f"CERT-{year}-{token}"


def _unique_cert_code(db, max_tries=20):
    for _ in range(max_tries):
        code = _generate_cert_code()
        exists = db.execute(
            "SELECT 1 FROM donation_certificates WHERE certificate_id = ?", (code,)
        ).fetchone()
        if not exists:
            return code
    raise RuntimeError("Could not generate a unique certificate ID.")


def format_donor_code(donor_id):
    return f"DNR-{int(donor_id):04d}"


def issue_certificate_for_confirmation(db, confirmation_id, commit=False):
    """
    Evaluate whether a confirmed donation qualifies for a certificate and issue it idempotently.
    Never issues duplicate certificates for the same confirmation or milestone.
    """
    conf = db.execute(
        """SELECT dc.*, br.blood_group, h.hospital_name
           FROM donation_confirmations dc
           JOIN blood_requests br ON dc.request_id = br.id
           JOIN hospitals h ON br.hospital_id = h.id
           WHERE dc.id = ?""",
        (confirmation_id,)
    ).fetchone()

    if not conf:
        return {'issued': False, 'error': 'Donation confirmation not found.'}

    if conf['confirmation_status'] != 'CONFIRMED':
        return {'issued': False, 'message': 'Confirmation is not in CONFIRMED status; no certificate issued.'}

    donor_id = conf['donor_id']

    # Idempotency: if this confirmation already issued a certificate, return it without duplicating
    existing_for_conf = db.execute(
        "SELECT * FROM donation_certificates WHERE confirmation_id = ?",
        (confirmation_id,)
    ).fetchone()
    if existing_for_conf:
        return {
            'issued': False,
            'already_issued': True,
            'certificate_id': existing_for_conf['certificate_id'],
            'certificate_type': existing_for_conf['certificate_type'],
            'milestone_count': existing_for_conf['milestone_count'],
            'message': f"Certificate {existing_for_conf['certificate_id']} already issued for this confirmation."
        }

    confirmed_count = db.execute(
        "SELECT COUNT(*) AS cnt FROM donation_confirmations WHERE donor_id = ? AND confirmation_status = 'CONFIRMED'",
        (donor_id,)
    ).fetchone()['cnt']

    if confirmed_count == 1:
        existing_first = db.execute(
            "SELECT * FROM donation_certificates WHERE donor_id = ? AND certificate_type = 'FIRST_DONATION' AND status = 'VALID'",
            (donor_id,)
        ).fetchone()
        if existing_first:
            return {
                'issued': False,
                'already_issued': True,
                'confirmed_count': confirmed_count,
                'certificate_id': existing_first['certificate_id'],
                'message': 'First donation certificate already exists for this donor.'
            }
        cert_type = 'FIRST_DONATION'
        milestone_count = None
    elif confirmed_count in MILESTONE_COUNTS:
        existing_ms = db.execute(
            """SELECT * FROM donation_certificates
               WHERE donor_id = ? AND certificate_type = 'MILESTONE' AND milestone_count = ? AND status = 'VALID'""",
            (donor_id, confirmed_count)
        ).fetchone()
        if existing_ms:
            return {
                'issued': False,
                'already_issued': True,
                'confirmed_count': confirmed_count,
                'certificate_id': existing_ms['certificate_id'],
                'message': f"Milestone {confirmed_count} certificate already exists for this donor."
            }
        cert_type = 'MILESTONE'
        milestone_count = confirmed_count
    else:
        return {
            'issued': False,
            'confirmed_count': confirmed_count,
            'message': (
                f"Confirmed donation #{confirmed_count} recorded. "
                "No certificate issued (certificates are issued at 1st, 10th, 20th, 30th, 40th, and 50th confirmed donations)."
            )
        }

    cert_code = _unique_cert_code(db)
    issue_date = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    hospital_name = conf['hospital_name']
    blood_bank_name = f"{hospital_name} Blood Desk"

    try:
        db.execute(
            """INSERT INTO donation_certificates
               (certificate_id, donor_id, certificate_type, milestone_count, confirmation_id,
                confirmation_ref, issued_by_user_id, issued_by_name, hospital_name,
                blood_bank_name, donation_date, issue_date, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'VALID')""",
            (
                cert_code, donor_id, cert_type, milestone_count, confirmation_id,
                conf['confirmation_ref'], conf['confirmed_by_user_id'], conf['doctor_name'],
                hospital_name, blood_bank_name, conf['donation_date'], issue_date
            )
        )
        cert_pk = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

        label = "First Donation Completion Certificate" if cert_type == 'FIRST_DONATION' else f"{milestone_count}-Donation Milestone Certificate"
        db.execute(
            """INSERT INTO certificate_audit_log
               (certificate_id_fk, certificate_code, actor_user_id, actor_role, action, details)
               VALUES (?, ?, ?, 'medical_staff', 'CERTIFICATE_ISSUED', ?)""",
            (cert_pk, cert_code, conf['confirmed_by_user_id'],
             f"Issued {label} upon confirmation {conf['confirmation_ref']} (#{confirmed_count}).")
        )

        if commit:
            db.commit()

        from notifications import notify_donor
        notify_donor(
            db,
            donor_id=donor_id,
            event_type='CERTIFICATE_ISSUED',
            category='CERTIFICATES',
            title='Donation Certificate Issued',
            message=f'Your {label} ({cert_code}) has been issued and is ready to view or download.',
            priority='IMPORTANT',
            related_entity_type='certificate',
            related_entity_id=cert_pk,
            navigation_target='/donor-dashboard.html#certificates',
            deduplication_key=f'donor_cert_issued_{cert_pk}',
            actor_user_id=conf['confirmed_by_user_id'],
            commit=commit,
        )

        return {
            'issued': True,
            'certificate_id': cert_code,
            'certificate_type': cert_type,
            'milestone_count': milestone_count,
            'confirmed_count': confirmed_count,
            'issue_date': issue_date,
            'message': f"{label} ({cert_code}) issued automatically."
        }
    except sqlite3.IntegrityError:
        # Concurrency / retry safety net
        existing = db.execute(
            "SELECT * FROM donation_certificates WHERE confirmation_id = ?", (confirmation_id,)
        ).fetchone()
        return {
            'issued': False,
            'already_issued': True,
            'confirmed_count': confirmed_count,
            'certificate_id': existing['certificate_id'] if existing else None,
            'message': 'Certificate already issued (duplicate prevented).'
        }


def _enrich_cert_row(row):
    if not row:
        return None
    d = dict(row)
    d['donor_code'] = format_donor_code(d['donor_id'])
    if d['certificate_type'] == 'FIRST_DONATION':
        d['certificate_title'] = 'First Donation Completion Certificate'
    else:
        d['certificate_title'] = f"{d['milestone_count']}-Donation Milestone Certificate"
    if d.get('created_at') is not None:
        d['created_at'] = str(d['created_at'])
    if d.get('revoked_at') is not None:
        d['revoked_at'] = str(d['revoked_at'])
    return d


def get_donor_certificates(db, donor_id):
    rows = db.execute(
        """SELECT dc.*, d.full_name AS donor_name
           FROM donation_certificates dc
           JOIN donors d ON dc.donor_id = d.id
           WHERE dc.donor_id = ?
           ORDER BY dc.created_at DESC, dc.id DESC""",
        (donor_id,)
    ).fetchall()
    return [_enrich_cert_row(r) for r in rows]


def get_certificate_by_code(db, cert_code):
    row = db.execute(
        """SELECT dc.*, d.full_name AS donor_name
           FROM donation_certificates dc
           JOIN donors d ON dc.donor_id = d.id
           WHERE dc.certificate_id = ?""",
        ((cert_code or '').strip(),)
    ).fetchone()
    return _enrich_cert_row(row)


def get_all_certificates(db, limit=100):
    rows = db.execute(
        """SELECT dc.*, d.full_name AS donor_name
           FROM donation_certificates dc
           JOIN donors d ON dc.donor_id = d.id
           ORDER BY dc.created_at DESC, dc.id DESC
           LIMIT ?""",
        (limit,)
    ).fetchall()
    return [_enrich_cert_row(r) for r in rows]


def _non_whitespace_len(text):
    return len(re.sub(r'\s+', '', text or ''))


def revoke_certificate(db, cert_code, actor_user_id, actor_role, reason):
    """Administrator revokes an erroneous certificate with mandatory reason and audit trail."""
    if actor_role != 'admin':
        return {'success': False, 'error': 'Only authorized administrators can revoke certificates.', 'status': 403}

    clean_reason = (reason or '').strip()
    if not clean_reason:
        return {'success': False, 'error': 'A revocation reason is mandatory.', 'status': 400}
    if _non_whitespace_len(clean_reason) < 10:
        return {'success': False, 'error': 'Revocation reason must contain at least 10 non-whitespace characters.', 'status': 400}

    cert = db.execute(
        "SELECT * FROM donation_certificates WHERE certificate_id = ?",
        ((cert_code or '').strip(),)
    ).fetchone()
    if not cert:
        return {'success': False, 'error': 'Certificate not found.', 'status': 404}

    if cert['status'] == 'REVOKED':
        return {'success': False, 'error': 'Certificate is already revoked.', 'status': 400}

    now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    try:
        db.execute(
            """UPDATE donation_certificates
               SET status = 'REVOKED', revoked_by_user_id = ?, revoked_at = ?, revoke_reason = ?
               WHERE id = ?""",
            (actor_user_id, now_str, clean_reason, cert['id'])
        )
        db.execute(
            """INSERT INTO certificate_audit_log
               (certificate_id_fk, certificate_code, actor_user_id, actor_role, action, details)
               VALUES (?, ?, ?, 'admin', 'CERTIFICATE_REVOKED', ?)""",
            (cert['id'], cert['certificate_id'], actor_user_id, clean_reason)
        )
        db.commit()
        from notifications import notify_donor, notify_admins
        notify_donor(
            db,
            donor_id=cert['donor_id'],
            event_type='CERTIFICATE_REVOKED',
            category='CERTIFICATES',
            title='Donation Certificate Revoked',
            message=f'Certificate {cert["certificate_id"]} has been revoked by an administrator.',
            priority='URGENT',
            related_entity_type='certificate',
            related_entity_id=cert['id'],
            navigation_target='/donor-dashboard.html#certificates',
            deduplication_key=f'donor_cert_revoked_{cert["id"]}',
            actor_user_id=actor_user_id,
            commit=True,
        )
        notify_admins(
            db,
            event_type='CERTIFICATE_REVOKED',
            category='CERTIFICATES',
            title=f'Certificate {cert["certificate_id"]} Revoked',
            message=f'Certificate {cert["certificate_id"]} was revoked and recorded in the certificate audit log.',
            priority='IMPORTANT',
            related_entity_type='certificate',
            related_entity_id=cert['id'],
            navigation_target='/administrator-dashboard.html',
            deduplication_key=f'admin_cert_revoked_{cert["id"]}',
            actor_user_id=actor_user_id,
            commit=True,
        )
        return {
            'success': True,
            'message': f"Certificate {cert['certificate_id']} has been revoked.",
            'certificate_id': cert['certificate_id'],
            'status': 'REVOKED'
        }
    except Exception as e:
        db.rollback()
        return {'success': False, 'error': f"Database error: {str(e)}", 'status': 500}


def restore_certificate(db, cert_code, actor_user_id, actor_role, reason):
    """
    Administrator restores an erroneously revoked certificate back to VALID after verifying
    the underlying donation confirmation is still CONFIRMED and no duplicate VALID certificate exists.
    Preserves all prior CERTIFICATE_ISSUED and CERTIFICATE_REVOKED audit entries and logs CERTIFICATE_RESTORED.
    """
    if actor_role != 'admin':
        return {'success': False, 'error': 'Only authorized administrators can restore certificates.', 'status': 403}

    clean_reason = (reason or '').strip()
    if not clean_reason:
        return {'success': False, 'error': 'A restoration reason is mandatory.', 'status': 400}
    if _non_whitespace_len(clean_reason) < 10:
        return {'success': False, 'error': 'Restoration reason must contain at least 10 non-whitespace characters.', 'status': 400}

    cert = db.execute(
        "SELECT * FROM donation_certificates WHERE certificate_id = ?",
        ((cert_code or '').strip(),)
    ).fetchone()
    if not cert:
        return {'success': False, 'error': 'Certificate not found.', 'status': 404}

    if cert['status'] == 'VALID':
        return {'success': False, 'error': 'Certificate is already active (VALID).', 'status': 409}

    if cert['status'] != 'REVOKED':
        return {'success': False, 'error': 'Only revoked certificates can be restored.', 'status': 400}

    conf = db.execute(
        """SELECT id, donor_id, confirmation_status, revoked_at
           FROM donation_confirmations
           WHERE id = ?""",
        (cert['confirmation_id'],)
    ).fetchone()
    if not conf or conf['donor_id'] != cert['donor_id']:
        return {'success': False, 'error': 'Underlying donation confirmation is missing or does not match this donor.', 'status': 400}
    if conf['confirmation_status'] != 'CONFIRMED' or conf['revoked_at'] is not None:
        return {'success': False, 'error': 'Cannot restore certificate: underlying donation confirmation is not CONFIRMED.', 'status': 400}

    if cert['certificate_type'] == 'FIRST_DONATION':
        dup = db.execute(
            """SELECT id FROM donation_certificates
               WHERE donor_id = ? AND certificate_type = 'FIRST_DONATION' AND status = 'VALID' AND id != ?""",
            (cert['donor_id'], cert['id'])
        ).fetchone()
    else:
        dup = db.execute(
            """SELECT id FROM donation_certificates
               WHERE donor_id = ? AND certificate_type = 'MILESTONE' AND milestone_count = ? AND status = 'VALID' AND id != ?""",
            (cert['donor_id'], cert['milestone_count'], cert['id'])
        ).fetchone()

    if dup:
        return {'success': False, 'error': 'An active certificate for this donation milestone already exists.', 'status': 409}

    try:
        db.execute(
            """UPDATE donation_certificates
               SET status = 'VALID', revoked_by_user_id = NULL, revoked_at = NULL, revoke_reason = NULL
               WHERE id = ?""",
            (cert['id'],)
        )
        db.execute(
            """INSERT INTO certificate_audit_log
               (certificate_id_fk, certificate_code, actor_user_id, actor_role, action, details)
               VALUES (?, ?, ?, 'admin', 'CERTIFICATE_RESTORED', ?)""",
            (cert['id'], cert['certificate_id'], actor_user_id, clean_reason)
        )
        db.commit()
        from notifications import notify_donor, notify_admins
        notify_donor(
            db,
            donor_id=cert['donor_id'],
            event_type='CERTIFICATE_RESTORED',
            category='CERTIFICATES',
            title='Donation Certificate Restored',
            message=f'Certificate {cert["certificate_id"]} has been restored and is valid again for download.',
            priority='IMPORTANT',
            related_entity_type='certificate',
            related_entity_id=cert['id'],
            navigation_target='/donor-dashboard.html#certificates',
            deduplication_key=f'donor_cert_restored_{cert["id"]}',
            actor_user_id=actor_user_id,
            commit=True,
        )
        notify_admins(
            db,
            event_type='CERTIFICATE_RESTORED',
            category='CERTIFICATES',
            title=f'Certificate {cert["certificate_id"]} Restored',
            message=f'Certificate {cert["certificate_id"]} was restored to VALID status.',
            priority='NORMAL',
            related_entity_type='certificate',
            related_entity_id=cert['id'],
            navigation_target='/administrator-dashboard.html',
            deduplication_key=f'admin_cert_restored_{cert["id"]}',
            actor_user_id=actor_user_id,
            commit=True,
        )
        return {
            'success': True,
            'message': f"Certificate {cert['certificate_id']} has been restored to VALID.",
            'certificate_id': cert['certificate_id'],
            'status': 'VALID'
        }
    except Exception as e:
        db.rollback()
        return {'success': False, 'error': f"Database error: {str(e)}", 'status': 500}


def generate_qr_svg(verify_url):
    """Generate a real, scannable inline SVG QR code for the verification URL."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=1,
    )
    qr.add_data(verify_url)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    svg_text = buf.getvalue().decode('utf-8')
    # Ensure SVG scales cleanly inside the certificate QR container box
    svg_text = re.sub(r'<\?xml[^>]+\?>\s*', '', svg_text)
    svg_text = re.sub(r'\s(width|height)="[^"]+"', '', svg_text)
    svg_text = svg_text.replace('<svg ', '<svg style="width:100%;height:100%;display:block;" ', 1)
    return svg_text


def _compute_name_font_mm(donor_name, cert_type):
    """Scale long donor names smoothly so they never overflow or break the certificate layout."""
    length = len((donor_name or '').strip())
    if cert_type == 'FIRST_DONATION':
        if length <= 24:
            return '11mm'
        if length <= 34:
            return '8.5mm'
        if length <= 46:
            return '6.8mm'
        return '5.5mm'
    else:
        # Milestone template uses script/display font in a 150mm x 22mm box
        if length <= 20:
            return '15mm'
        if length <= 30:
            return '11mm'
        if length <= 42:
            return '8.5mm'
        return '6.8mm'


def get_public_base_url():
    """Return configured BLOODCY_PUBLIC_BASE_URL (without trailing slash), or '' for local fallback."""
    if 'BLOODCY_PUBLIC_BASE_URL' in os.environ:
        return (os.environ.get('BLOODCY_PUBLIC_BASE_URL') or '').strip().rstrip('/')
    if has_app_context():
        return (current_app.config.get('PUBLIC_BASE_URL') or '').strip().rstrip('/')
    return ''


def build_verify_url(cert_code):
    """Build the public verification URL for certificate QR codes (never points to PDF download)."""
    base_url = get_public_base_url()
    try:
        rel_path = url_for('certificates.verify_certificate_public', cert_code=cert_code)
    except RuntimeError:
        rel_path = f"/certificates/verify/{cert_code}"
    if base_url:
        return f"{base_url}{rel_path}"
    try:
        return url_for('certificates.verify_certificate_public', cert_code=cert_code, _external=True)
    except RuntimeError:
        return f"http://127.0.0.1:5000{rel_path}"


def render_certificate_html(cert, verify_url=None):
    """Render the supplied A4 landscape HTML template with Jinja2 variables and real QR SVG."""
    if verify_url is None:
        verify_url = build_verify_url(cert['certificate_id'])
    qr_svg = generate_qr_svg(verify_url)
    name_font_mm = _compute_name_font_mm(cert.get('donor_name', ''), cert['certificate_type'])

    template_name = (
        'certificates/first_donation_certificate.html'
        if cert['certificate_type'] == 'FIRST_DONATION'
        else 'certificates/milestone_certificate.html'
    )
    return render_template(
        template_name,
        cert=cert,
        qr_svg=qr_svg,
        name_font_mm=name_font_mm,
        verify_url=verify_url,
    )


def _find_headless_browser():
    for path in _BROWSER_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def render_certificate_pdf(html_content):
    """
    Render the A4 landscape certificate HTML to PDF bytes using headless Chromium (Chrome/Edge),
    preserving exact A4 landscape dimensions, SVG waves/ornaments, colors, and embedded QR code.
    """
    browser = _find_headless_browser()
    if not browser:
        raise RuntimeError("No headless Chromium browser (Chrome or Edge) found for PDF export.")

    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = os.path.join(tmpdir, 'certificate.html')
        pdf_path = os.path.join(tmpdir, 'certificate.pdf')
        with open(html_path, 'w', encoding='utf-8') as f:
            f.write(html_content)

        cmd = [
            browser,
            '--headless=new',
            '--disable-gpu',
            '--no-sandbox',
            '--no-pdf-header-footer',
            f'--print-to-pdf={pdf_path}',
            html_path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0 or not os.path.exists(pdf_path):
            raise RuntimeError(f"PDF rendering failed (rc={res.returncode}): {res.stderr}")

        with open(pdf_path, 'rb') as pf:
            return pf.read()
