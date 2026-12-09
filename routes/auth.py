import json
import re
from flask import Blueprint, request, jsonify, session, redirect, url_for, g
from werkzeug.security import generate_password_hash, check_password_hash
from db import get_db
from notifications import notify_admins, notify_hospital_coordinators
from auth import (
    EMAIL_REGEX,
    VALID_BLOOD_GROUPS,
    DONOR_DECLARATION_VERSION,
    DONOR_DECLARATION_TEXT,
    HOSPITAL_DECLARATION_VERSION,
    HOSPITAL_DECLARATION_TEXT,
    validate_indian_phone,
    validate_signature_data,
    get_csrf_token,
    validate_csrf_token,
    login_required,
    hospital_required,
    admin_required
)

auth_bp = Blueprint('auth', __name__)
_FAILED_LOGIN_COUNTS = {}

def verify_csrf():
    """Verify CSRF token from request header or json body."""
    token = request.headers.get('X-CSRFToken')
    if not token and request.is_json:
        token = (request.get_json(silent=True) or {}).get('csrf_token')
    return validate_csrf_token(token)


@auth_bp.route('/api/auth/register/donor', methods=['POST'])
def register_donor():
    """Secure donor registration endpoint with Objective 4 reliability & signature checks."""
    if not verify_csrf():
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or expired).'}), 403

    data = request.get_json(silent=True) or {}
    
    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    raw_phone = (data.get('phone') or '').strip()
    blood_group = (data.get('blood_group') or '').strip().upper()
    city = (data.get('city') or '').strip()
    password = data.get('password') or ''
    confirm_password = data.get('confirm_password') or ''
    declaration = bool(data.get('declaration'))
    signature_data = data.get('signature_data') or ''

    # 1. Full name check
    if not full_name or len(full_name) < 2:
        return jsonify({'success': False, 'error': 'Full name must be at least 2 characters.'}), 400

    # 2. Email format validation
    if not email or not EMAIL_REGEX.match(email):
        return jsonify({'success': False, 'error': 'A valid email address is required.'}), 400

    # 3. Phone number validation (Indian context)
    norm_phone = validate_indian_phone(raw_phone, is_landline_allowed=False)
    if not norm_phone:
        return jsonify({'success': False, 'error': 'Please provide a valid 10-digit Indian mobile number (e.g., +91 98765 43210).'}), 400

    # 4. Blood group validation
    if blood_group not in VALID_BLOOD_GROUPS:
        return jsonify({'success': False, 'error': f'Invalid blood group. Must be one of: {", ".join(sorted(VALID_BLOOD_GROUPS))}.'}), 400

    # 5. City / Location check
    if not city or len(city) < 2:
        return jsonify({'success': False, 'error': 'City / Location is required.'}), 400

    # 6. Password security check
    if not password or len(password) < 8:
        return jsonify({'success': False, 'error': 'Password must be at least 8 characters long.'}), 400

    if confirm_password and password != confirm_password:
        return jsonify({'success': False, 'error': 'Passwords do not match.'}), 400

    # 7. Voluntary declaration check
    if not declaration:
        return jsonify({'success': False, 'error': 'You must accept the voluntary donor declaration.'}), 400

    # 8. Digital signature verification (Objective 4)
    sig_valid, sig_err = validate_signature_data(signature_data)
    if not sig_valid:
        return jsonify({'success': False, 'error': sig_err}), 400

    db = get_db()

    # Check duplicate email
    existing_user = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if existing_user:
        return jsonify({'success': False, 'error': 'An account with this email address already exists.'}), 409

    # Password hashing using Werkzeug
    password_hash = generate_password_hash(password)
    client_ip = request.remote_addr or '127.0.0.1'

    try:
        # Atomic insertion into users, donors, and registration_declarations
        cur = db.execute(
            "INSERT INTO users (email, password_hash, role) VALUES (?, ?, ?)",
            (email, password_hash, 'donor')
        )
        user_id = cur.lastrowid

        cur_donor = db.execute(
            """INSERT INTO donors (user_id, full_name, blood_group, phone, city, registration_status, verification_level, reward_points, is_available, signature_data)
               VALUES (?, ?, ?, ?, ?, 'PENDING_VERIFICATION', 1, 0, 1, ?)""",
            (user_id, full_name, blood_group, norm_phone, city, signature_data)
        )
        donor_id = cur_donor.lastrowid

        # Audit record of declaration and e-signature
        cur_decl = db.execute(
            """INSERT INTO registration_declarations (user_id, declaration_type, declaration_version, declaration_text, signature_data, signer_name, ip_address)
               VALUES (?, 'DONOR_VOLUNTARY', ?, ?, ?, ?, ?)""",
            (user_id, DONOR_DECLARATION_VERSION, DONOR_DECLARATION_TEXT, signature_data, full_name, client_ip)
        )
        decl_id = cur_decl.lastrowid

        # Objective 6: Initialize multi-level donor verification state
        db.execute(
            """INSERT INTO donor_verifications 
               (donor_id, otp_verified, id_status, declaration_verified, declaration_id, verification_badge)
               VALUES (?, 0, 'NOT_SUBMITTED', 1, ?, 'UNVERIFIED')""",
            (donor_id, decl_id)
        )
        db.execute(
            """INSERT INTO donor_verification_logs 
               (donor_id, event_type, actor_id, actor_role, old_badge, new_badge, notes)
               VALUES (?, 'REGISTRATION_INITIALIZED', ?, 'donor', NULL, 'UNVERIFIED', 'Donor registered with voluntary declaration signed.')""",
            (donor_id, user_id)
        )

        db.commit()

        # A01: Notify admins of new donor registration
        notify_admins(
            db,
            event_type='DONOR_REGISTERED',
            category='SYSTEM',
            title='New Donor Registered',
            message=f'A new donor ({blood_group}, {city}) has registered and awaits verification.',
            priority='NORMAL',
            related_entity_type='donor',
            related_entity_id=donor_id,
            navigation_target='/administrator-dashboard.html',
            deduplication_key=f'admin_donor_reg_{donor_id}',
            actor_user_id=user_id,
            commit=True,
        )

        # Regenerate session and log in donor
        session.clear()
        session['user_id'] = user_id
        session['role'] = 'donor'
        session['email'] = email
        get_csrf_token()

        return jsonify({
            'success': True,
            'message': 'Donor registration successful with verified declaration.',
            'redirect_url': url_for('main.donor_dashboard')
        }), 201

    except Exception as e:
        db.rollback()
        return jsonify({'success': False, 'error': 'Database error occurred during registration.'}), 500


