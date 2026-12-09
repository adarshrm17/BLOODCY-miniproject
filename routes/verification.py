"""
BLOODCY - Objective 6: Multi-Level Donor Verification Routes
Endpoints for OTP request/verification, ID document submission, administrative review,
secure document retrieval, and authorized medical confirmation.
"""
import os
from flask import Blueprint, request, jsonify, session, send_file, current_app, redirect, url_for, g
from db import get_db
from email_service import send_id_review_email
from auth import (
    login_required,
    donor_required,
    admin_required,
    hospital_required,
    medical_staff_required,
    validate_csrf_token
)
from verification import (
    request_donor_otp,
    verify_donor_otp,
    submit_donor_id_document,
    admin_review_id_document,
    assign_medical_confirmation,
    revoke_medical_confirmation,
    get_medical_level3_queue,
    submit_level3_medical_review,
    get_donor_verification_details,
    get_or_create_donor_verification,
    recalculate_donor_badge,
    mask_document_number
)

verification_bp = Blueprint('verification', __name__, url_prefix='/api')


def verify_csrf():
    """Verify CSRF token from header, json payload, or form data."""
    token = request.headers.get('X-CSRFToken')
    if not token and request.is_json:
        token = (request.get_json(silent=True) or {}).get('csrf_token')
    if not token and request.form:
        token = request.form.get('csrf_token')
    if not validate_csrf_token(token):
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or invalid).'}), 403
    return None


def get_current_donor_id(db):
    """Retrieve donor ID for the currently logged-in donor session."""
    user_id = session.get('user_id')
    if not user_id or session.get('role') != 'donor':
        return None
    d = db.execute("SELECT id FROM donors WHERE user_id = ?", (user_id,)).fetchone()
    return d['id'] if d else None


# =========================================================================
# DONOR VERIFICATION ENDPOINTS
# =========================================================================

@verification_bp.route('/donor/verification/status', methods=['GET'])
@donor_required
def get_donor_verification_status():
    """Retrieve the current logged-in donor's multi-level verification state."""
    db = get_db()
    donor_id = get_current_donor_id(db)
    if not donor_id:
        return jsonify({'success': False, 'error': 'Donor profile not found.'}), 404

    details = get_donor_verification_details(db, donor_id)
    v = details['verification']
    d = details['donor']

    return jsonify({
        'success': True,
        'donor': {
            'id': d['id'],
            'full_name': d['full_name'],
            'blood_group': d['blood_group'],
            'phone': d['phone'],
            'city': d['city'],
            'verification_level': d['verification_level']
        },
        'verification': {
            'badge': v['verification_badge'],
            'level': d['verification_level'],
            'otp_verified': bool(v['otp_verified']),
            'otp_verified_at': v['otp_verified_at'],
            'id_status': v['id_status'],
            'id_document_type': v['id_document_type'],
            'id_document_number': mask_document_number(v['id_document_number']),
            'id_submitted_at': v['id_submitted_at'],
            'id_reviewed_at': v['id_reviewed_at'],
            'id_rejection_reason': v['id_rejection_reason'],
            'declaration_verified': bool(v['declaration_verified']),
            'medically_confirmed_at': v['medically_confirmed_at'],
            'medical_reviewer_name': v['medical_reviewer_name'],
            'medical_notes': v['medical_notes']
        },
        'logs': [dict(log) for log in details['logs']]
    }), 200


@verification_bp.route('/donor/otp/request', methods=['POST'])
@donor_required
def request_otp():
    """Request a time-limited verification OTP."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err

    db = get_db()
    donor_id = get_current_donor_id(db)
    if not donor_id:
        return jsonify({'success': False, 'error': 'Donor not found.'}), 404

    res = request_donor_otp(db, donor_id)
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code


@verification_bp.route('/donor/otp/verify', methods=['POST'])
@donor_required
def verify_otp_endpoint():
    """Verify submitted 6-digit OTP code."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err

    data = request.get_json(silent=True) or {}
    otp_code = data.get('otp', '')

    db = get_db()
    donor_id = get_current_donor_id(db)
    if not donor_id:
        return jsonify({'success': False, 'error': 'Donor not found.'}), 404

    res = verify_donor_otp(db, donor_id, otp_code)
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code


