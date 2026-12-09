"""
BLOODCY - Donation Completion Certificate Routes
Handles:
- Public QR verification page (/certificates/verify/<cert_code>)
- Donor certificate HTML preview & PDF download (/donor/certificates/<cert_code>/view, /pdf)
- Donor certificates API (/api/donor/certificates)
- Administrator certificate audit & revocation API (/api/admin/certificates, /revoke)
"""

from flask import Blueprint, Response, jsonify, render_template, request, session
from auth import admin_required, donor_required, validate_csrf_token
from certificates import (
    build_verify_url,
    get_all_certificates,
    get_certificate_by_code,
    get_donor_certificates,
    render_certificate_html,
    render_certificate_pdf,
    restore_certificate,
    revoke_certificate,
)
from db import get_db

certificates_bp = Blueprint('certificates', __name__)


def _verify_csrf():
    token = request.headers.get('X-CSRFToken')
    if not token and request.is_json:
        token = (request.get_json(silent=True) or {}).get('csrf_token')
    if not token and request.form:
        token = request.form.get('csrf_token')
    if not validate_csrf_token(token):
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or invalid).', 'status': 403}), 403
    return None


@certificates_bp.route('/certificates/verify/<cert_code>', methods=['GET'])
def verify_certificate_public(cert_code):
    """
    Public QR verification endpoint.
    Displays ONLY limited public fields:
    Certificate ID, Certificate Type, Issue Date, Milestone Count (if applicable),
    VALID/REVOKED status, and BLOODCY platform identification.
    Never exposes private donor information.
    """
    db = get_db()
    cert = get_certificate_by_code(db, cert_code)
    if not cert:
        return render_template('certificates/verify_certificate.html', cert=None), 404

    public_cert = {
        'certificate_id': cert['certificate_id'],
        'certificate_type': cert['certificate_type'],
        'certificate_title': cert['certificate_title'],
        'milestone_count': cert['milestone_count'],
        'issue_date': cert['issue_date'],
        'status': cert['status'],
    }
    return render_template('certificates/verify_certificate.html', cert=public_cert), 200


@certificates_bp.route('/donor/certificates/<cert_code>/view', methods=['GET'])
@donor_required
def donor_view_certificate(cert_code):
    """Donor previews their own issued certificate HTML (ownership strictly enforced)."""
    db = get_db()
    donor = db.execute("SELECT id FROM donors WHERE user_id = ?", (session['user_id'],)).fetchone()
    if not donor:
        return jsonify({'success': False, 'error': 'Donor profile not found.'}), 404

    cert = get_certificate_by_code(db, cert_code)
    if not cert:
        return jsonify({'success': False, 'error': 'Certificate not found.'}), 404

    if cert['donor_id'] != donor['id']:
        return jsonify({'success': False, 'error': 'Forbidden: You can only view your own certificates.'}), 403

    html = render_certificate_html(cert, verify_url=build_verify_url(cert['certificate_id']))
    return html, 200


@certificates_bp.route('/donor/certificates/<cert_code>/pdf', methods=['GET'])
@donor_required
def donor_download_certificate_pdf(cert_code):
    """Donor downloads their valid issued certificate as an A4 landscape PDF."""
    db = get_db()
    donor = db.execute("SELECT id FROM donors WHERE user_id = ?", (session['user_id'],)).fetchone()
    if not donor:
        return jsonify({'success': False, 'error': 'Donor profile not found.'}), 404

    cert = get_certificate_by_code(db, cert_code)
    if not cert:
        return jsonify({'success': False, 'error': 'Certificate not found.'}), 404

    if cert['donor_id'] != donor['id']:
        return jsonify({'success': False, 'error': 'Forbidden: You cannot download another donor\'s certificate.'}), 403

    if cert['status'] == 'REVOKED':
        return jsonify({
            'success': False,
            'error': 'This certificate has been revoked and is unavailable for valid use.'
        }), 403

    html = render_certificate_html(cert, verify_url=build_verify_url(cert['certificate_id']))
    pdf_bytes = render_certificate_pdf(html)
    filename = f"BLOODCY_Certificate_{cert['certificate_id']}.pdf"
    return Response(
        pdf_bytes,
        mimetype='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'}
    )


@certificates_bp.route('/api/donor/certificates', methods=['GET'])
@donor_required
def api_donor_certificates():
    """Return all certificates belonging to the authenticated donor."""
    db = get_db()
    donor = db.execute("SELECT id FROM donors WHERE user_id = ?", (session['user_id'],)).fetchone()
    if not donor:
        return jsonify({'success': False, 'error': 'Donor profile not found.'}), 404

    certs = get_donor_certificates(db, donor['id'])
    return jsonify({'success': True, 'count': len(certs), 'certificates': certs}), 200


@certificates_bp.route('/api/admin/certificates', methods=['GET'])
@admin_required
def api_admin_list_certificates():
    """Administrator audit list of all issued/revoked certificates."""
    db = get_db()
    certs = get_all_certificates(db, limit=100)
    return jsonify({'success': True, 'count': len(certs), 'certificates': certs}), 200


@certificates_bp.route('/api/admin/certificates/<cert_code>/revoke', methods=['POST'])
@admin_required
def api_admin_revoke_certificate(cert_code):
    """Administrator revokes an erroneous certificate with mandatory reason."""
    csrf_err = _verify_csrf()
    if csrf_err:
        return csrf_err

    db = get_db()
    data = request.get_json(silent=True) or request.form.to_dict()
    reason = (data.get('reason') or data.get('notes') or '').strip()

    res = revoke_certificate(
        db,
        cert_code,
        actor_user_id=session['user_id'],
        actor_role=session.get('role', ''),
        reason=reason,
    )
    status_code = 200 if res.get('success') else res.get('status', 400)
    return jsonify(res), status_code


@certificates_bp.route('/api/admin/certificates/<cert_code>/restore', methods=['POST'])
@admin_required
def api_admin_restore_certificate(cert_code):
    """Administrator restores an erroneously revoked certificate with mandatory reason."""
    csrf_err = _verify_csrf()
    if csrf_err:
        return csrf_err

    db = get_db()
    data = request.get_json(silent=True) or request.form.to_dict()
    reason = (data.get('reason') or data.get('notes') or '').strip()

    res = restore_certificate(
        db,
        cert_code,
        actor_user_id=session['user_id'],
        actor_role=session.get('role', ''),
        reason=reason,
    )
    status_code = 200 if res.get('success') else res.get('status', 400)
    return jsonify(res), status_code