@auth_bp.route('/api/auth/register/hospital', methods=['POST'])
def register_hospital():
    """Secure hospital onboarding endpoint with Objective 4 institutional & signature checks."""
    if not verify_csrf():
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or expired).'}), 403

    data = request.get_json(silent=True) or {}

    hospital_name = (data.get('hospital_name') or '').strip()
    contact_person = (data.get('contact_person') or '').strip()
    email = (data.get('email') or '').strip().lower()
    official_email = (data.get('official_email') or email).strip().lower()
    license_number = (data.get('license_number') or '').strip() or None
    raw_phone = (data.get('phone') or '').strip()
    address = (data.get('address') or '').strip()
    city = (data.get('city') or '').strip() or None
    state = (data.get('state') or '').strip() or None
    pin_code = (data.get('pin_code') or '').strip() or None
    password = data.get('password') or ''
    declaration = bool(data.get('declaration'))
    signature_data = data.get('signature_data') or ''

    # 1. Hospital name check
    if not hospital_name or len(hospital_name) < 2:
        return jsonify({'success': False, 'error': 'Hospital name must be at least 2 characters.'}), 400

    # 2. Contact person check
    if not contact_person or len(contact_person) < 2:
        return jsonify({'success': False, 'error': 'Authorized coordinator contact person is required.'}), 400

    # 3. Email format validation
    if not email or not EMAIL_REGEX.match(email):
        return jsonify({'success': False, 'error': 'A valid official hospital email address is required.'}), 400

    # 4. Emergency desk phone validation (landline or mobile allowed)
    norm_phone = validate_indian_phone(raw_phone, is_landline_allowed=True)
    if not norm_phone:
        return jsonify({'success': False, 'error': 'Please provide a valid emergency desk phone or landline number.'}), 400

    # 5. Street address check
    if not address or len(address) < 5:
        return jsonify({'success': False, 'error': 'Complete hospital street address is required.'}), 400

    # 6. Password security check
    if not password or len(password) < 8:
        return jsonify({'success': False, 'error': 'Password must be at least 8 characters long.'}), 400

    # 7. Institutional compliance declaration check
    if not declaration:
        return jsonify({'success': False, 'error': 'Institutional compliance declaration must be accepted.'}), 400

    # 8. Digital signature verification
    sig_valid, sig_err = validate_signature_data(signature_data)
    if not sig_valid:
        return jsonify({'success': False, 'error': sig_err}), 400

    db = get_db()

    # Check duplicate email or license number
    existing_user = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if existing_user:
        return jsonify({'success': False, 'error': 'An account with this official email address already exists.'}), 409
    if license_number:
        existing_lic = db.execute("SELECT id FROM hospitals WHERE license_number = ?", (license_number,)).fetchone()
        if existing_lic:
            return jsonify({'success': False, 'error': 'A hospital with this license or registration number already exists.'}), 409

    # Password hashing
    password_hash = generate_password_hash(password)
    client_ip = request.remote_addr or '127.0.0.1'

    try:
        cur = db.execute(
            "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, ?, 1)",
            (email, password_hash, 'hospital')
        )
        user_id = cur.lastrowid

        # is_verified is strictly 0 and registration_status is 'PENDING_REVIEW'
        cur_hosp = db.execute(
            """INSERT INTO hospitals (user_id, hospital_name, license_number, official_email, contact_person, phone, address, city, state, pin_code, registration_status, is_verified, signature_data)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING_REVIEW', 0, ?)""",
            (user_id, hospital_name, license_number, official_email, contact_person, norm_phone, address, city, state, pin_code, signature_data)
        )
        hospital_id = cur_hosp.lastrowid
        db.execute("UPDATE users SET hospital_id = ? WHERE id = ?", (hospital_id, user_id))
        db.execute(
            "INSERT OR IGNORE INTO user_roles (user_id, role, hospital_id, association_status) VALUES (?, 'hospital', ?, 'APPROVED')",
            (user_id, hospital_id)
        )

        # Audit record of institutional declaration and coordinator signature
        db.execute(
            """INSERT INTO registration_declarations (user_id, declaration_type, declaration_version, declaration_text, signature_data, signer_name, ip_address)
               VALUES (?, 'HOSPITAL_INSTITUTIONAL', ?, ?, ?, ?, ?)""",
            (user_id, HOSPITAL_DECLARATION_VERSION, HOSPITAL_DECLARATION_TEXT, signature_data, contact_person, client_ip)
        )

        db.commit()

        # A02 & A03: Notify admins of new hospital registration requiring review
        notify_admins(
            db,
            event_type='HOSPITAL_REVIEW_REQUIRED',
            category='VERIFICATION',
            title='New Hospital Registration Requires Review',
            message=f'{hospital_name} submitted onboarding registration and is pending administrator review.',
            priority='IMPORTANT',
            related_entity_type='hospital',
            related_entity_id=hospital_id,
            navigation_target='/administrator-dashboard.html',
            deduplication_key=f'admin_hosp_reg_{hospital_id}',
            actor_user_id=user_id,
            commit=True,
        )

        # Regenerate session and log in hospital coordinator
        session.clear()
        session['user_id'] = user_id
        session['role'] = 'hospital'
        session['email'] = email
        get_csrf_token()

        return jsonify({
            'success': True,
            'message': 'Hospital registration and coordinator declaration submitted for review.',
            'redirect_url': url_for('main.hospital_dashboard')
        }), 201

    except Exception as e:
        db.rollback()
        return jsonify({'success': False, 'error': 'Database error occurred during hospital registration.'}), 500