@verification_bp.route('/donor/verification/id', methods=['POST'])
@donor_required
def submit_id():
    """Submit Government ID document information and optional file upload."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err

    db = get_db()
    donor_id = get_current_donor_id(db)
    if not donor_id:
        return jsonify({'success': False, 'error': 'Donor not found.'}), 404

    # Support JSON or multipart form submission
    if request.is_json:
        data = request.get_json(silent=True) or {}
        doc_type = data.get('document_type')
        doc_number = data.get('document_number')
        file_obj = None
        raw_content = None
        filename = None
    else:
        doc_type = request.form.get('document_type')
        doc_number = request.form.get('document_number')
        file_obj = request.files.get('document_file')
        raw_content = None
        filename = file_obj.filename if file_obj else None

    res = submit_donor_id_document(
        db, donor_id, doc_type, doc_number,
        file_obj=file_obj, raw_content=raw_content, filename=filename
    )
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code


@verification_bp.route('/donor/verification/document', methods=['GET'])
@donor_required
def get_own_document():
    """Secure private download of own submitted ID document."""
    db = get_db()
    donor_id = get_current_donor_id(db)
    v = db.execute("SELECT id_document_filename FROM donor_verifications WHERE donor_id = ?", (donor_id,)).fetchone()
    if not v or not v['id_document_filename']:
        return jsonify({'success': False, 'error': 'No document on file.'}), 404

    upload_dir = current_app.config.get('UPLOAD_FOLDER', os.path.join(current_app.config['BASE_DIR'], 'uploads', 'id_documents'))
    filepath = os.path.join(upload_dir, v['id_document_filename'])
    if not os.path.exists(filepath):
        # Return reference record info if mock demo
        return jsonify({'success': True, 'filename': v['id_document_filename'], 'status': 'Archived securely.'}), 200

    return send_file(filepath, as_attachment=False)


# =========================================================================
# ADMINISTRATOR REVIEW ENDPOINTS
# =========================================================================

@verification_bp.route('/admin/verification/queue', methods=['GET'])
@admin_required
def get_verification_queue():
    """Retrieve list of donors queued for ID verification or medical screening."""
    db = get_db()
    rows = db.execute("""
        SELECT d.id AS donor_id, d.full_name, d.blood_group, d.phone, d.city, d.verification_level,
               dv.otp_verified, dv.id_status, dv.id_document_type, dv.id_document_number,
               dv.id_submitted_at, dv.id_reviewed_at, dv.id_rejection_reason,
               dv.declaration_verified, dv.verification_badge,
               dv.medically_confirmed_at, dv.medical_reviewer_name, dv.medical_notes,
               rd.id AS declaration_id, rd.submitted_at AS declaration_signed_at
        FROM donors d
        LEFT JOIN donor_verifications dv ON d.id = dv.donor_id
        LEFT JOIN registration_declarations rd ON d.user_id = rd.user_id AND rd.declaration_type = 'DONOR_VOLUNTARY'
        ORDER BY 
          CASE WHEN dv.id_status = 'PENDING_REVIEW' THEN 0 ELSE 1 END ASC,
          d.created_at DESC
    """).fetchall()

    queue = []
    for r in rows:
        queue.append({
            'donor_id': r['donor_id'],
            'full_name': r['full_name'],
            'blood_group': r['blood_group'],
            'phone': r['phone'],
            'city': r['city'],
            'level': r['verification_level'],
            'otp_verified': bool(r['otp_verified']),
            'id_status': r['id_status'] or 'NOT_SUBMITTED',
            'id_document_type': r['id_document_type'],
            'id_document_number': mask_document_number(r['id_document_number']),
            'id_submitted_at': r['id_submitted_at'],
            'id_rejection_reason': r['id_rejection_reason'],
            'declaration_verified': bool(r['declaration_verified']),
            'badge': r['verification_badge'] or 'UNVERIFIED',
            'verification_badge': r['verification_badge'] or 'UNVERIFIED',
            'medically_confirmed': bool(r['medically_confirmed_at']),
            'medical_reviewer_name': r['medical_reviewer_name']
        })

    return jsonify({'success': True, 'count': len(queue), 'queue': queue}), 200


@verification_bp.route('/admin/verification/donor/<int:donor_id>', methods=['GET'])
@admin_required
def get_donor_detail_for_admin(donor_id):
    """Admin inspects specific donor verification profile, declaration, and audit log."""
    db = get_db()
    details = get_donor_verification_details(db, donor_id)
    if not details['donor']:
        return jsonify({'success': False, 'error': 'Donor not found.'}), 404

    d = details['donor']
    v = details['verification']
    decl = details['declaration']

    return jsonify({
        'success': True,
        'donor': {
            'id': d['id'],
            'full_name': d['full_name'],
            'blood_group': d['blood_group'],
            'phone': d['phone'],
            'city': d['city'],
            'registration_status': d['registration_status'],
            'verification_level': d['verification_level']
        },
        'verification': {
            'badge': v['verification_badge'],
            'level': d['verification_level'],
            'otp_verified': bool(v['otp_verified']),
            'otp_verified_at': v['otp_verified_at'],
            'id_status': v['id_status'],
            'id_document_type': v['id_document_type'],
            'id_document_number': mask_document_number(v['id_document_number']),
            'id_document_filename': v['id_document_filename'],
            'id_submitted_at': v['id_submitted_at'],
            'id_reviewed_at': v['id_reviewed_at'],
            'id_rejection_reason': v['id_rejection_reason'],
            'declaration_verified': bool(v['declaration_verified']),
            'medically_confirmed_at': v['medically_confirmed_at'],
            'medical_reviewer_name': v['medical_reviewer_name'],
            'medical_notes': v['medical_notes']
        },
        'declaration': {
            'signed': decl is not None,
            'version': decl['declaration_version'] if decl else None,
            'text': decl['declaration_text'] if decl else None,
            'signer_name': decl['signer_name'] if decl else None,
            'submitted_at': decl['submitted_at'] if decl else None
        } if decl else None,
        'logs': [dict(log) for log in details['logs']]
    }), 200


@verification_bp.route('/admin/verification/id/<int:donor_id>/review', methods=['POST'])
@admin_required
def review_donor_id(donor_id):
    """Admin approves or rejects a submitted government ID."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err

    data = request.get_json(silent=True) or {}
    action = data.get('action')
    notes = data.get('notes')

    db = get_db()
    admin_id = session.get('user_id')

    res = admin_review_id_document(db, donor_id, admin_id, action, notes=notes)
    if res.get('success'):
        email_res = send_id_review_email(
            db,
            donor_id,
            admin_id,
            action,
            rejection_reason=notes if (action or '').strip().upper() == 'REJECT' else None,
        )
        res['email_notification'] = email_res
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code


