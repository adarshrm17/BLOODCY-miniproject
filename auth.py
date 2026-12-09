import functools
import re
import secrets
import base64
from flask import session, redirect, url_for, request, jsonify, g, flash
from db import get_db

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
VALID_BLOOD_GROUPS = {'A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-'}

# Standardized declaration versions and legal text (Objective 4)
DONOR_DECLARATION_VERSION = "v1.0-donor-voluntary"
DONOR_DECLARATION_TEXT = (
    "I confirm that the details provided are accurate, that my blood donation is strictly voluntary "
    "and non-monetary, and that final medical eligibility will be determined by qualified hospital medical staff."
)

HOSPITAL_DECLARATION_VERSION = "v1.0-hospital-institutional"
HOSPITAL_DECLARATION_TEXT = (
    "I certify that this facility is an authorized medical institution and will conduct all donor "
    "medical eligibility screenings under qualified medical personnel."
)


def validate_indian_phone(phone, is_landline_allowed=False):
    """
    Validate and normalize phone numbers appropriate for the Indian context.
    - Mobile numbers must be 10 digits starting with 6, 7, 8, or 9.
    - Landlines (for hospital emergency desks) must be 8-11 digits with valid STD code.
    Returns normalized phone string if valid, or None if invalid.
    """
    if not phone or not isinstance(phone, str):
        return None
        
    # Strip spaces, hyphens, dots, parentheses
    cleaned = re.sub(r"[\s\-\.\(\)]", "", phone.strip())
    
    # Handle international code prefix +91 or 91
    if cleaned.startswith("+91"):
        cleaned = cleaned[3:]
    elif cleaned.startswith("91") and len(cleaned) == 12:
        cleaned = cleaned[2:]
    elif cleaned.startswith("0") and len(cleaned) == 11:
        cleaned = cleaned[1:]
        
    # Standard Indian Mobile: 10 digits starting with 6, 7, 8, or 9
    if re.match(r"^[6-9]\d{9}$", cleaned):
        return f"+91 {cleaned[:5]} {cleaned[5:]}"
        
    # For hospitals: accept Indian landlines (e.g. 080-23456789 or 8-10 digits)
    if is_landline_allowed:
        raw_digits = re.sub(r"\D", "", phone)
        if 8 <= len(raw_digits) <= 12:
            return phone.strip()
            
    return None


def validate_signature_data(signature_data):
    """
    Validate digital e-signature data.
    Ensures:
    1. Signature string is present and non-empty.
    2. Has valid Data URL prefix (image/png or image/jpeg base64).
    3. Contains decodable image data with genuine stroke content (>= 200 bytes).
    4. Payload size does not exceed 500 KB to prevent DoS.
    Returns decoded bytes if valid, or (None, error_message) if invalid.
    """
    if not signature_data or not isinstance(signature_data, str):
        return False, "Digital signature is required."

    sig_str = signature_data.strip()
    if len(sig_str) < 50:
        return False, "Digital signature is incomplete or empty."

    if len(sig_str) > 700000:
        return False, "Digital signature payload exceeds permitted size."

    pattern = r"^data:image\/(png|jpeg|jpg);base64,([A-Za-z0-9+/=]+)$"
    match = re.match(pattern, sig_str)
    if not match:
        return False, "Digital signature must be a valid base64 image data URL."

    try:
        raw_b64 = match.group(2)
        decoded = base64.b64decode(raw_b64)
        if len(decoded) < 150:
            return False, "Signature canvas appears blank. Please provide a clear digital signature."
        return True, None
    except Exception:
        return False, "Failed to decode digital signature data."


def get_csrf_token():
    """Retrieve or generate a session-bound CSRF token."""
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(16)
    return session['_csrf_token']


def validate_csrf_token(token):
    """Validate submitted token against session CSRF token."""
    session_token = session.get('_csrf_token')
    if not session_token or not token:
        return False
    return secrets.compare_digest(session_token, token)


def login_required(view):
    """Decorator to require authenticated session for a route."""
    @functools.wraps(view)
    def wrapped_view(**kwargs):
        if 'user_id' not in session:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Authentication required. Please log in.'}), 401
            return redirect(url_for('main.index'))
        return view(**kwargs)
    return wrapped_view


def donor_required(view):
    """Decorator to enforce Donor-only role access."""
    @functools.wraps(view)
    def wrapped_view(**kwargs):
        if 'user_id' not in session:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Authentication required. Please log in.'}), 401
            return redirect(url_for('main.index'))
        if session.get('role') != 'donor':
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Access denied: Donor privileges required.'}), 403
            role = session.get('role')
            if role == 'hospital':
                return redirect(url_for('main.hospital_dashboard'))
            elif role == 'medical_staff':
                return redirect(url_for('main.medical_dashboard'))
            elif role == 'admin':
                return redirect(url_for('main.admin_dashboard'))
            return redirect(url_for('main.index'))
        return view(**kwargs)
    return wrapped_view


def hospital_required(view):
    """Decorator to enforce Hospital Coordinator role access."""
    @functools.wraps(view)
    def wrapped_view(**kwargs):
        if 'user_id' not in session or not getattr(g, 'user', None):
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Authentication required. Please log in.'}), 401
            return redirect(url_for('main.index'))
        if not g.user['is_active']:
            session.clear()
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'This account is currently deactivated.'}), 403
            return redirect(url_for('main.index'))
        if session.get('role') != 'hospital':
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Access denied: Hospital privileges required.'}), 403
            role = session.get('role')
            if role == 'donor':
                return redirect(url_for('main.donor_dashboard'))
            elif role == 'medical_staff':
                return redirect(url_for('main.medical_dashboard'))
            elif role == 'admin':
                return redirect(url_for('main.admin_dashboard'))
            return redirect(url_for('main.index'))
        return view(**kwargs)
    return wrapped_view