@auth_bp.route('/api/auth/csrf', methods=['GET'])
def refresh_csrf():
    """Issue/return a fresh session-bound CSRF token."""
    token = get_csrf_token()
    return jsonify({'success': True, 'csrf_token': token}), 200


@auth_bp.route('/api/auth/login', methods=['POST'])
def login():
    """Secure multi-role authentication endpoint."""
    if not verify_csrf():
        return jsonify({
            'success': False,
            'csrf_expired': True,
            'error': 'Security check failed (CSRF token missing or expired). Please refresh or click Sign In again.'
        }), 403

    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    selected_role = (data.get('selected_role') or '').strip().lower()

    if not email or not password:
        return jsonify({'success': False, 'error': 'Email and password are required.'}), 400

    valid_login_roles = ('donor', 'hospital', 'medical_staff', 'admin')
    if selected_role and selected_role not in valid_login_roles:
        return jsonify({'success': False, 'error': 'Invalid role selection.'}), 400

    db = get_db()
    user = db.execute(
        "SELECT id, email, password_hash, role, hospital_id, COALESCE(is_active, 1) AS is_active FROM users WHERE email = ?",
        (email,)
    ).fetchone()

    if user is None or not check_password_hash(user['password_hash'], password):
        _FAILED_LOGIN_COUNTS[email] = _FAILED_LOGIN_COUNTS.get(email, 0) + 1
        if _FAILED_LOGIN_COUNTS[email] >= 3:
            notify_admins(
                db,
                event_type='REPEATED_FAILED_LOGIN',
                category='SYSTEM',
                title='Repeated Failed Login Attempts',
                message=f'Multiple failed login attempts ({_FAILED_LOGIN_COUNTS[email]}) detected for an account.',
                priority='URGENT',
                related_entity_type='user',
                related_entity_id=user['id'] if user else None,
                navigation_target='/administrator-dashboard.html',
                deduplication_key=f'failed_login_{email}_{_FAILED_LOGIN_COUNTS[email] // 3}',
                commit=True,
            )
        return jsonify({'success': False, 'error': 'Invalid email address or password.'}), 401

    _FAILED_LOGIN_COUNTS.pop(email, None)

    if not user['is_active']:
        return jsonify({
            'success': False,
            'error': 'This account is currently deactivated. Please contact your Hospital Coordinator or administrator.'
        }), 403

    assigned_rows = db.execute(
        "SELECT role, hospital_id, COALESCE(association_status, 'APPROVED') AS association_status FROM user_roles WHERE user_id = ?",
        (user['id'],)
    ).fetchall()
    assigned_roles = {r['role'] for r in assigned_rows}
    assigned_roles.add(user['role'])

    if selected_role and selected_role not in assigned_roles:
        return jsonify({
            'success': False,
            'error': 'Selected role does not match this account. Please choose the correct role and try again.'
        }), 403

    effective_role = selected_role if selected_role else user['role']

    if effective_role == 'medical_staff':
        role_row = next((r for r in assigned_rows if r['role'] == 'medical_staff'), None)
        resolved_hosp_id = (role_row['hospital_id'] if role_row and role_row['hospital_id'] else user['hospital_id'])
        assoc_status = role_row['association_status'] if role_row else 'APPROVED'
        hosp_exists = db.execute("SELECT id FROM hospitals WHERE id = ?", (resolved_hosp_id,)).fetchone() if resolved_hosp_id else None
        if not hosp_exists or assoc_status != 'APPROVED':
            return jsonify({
                'success': False,
                'error': 'Your medical staff hospital association is not active. Please contact your Hospital Coordinator.'
            }), 403

    session.clear()
    session['user_id'] = user['id']
    session['role'] = effective_role
    session['email'] = user['email']
    get_csrf_token()

    if effective_role == 'donor':
        redirect_url = url_for('main.donor_dashboard')
    elif effective_role == 'hospital':
        redirect_url = url_for('main.hospital_dashboard')
    elif effective_role == 'admin':
        redirect_url = url_for('main.admin_dashboard')
    elif effective_role == 'medical_staff':
        redirect_url = url_for('main.medical_dashboard')
    else:
        redirect_url = url_for('main.index')

    return jsonify({
        'success': True,
        'role': effective_role,
        'assigned_roles': sorted(assigned_roles),
        'email': user['email'],
        'redirect_url': redirect_url
    }), 200