@verification_bp.route('/admin/verification/document/<int:donor_id>', methods=['GET'])
@login_required
def admin_get_document(donor_id):
    """
    Authorized private retrieval of uploaded ID document:
    Allowed for: System Admin, Authorized Hospital Medical Staff, or the Donor themselves.
    Blocked for: Anonymous or unauthorized third-party donors.
    """
    role = session.get('role')
    user_id = session.get('user_id')
    db = get_db()

    # Ownership and role access check
    if role == 'donor':
        own_donor = db.execute("SELECT id FROM donors WHERE user_id = ?", (user_id,)).fetchone()
        if not own_donor or own_donor['id'] != donor_id:
            return jsonify({'success': False, 'error': 'Access denied: Cannot view another donor\'s ID document.'}), 403
    elif role == 'medical_staff':
        if not getattr(g, 'hospital', None):
            return jsonify({'success': False, 'error': 'Access denied: Medical staff account is not assigned to a hospital.'}), 403
        hosp_id = g.hospital['id']
        linked = db.execute(
            """SELECT 1
               FROM donor_responses dr
               JOIN blood_requests br ON br.id = dr.request_id
               WHERE dr.donor_id = ? AND br.hospital_id = ?
               UNION ALL
               SELECT 1
               FROM donation_confirmations dc
               JOIN blood_requests br2 ON br2.id = dc.request_id
               WHERE dc.donor_id = ? AND br2.hospital_id = ?
               UNION ALL
               SELECT 1
               FROM donor_verifications dv
               WHERE dv.donor_id = ? AND dv.medical_hospital_id = ?
               LIMIT 1""",
            (donor_id, hosp_id, donor_id, hosp_id, donor_id, hosp_id)
        ).fetchone()
        if not linked:
            return jsonify({
                'success': False,
                'error': 'Access denied: You can only access ID documents for donors associated with your hospital.'
            }), 403
    elif role != 'admin':
        return jsonify({'success': False, 'error': 'Access denied: Authorized administrator or medical staff credentials required.'}), 403

    v = db.execute("SELECT id_document_filename FROM donor_verifications WHERE donor_id = ?", (donor_id,)).fetchone()
    if not v or not v['id_document_filename']:
        return jsonify({'success': False, 'error': 'No document found for this donor.'}), 404

    upload_dir = current_app.config.get('UPLOAD_FOLDER', os.path.join(current_app.config['BASE_DIR'], 'uploads', 'id_documents'))
    filepath = os.path.join(upload_dir, v['id_document_filename'])
    if not os.path.exists(filepath):
        return jsonify({'success': True, 'filename': v['id_document_filename'], 'status': 'Archived in secure vault.'}), 200

    return send_file(filepath, as_attachment=False)