def admin_required(view):
    """Decorator to enforce Administrator role access. Never trusts client role."""
    @functools.wraps(view)
    def wrapped_view(**kwargs):
        if 'user_id' not in session:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Authentication required. Please log in.'}), 401
            return redirect(url_for('main.index'))
        if session.get('role') != 'admin':
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Access denied: Administrator privileges required.'}), 403
            role = session.get('role')
            if role == 'donor':
                return redirect(url_for('main.donor_dashboard'))
            elif role == 'hospital':
                return redirect(url_for('main.hospital_dashboard'))
            elif role == 'medical_staff':
                return redirect(url_for('main.medical_dashboard'))
            return redirect(url_for('main.index'))
        return view(**kwargs)
    return wrapped_view


def medical_staff_required(view):
    """
    Decorator to enforce Authorized Medical Staff role access.
    Strictly denies donors, ordinary administrators, ordinary hospital coordinators,
    deactivated staff accounts, and staff without an approved hospital association.
    """
    @functools.wraps(view)
    def wrapped_view(**kwargs):
        if 'user_id' not in session or not getattr(g, 'user', None):
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Authentication required. Please log in.'}), 401
            return redirect(url_for('main.index'))
        if not g.user['is_active']:
            session.clear()
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Your medical staff account is currently deactivated.'}), 403
            return redirect(url_for('main.index'))
        if session.get('role') != 'medical_staff':
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({
                    'success': False,
                    'error': 'Access denied: Authorized medical staff credentials required. Clinical determinations cannot be performed by ordinary administrators or hospital coordinators.'
                }), 403
            role = session.get('role')
            if role == 'hospital':
                return redirect(url_for('main.hospital_dashboard'))
            elif role == 'donor':
                return redirect(url_for('main.donor_dashboard'))
            elif role == 'admin':
                return redirect(url_for('main.admin_dashboard'))
            return redirect(url_for('main.index'))
        if not getattr(g, 'hospital', None) or not getattr(g, 'medical_staff_approved', False):
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({
                    'success': False,
                    'error': 'Access denied: Medical staff hospital association is not active or approved.'
                }), 403
            return redirect(url_for('main.index'))
        return view(**kwargs)
    return wrapped_view


def hospital_or_medical_staff_required(view):
    """Decorator to allow access to the shared Hospital Dashboard for hospital coordinators and medical staff."""
    @functools.wraps(view)
    def wrapped_view(**kwargs):
        if 'user_id' not in session:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Authentication required. Please log in.'}), 401
            return redirect(url_for('main.index'))
        if session.get('role') not in ('hospital', 'medical_staff'):
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'success': False, 'error': 'Access denied: Hospital or Medical Staff privileges required.'}), 403
            role = session.get('role')
            if role == 'donor':
                return redirect(url_for('main.donor_dashboard'))
            elif role == 'medical_staff':
                return redirect(url_for('main.medical_dashboard'))
            elif role == 'admin':
                return redirect(url_for('main.admin_dashboard'))
            return redirect(url_for('main.index'))
        return view(**kwargs)
    return wrapped_view


def load_logged_in_user():
    """Flask pre-request hook to populate g.user from session."""
    user_id = session.get('user_id')
    if user_id is None:
        g.user = None
        g.donor = None
        g.hospital = None
        g.medical_staff_approved = False
    else:
        db = get_db()
        g.user = db.execute(
            "SELECT id, email, role, hospital_id, COALESCE(is_active, 1) AS is_active, created_at FROM users WHERE id = ?",
            (user_id,)
        ).fetchone()
        if not g.user or not g.user['is_active']:
            session.clear()
            g.user = None
            g.donor = None
            g.hospital = None
            g.medical_staff_approved = False
            return

        active_role = session.get('role') or g.user['role']
        g.medical_staff_approved = False
        if active_role == 'donor':
            g.donor = db.execute("SELECT * FROM donors WHERE user_id = ?", (user_id,)).fetchone()
            g.hospital = None
        elif active_role == 'hospital':
            hosp = db.execute("SELECT * FROM hospitals WHERE user_id = ?", (user_id,)).fetchone()
            if not hosp:
                ur = db.execute(
                    "SELECT hospital_id FROM user_roles WHERE user_id = ? AND role = 'hospital' AND hospital_id IS NOT NULL",
                    (user_id,)
                ).fetchone()
                hosp_id = ur['hospital_id'] if ur else g.user['hospital_id']
                if hosp_id:
                    hosp = db.execute("SELECT * FROM hospitals WHERE id = ?", (hosp_id,)).fetchone()
            g.hospital = hosp
            g.donor = None
        elif active_role == 'medical_staff':
            ur = db.execute(
                """SELECT hospital_id, COALESCE(association_status, 'APPROVED') AS association_status
                   FROM user_roles
                   WHERE user_id = ? AND role = 'medical_staff'""",
                (user_id,)
            ).fetchone()
            hosp_id = (ur['hospital_id'] if ur and ur['hospital_id'] else g.user['hospital_id'])
            assoc_status = ur['association_status'] if ur else 'APPROVED'
            hosp = db.execute("SELECT * FROM hospitals WHERE id = ?", (hosp_id,)).fetchone() if hosp_id else None
            g.hospital = hosp
            g.medical_staff_approved = bool(hosp and assoc_status == 'APPROVED')
            g.donor = None
        else:
            g.donor = None
            g.hospital = None