@auth_bp.route('/api/admin/users/<int:target_user_id>/roles', methods=['POST'])
@admin_required
def admin_assign_user_role(target_user_id):
    """Administrator explicitly grants an additional hospital/medical_staff role to an existing account."""
    if not verify_csrf():
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or expired).'}), 403

    data = request.get_json(silent=True) or {}
    role_to_grant = (data.get('role') or '').strip().lower()
    hospital_id = data.get('hospital_id')
    if role_to_grant not in ('hospital', 'medical_staff'):
        return jsonify({'success': False, 'error': 'Role must be hospital or medical_staff.'}), 400

    db = get_db()
    target_user = db.execute("SELECT id, role, hospital_id FROM users WHERE id = ?", (target_user_id,)).fetchone()
    if not target_user:
        return jsonify({'success': False, 'error': 'User not found.'}), 404

    resolved_hosp_id = hospital_id or target_user['hospital_id']
    if not resolved_hosp_id:
        h_row = db.execute("SELECT id FROM hospitals WHERE user_id = ?", (target_user_id,)).fetchone()
        resolved_hosp_id = h_row['id'] if h_row else None
    if not resolved_hosp_id:
        return jsonify({'success': False, 'error': 'A valid hospital_id is required for hospital or medical_staff roles.'}), 400

    db.execute(
        """INSERT OR IGNORE INTO user_roles (user_id, role, hospital_id, granted_by_user_id)
           VALUES (?, ?, ?, ?)""",
        (target_user_id, role_to_grant, resolved_hosp_id, session.get('user_id'))
    )
    if target_user['hospital_id'] is None:
        db.execute("UPDATE users SET hospital_id = ? WHERE id = ?", (resolved_hosp_id, target_user_id))
    db.commit()
    return jsonify({'success': True, 'user_id': target_user_id, 'role': role_to_grant, 'hospital_id': resolved_hosp_id}), 200