# =========================================================================
# MEDICAL STAFF CONFIRMATION ENDPOINTS (CLINICAL SAFEGUARDS)
# =========================================================================

@verification_bp.route('/medical/verification/confirm/<int:donor_id>', methods=['POST'])
@medical_staff_required
def medical_confirm_endpoint(donor_id):
    """
    Assign Level 3 Medically Confirmed status.
    Strict Policy: Ordinary admins and hospital coordinators are rejected (HTTP 403). Only separately authorized medical staff permitted.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err

    reviewer_role = session.get('role')
    reviewer_user_id = session.get('user_id')

    data = request.get_json(silent=True) or {}
    doctor_name = data.get('doctor_name')
    notes = data.get('notes')

    db = get_db()
    res = assign_medical_confirmation(
        db, donor_id, reviewer_user_id, reviewer_role, doctor_name=doctor_name, notes=notes
    )
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code


@verification_bp.route('/medical/verification/revoke/<int:donor_id>', methods=['POST'])
@medical_staff_required
def medical_revoke_endpoint(donor_id):
    """
    Revoke Level 3 Medical Confirmation.
    Strict Policy: Only separately authorized medical staff permitted.
    """
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err

    reviewer_role = session.get('role')
    reviewer_user_id = session.get('user_id')
    data = request.get_json(silent=True) or {}
    notes = data.get('notes')

    db = get_db()
    res = revoke_medical_confirmation(db, donor_id, reviewer_user_id, reviewer_role, notes=notes)
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code


@verification_bp.route('/medical/verification/queue', methods=['GET'])
@medical_staff_required
def medical_level3_queue_endpoint():
    """Retrieve Level 3 Clinical Verification Queue for authorized medical staff."""
    if not g.hospital:
        return jsonify({
            'success': False,
            'error': 'Access denied: Medical staff account is not assigned to a hospital.'
        }), 403
    db = get_db()
    queue = get_medical_level3_queue(db, hospital_id=g.hospital['id'])
    return jsonify({'success': True, 'count': len(queue), 'queue': queue}), 200


@verification_bp.route('/medical/verification/<int:donor_id>/review', methods=['POST'])
@medical_staff_required
def medical_level3_review_endpoint(donor_id):
    """Authorized medical staff records Approve / Reject / Further Review for Level 3 clinical verification."""
    csrf_err = verify_csrf()
    if csrf_err:
        return csrf_err

    if not g.hospital:
        return jsonify({
            'success': False,
            'error': 'Access denied: Medical staff account is not assigned to a hospital.'
        }), 403

    data = request.get_json(silent=True) or {}
    decision = data.get('decision')
    doctor_name = data.get('doctor_name')
    reason = data.get('reason') or data.get('notes')

    db = get_db()
    res = submit_level3_medical_review(
        db,
        donor_id=donor_id,
        reviewer_user_id=session.get('user_id'),
        reviewer_role=session.get('role'),
        hospital_id=g.hospital['id'],
        decision=decision,
        doctor_name=doctor_name,
        reason=reason,
    )
    status_code = res.get('status', 200 if res.get('success') else 400)
    return jsonify(res), status_code