@auth_bp.route('/api/auth/logout', methods=['POST', 'GET'])
def logout_api():
    """Log out user and invalidate session."""
    session.clear()
    if request.is_json:
        return jsonify({'success': True, 'message': 'Logged out successfully.'}), 200
    return redirect(url_for('main.index'))


# Objective 4: Authorized Declaration and E-Signature Review Endpoints
@auth_bp.route('/api/admin/declarations/<int:target_user_id>', methods=['GET'])
@admin_required
def admin_review_declaration(target_user_id):
    """
    Administrator review endpoint for signed declarations and e-signatures.
    Restricted to authorized admins only.
    """
    db = get_db()
    decl = db.execute(
        """SELECT d.id, d.user_id, d.declaration_type, d.declaration_version,
                  d.declaration_text, d.signature_data, d.signer_name, d.ip_address, d.submitted_at,
                  u.email, u.role
           FROM registration_declarations d
           JOIN users u ON d.user_id = u.id
           WHERE d.user_id = ?""",
        (target_user_id,)
    ).fetchone()

    if not decl:
        return jsonify({'success': False, 'error': 'Declaration record not found.'}), 404

    return jsonify({
        'success': True,
        'declaration': {
            'id': decl['id'],
            'user_id': decl['user_id'],
            'email': decl['email'],
            'role': decl['role'],
            'signer_name': decl['signer_name'],
            'declaration_type': decl['declaration_type'],
            'declaration_version': decl['declaration_version'],
            'declaration_text': decl['declaration_text'],
            'signature_data': decl['signature_data'],
            'ip_address': decl['ip_address'],
            'submitted_at': str(decl['submitted_at'])
        }
    }), 200


@auth_bp.route('/api/user/declaration', methods=['GET'])
@login_required
def get_own_declaration():
    """Endpoint for authenticated users to view their own signed registration declaration."""
    user_id = session.get('user_id')
    db = get_db()
    decl = db.execute(
        """SELECT declaration_type, declaration_version, declaration_text,
                  signature_data, signer_name, submitted_at
           FROM registration_declarations
           WHERE user_id = ?""",
        (user_id,)
    ).fetchone()

    if not decl:
        return jsonify({'success': False, 'error': 'No declaration record found for this account.'}), 404

    return jsonify({
        'success': True,
        'declaration': {
            'signer_name': decl['signer_name'],
            'declaration_type': decl['declaration_type'],
            'declaration_version': decl['declaration_version'],
            'declaration_text': decl['declaration_text'],
            'signature_data': decl['signature_data'],
            'submitted_at': str(decl['submitted_at'])
        }
    }), 200


# ==============================================================================
# Hospital Coordinator Medical Staff Account Management (Separate Accounts)
# ==============================================================================

def _serialize_staff_row(row):
    return {
        'user_id': row['user_id'],
        'hospital_id': row['hospital_id'],
        'email': row['email'],
        'full_name': row['full_name'],
        'phone': row['phone'] or '',
        'designation': row['designation'],
        'registration_number': row['registration_number'] or '',
        'department': row['department'] or '',
        'is_active': bool(row['is_active']),
        'account_status': 'ACTIVE' if row['is_active'] else 'INACTIVE',
        'association_status': row['association_status'] or 'APPROVED',
        'created_at': str(row['created_at'] or '')
    }


@auth_bp.route('/api/hospital/staff', methods=['GET'])
@hospital_required
def list_hospital_medical_staff():
    """List Medical Staff accounts belonging strictly to the logged-in Hospital Coordinator's hospital."""
    if not getattr(g, 'hospital', None):
        return jsonify({'success': False, 'error': 'Hospital profile not found for this coordinator.'}), 403

    hospital_id = g.hospital['id']
    db = get_db()
    rows = db.execute(
        """SELECT u.id AS user_id,
                  u.email,
                  COALESCE(u.is_active, 1) AS is_active,
                  u.created_at,
                  ? AS hospital_id,
                  COALESCE(msp.full_name, substr(u.email, 1, instr(u.email, '@') - 1)) AS full_name,
                  msp.phone,
                  COALESCE(msp.designation, 'Medical Officer') AS designation,
                  msp.registration_number,
                  COALESCE(msp.department, 'Blood Bank & Transfusion Medicine') AS department,
                  COALESCE(ur.association_status, 'APPROVED') AS association_status
           FROM users u
           JOIN user_roles ur ON ur.user_id = u.id AND ur.role = 'medical_staff'
           LEFT JOIN medical_staff_profiles msp ON msp.user_id = u.id
           WHERE COALESCE(msp.hospital_id, ur.hospital_id, u.hospital_id) = ?
             AND u.role = 'medical_staff'
           ORDER BY u.created_at DESC, u.id DESC""",
        (hospital_id, hospital_id)
    ).fetchall()

    audit_rows = db.execute(
        """SELECT l.id, l.staff_user_id, l.action_type, l.details, l.created_at,
                  u.email AS staff_email, actor.email AS actor_email
           FROM hospital_staff_audit_log l
           JOIN users u ON u.id = l.staff_user_id
           LEFT JOIN users actor ON actor.id = l.actor_user_id
           WHERE l.hospital_id = ?
           ORDER BY l.created_at DESC, l.id DESC
           LIMIT 20""",
        (hospital_id,)
    ).fetchall()

    return jsonify({
        'success': True,
        'hospital': {
            'id': hospital_id,
            'hospital_name': g.hospital['hospital_name']
        },
        'staff': [_serialize_staff_row(r) for r in rows],
        'audit_logs': [dict(a) for a in audit_rows]
    }), 200


@auth_bp.route('/api/hospital/staff', methods=['POST'])
@hospital_required
def create_hospital_medical_staff():
    """
    Create a separate Medical Staff account bound strictly to the authenticated Hospital Coordinator's hospital.
    Never trusts browser-supplied hospital_id.
    """
    if not verify_csrf():
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or expired).'}), 403

    if not getattr(g, 'hospital', None):
        return jsonify({'success': False, 'error': 'Hospital profile not found for this coordinator.'}), 403

    hospital_id = g.hospital['id']
    data = request.get_json(silent=True) or {}

    if data.get('hospital_id') is not None and str(data.get('hospital_id')).strip() != '' and str(data.get('hospital_id')) != str(hospital_id):
        return jsonify({'success': False, 'error': 'Forbidden: You can only create medical staff accounts for your own hospital.'}), 403

    full_name = (data.get('full_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    raw_phone = (data.get('phone') or '').strip()
    designation = (data.get('designation') or '').strip()
    registration_number = (data.get('registration_number') or '').strip() or None
    department = (data.get('department') or '').strip() or 'Blood Bank & Transfusion Medicine'
    password = data.get('password') or ''
    declaration = bool(data.get('declaration'))

    if len(full_name) < 2:
        return jsonify({'success': False, 'error': 'Medical staff full name must be at least 2 characters.'}), 400
    if not email or not EMAIL_REGEX.match(email):
        return jsonify({'success': False, 'error': 'A valid work email address is required.'}), 400
    norm_phone = ''
    if raw_phone:
        norm_phone = validate_indian_phone(raw_phone, is_landline_allowed=True)
        if not norm_phone:
            return jsonify({'success': False, 'error': 'Please provide a valid phone number.'}), 400
    if len(designation) < 2:
        return jsonify({'success': False, 'error': 'Clinical role or designation is required.'}), 400
    if len(password) < 8:
        return jsonify({'success': False, 'error': 'Temporary password must be at least 8 characters long.'}), 400
    if not declaration:
        return jsonify({'success': False, 'error': 'Coordinator authorization declaration must be accepted.'}), 400

    db = get_db()
    existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if existing:
        return jsonify({'success': False, 'error': 'An account with this email address already exists.'}), 409

    password_hash = generate_password_hash(password)
    try:
        cur = db.execute(
            "INSERT INTO users (email, password_hash, role, hospital_id, is_active) VALUES (?, ?, 'medical_staff', ?, 1)",
            (email, password_hash, hospital_id)
        )
        staff_user_id = cur.lastrowid

        db.execute(
            """INSERT INTO user_roles (user_id, role, hospital_id, granted_by_user_id, association_status, approved_by_user_id, approved_at)
               VALUES (?, 'medical_staff', ?, ?, 'APPROVED', ?, CURRENT_TIMESTAMP)""",
            (staff_user_id, hospital_id, g.user['id'], g.user['id'])
        )

        db.execute(
            """INSERT INTO medical_staff_profiles (
                   user_id, hospital_id, full_name, phone, designation,
                   registration_number, department, declaration_accepted, created_by_coordinator_id
               ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)""",
            (staff_user_id, hospital_id, full_name, norm_phone or None, designation,
             registration_number, department, g.user['id'])
        )

        audit_details = json.dumps({
            'email': email,
            'full_name': full_name,
            'designation': designation,
            'department': department,
            'association_status': 'APPROVED'
        })
        db.execute(
            """INSERT INTO hospital_staff_audit_log (hospital_id, staff_user_id, actor_user_id, action_type, details)
               VALUES (?, ?, ?, 'STAFF_CREATED', ?)""",
            (hospital_id, staff_user_id, g.user['id'], audit_details)
        )
        db.commit()

        # H09: Notify hospital coordinators of new Medical Staff account
        notify_hospital_coordinators(
            db,
            hospital_id=hospital_id,
            event_type='STAFF_CREATED',
            category='STAFF',
            title='Medical Staff Account Created',
            message=f'New medical staff account ({full_name}, {designation}) was created and authorized.',
            priority='NORMAL',
            related_entity_type='user',
            related_entity_id=staff_user_id,
            navigation_target='/hospital-dashboard.html#staff-management',
            deduplication_key=f'staff_created_{staff_user_id}',
            actor_user_id=g.user['id'],
            commit=True,
        )

        created = db.execute(
            """SELECT u.id AS user_id, u.email, COALESCE(u.is_active, 1) AS is_active, u.created_at,
                      msp.hospital_id, msp.full_name, msp.phone, msp.designation,
                      msp.registration_number, msp.department,
                      COALESCE(ur.association_status, 'APPROVED') AS association_status
               FROM users u
               JOIN medical_staff_profiles msp ON msp.user_id = u.id
               LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.role = 'medical_staff'
               WHERE u.id = ?""",
            (staff_user_id,)
        ).fetchone()

        return jsonify({
            'success': True,
            'message': f'Medical staff account created and authorized for {g.hospital["hospital_name"]}.',
            'staff': _serialize_staff_row(created)
        }), 201
    except Exception:
        db.rollback()
        return jsonify({'success': False, 'error': 'Database error while creating medical staff account.'}), 500


@auth_bp.route('/api/hospital/staff/<int:staff_user_id>', methods=['PATCH'])
@hospital_required
def update_hospital_medical_staff(staff_user_id):
    """Edit permitted profile details of a Medical Staff account belonging to the coordinator's hospital."""
    if not verify_csrf():
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or expired).'}), 403
    if not getattr(g, 'hospital', None):
        return jsonify({'success': False, 'error': 'Hospital profile not found.'}), 403

    hospital_id = g.hospital['id']
    db = get_db()
    target = db.execute(
        """SELECT u.id, u.role, u.hospital_id, msp.hospital_id AS profile_hospital_id
           FROM users u
           LEFT JOIN medical_staff_profiles msp ON msp.user_id = u.id
           WHERE u.id = ? AND u.role = 'medical_staff'""",
        (staff_user_id,)
    ).fetchone()
    if not target:
        return jsonify({'success': False, 'error': 'Medical staff account not found.'}), 404
    if (target['profile_hospital_id'] or target['hospital_id']) != hospital_id:
        return jsonify({'success': False, 'error': 'Forbidden: You can only manage medical staff in your own hospital.'}), 403

    data = request.get_json(silent=True) or {}
    full_name = (data.get('full_name') or '').strip()
    raw_phone = (data.get('phone') or '').strip()
    designation = (data.get('designation') or '').strip()
    registration_number = (data.get('registration_number') or '').strip() or None
    department = (data.get('department') or '').strip() or 'Blood Bank & Transfusion Medicine'

    if len(full_name) < 2:
        return jsonify({'success': False, 'error': 'Medical staff full name must be at least 2 characters.'}), 400
    if len(designation) < 2:
        return jsonify({'success': False, 'error': 'Clinical role or designation is required.'}), 400
    norm_phone = ''
    if raw_phone:
        norm_phone = validate_indian_phone(raw_phone, is_landline_allowed=True)
        if not norm_phone:
            return jsonify({'success': False, 'error': 'Please provide a valid phone number.'}), 400

    try:
        db.execute(
            """INSERT INTO medical_staff_profiles (user_id, hospital_id, full_name, phone, designation, registration_number, department, declaration_accepted, created_by_coordinator_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                   full_name = excluded.full_name,
                   phone = excluded.phone,
                   designation = excluded.designation,
                   registration_number = excluded.registration_number,
                   department = excluded.department,
                   updated_at = CURRENT_TIMESTAMP""",
            (staff_user_id, hospital_id, full_name, norm_phone or None, designation, registration_number, department, g.user['id'])
        )
        db.execute(
            """INSERT INTO hospital_staff_audit_log (hospital_id, staff_user_id, actor_user_id, action_type, details)
               VALUES (?, ?, ?, 'STAFF_UPDATED', ?)""",
            (hospital_id, staff_user_id, g.user['id'], json.dumps({'full_name': full_name, 'designation': designation, 'department': department}))
        )
        db.commit()

        # H11: Notify hospital coordinators of Medical Staff details update
        notify_hospital_coordinators(
            db,
            hospital_id=hospital_id,
            event_type='STAFF_UPDATED',
            category='STAFF',
            title='Medical Staff Details Updated',
            message=f'Profile details for medical staff member {full_name} ({designation}) were updated.',
            priority='NORMAL',
            related_entity_type='user',
            related_entity_id=staff_user_id,
            navigation_target='/hospital-dashboard.html#staff-management',
            actor_user_id=g.user['id'],
            commit=True,
        )

        updated = db.execute(
            """SELECT u.id AS user_id, u.email, COALESCE(u.is_active, 1) AS is_active, u.created_at,
                      msp.hospital_id, msp.full_name, msp.phone, msp.designation,
                      msp.registration_number, msp.department,
                      COALESCE(ur.association_status, 'APPROVED') AS association_status
               FROM users u
               JOIN medical_staff_profiles msp ON msp.user_id = u.id
               LEFT JOIN user_roles ur ON ur.user_id = u.id AND ur.role = 'medical_staff'
               WHERE u.id = ?""",
            (staff_user_id,)
        ).fetchone()
        return jsonify({'success': True, 'message': 'Medical staff details updated.', 'staff': _serialize_staff_row(updated)}), 200
    except Exception:
        db.rollback()
        return jsonify({'success': False, 'error': 'Database error while updating medical staff details.'}), 500


@auth_bp.route('/api/hospital/staff/<int:staff_user_id>/status', methods=['POST'])
@hospital_required
def toggle_hospital_medical_staff_status(staff_user_id):
    """Activate or deactivate a Medical Staff account belonging strictly to the coordinator's hospital."""
    if not verify_csrf():
        return jsonify({'success': False, 'error': 'Security check failed (CSRF token missing or expired).'}), 403
    if not getattr(g, 'hospital', None):
        return jsonify({'success': False, 'error': 'Hospital profile not found.'}), 403

    hospital_id = g.hospital['id']
    if staff_user_id == g.user['id']:
        return jsonify({'success': False, 'error': 'You cannot deactivate your own coordinator account.'}), 400

    db = get_db()
    target = db.execute(
        """SELECT u.id, u.role, u.hospital_id, COALESCE(u.is_active, 1) AS is_active, msp.hospital_id AS profile_hospital_id
           FROM users u
           LEFT JOIN medical_staff_profiles msp ON msp.user_id = u.id
           WHERE u.id = ? AND u.role = 'medical_staff'""",
        (staff_user_id,)
    ).fetchone()
    if not target:
        return jsonify({'success': False, 'error': 'Medical staff account not found.'}), 404
    if (target['profile_hospital_id'] or target['hospital_id']) != hospital_id:
        return jsonify({'success': False, 'error': 'Forbidden: You can only manage medical staff in your own hospital.'}), 403

    data = request.get_json(silent=True) or {}
    if 'is_active' not in data:
        return jsonify({'success': False, 'error': 'is_active boolean is required.'}), 400
    new_active = 1 if bool(data.get('is_active')) else 0
    new_assoc = 'APPROVED' if new_active else 'SUSPENDED'
    action_type = 'STAFF_ACTIVATED' if new_active else 'STAFF_DEACTIVATED'

    try:
        db.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_active, staff_user_id))
        db.execute(
            "UPDATE user_roles SET association_status = ? WHERE user_id = ? AND role = 'medical_staff'",
            (new_assoc, staff_user_id)
        )
        db.execute(
            """INSERT INTO hospital_staff_audit_log (hospital_id, staff_user_id, actor_user_id, action_type, details)
               VALUES (?, ?, ?, ?, ?)""",
            (hospital_id, staff_user_id, g.user['id'], action_type, json.dumps({'is_active': bool(new_active), 'association_status': new_assoc}))
        )
        db.commit()

        # H10: Notify hospital coordinators of Medical Staff activation/deactivation
        state_word = 'activated' if new_active else 'deactivated'
        notify_hospital_coordinators(
            db,
            hospital_id=hospital_id,
            event_type=action_type,
            category='STAFF',
            title=f'Medical Staff Account {state_word.capitalize()}',
            message=f'A medical staff account in your hospital was {state_word}.',
            priority='IMPORTANT' if not new_active else 'NORMAL',
            related_entity_type='user',
            related_entity_id=staff_user_id,
            navigation_target='/hospital-dashboard.html#staff-management',
            actor_user_id=g.user['id'],
            commit=True,
        )

        return jsonify({
            'success': True,
            'message': f'Medical staff account {"activated" if new_active else "deactivated"}.',
            'is_active': bool(new_active),
            'association_status': new_assoc
        }), 200
    except Exception:
        db.rollback()
        return jsonify({'success': False, 'error': 'Database error while updating medical staff status.'}), 500
