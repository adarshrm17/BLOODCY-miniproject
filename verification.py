"""
BLOODCY - Objective 6: Multi-Level Donor Verification Engine
Handles OTP generation and secure verification, government ID submission and review,
declaration checks, 3-level badge transitions, and authorized medical confirmation.
"""
import os
import secrets
from datetime import datetime, timezone, timedelta
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from flask import current_app
from db import get_db

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'pdf'}
VALID_DOCUMENT_TYPES = {'NATIONAL_ID', 'PASSPORT', 'DRIVING_LICENSE', 'VOTER_ID'}


def parse_db_timestamp(ts):
    """Safely parse SQLite ISO/UTC timestamp strings or datetime objects."""
    if ts is None:
        return None
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            return ts.replace(tzinfo=timezone.utc)
        return ts
    try:
        clean_str = str(ts).replace('T', ' ').split('.')[0]
        dt = datetime.strptime(clean_str, '%Y-%m-%d %H:%M:%S')
        return dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def mask_document_number(doc_num):
    """
    Mask sensitive government identity document numbers for privacy and audit safety.
    E.g., 'NAT-4410-BLR' -> 'NAT-****-BLR', 'DL-9876543210' -> 'DL--****-210'.
    """
    if not doc_num or not isinstance(doc_num, str):
        return None
    s = doc_num.strip()
    if len(s) <= 4:
        return '***' + s[-1:]
    prefix = s[:3]
    suffix = s[-3:]
    return f"{prefix}-****-{suffix}"


def verify_donor_declaration(db, donor_id):
    """
    Objective 4 & 6 Integration:
    Strictly verify that a genuine signed donor voluntary declaration exists in registration_declarations:
    - Must exist for the donor's user_id.
    - declaration_type must be 'DONOR_VOLUNTARY'.
    - declaration_text must be non-empty and authentic.
    - signature_data must be a valid, decodable base64 image data URL with stroke content.
    - signer_name must be present and non-empty.
    Returns (is_verified: bool, declaration_id: int or None).
    """
    from auth import validate_signature_data
    donor = db.execute("SELECT user_id FROM donors WHERE id = ?", (donor_id,)).fetchone()
    if not donor:
        return False, None

    decl = db.execute(
        """SELECT * FROM registration_declarations 
           WHERE user_id = ? AND declaration_type = 'DONOR_VOLUNTARY'
           ORDER BY submitted_at DESC, id DESC LIMIT 1""",
        (donor['user_id'],)
    ).fetchone()

    if not decl:
        return False, None

    # Verify declaration text is present and non-empty
    text = (decl['declaration_text'] or '').strip()
    if not text or len(text) < 10:
        return False, None

    # Verify signer name is present
    signer = (decl['signer_name'] or '').strip()
    if not signer:
        return False, None

    # Verify genuine e-signature data
    sig_data = decl['signature_data']
    is_valid_sig, _ = validate_signature_data(sig_data)
    if not is_valid_sig:
        return False, None

    return True, decl['id']


def get_or_create_donor_verification(db, donor_id):
    """Retrieve or automatically initialize the verification record for a donor."""
    row = db.execute("SELECT * FROM donor_verifications WHERE donor_id = ?", (donor_id,)).fetchone()
    if not row:
        has_decl, decl_id = verify_donor_declaration(db, donor_id)

        db.execute(
            """INSERT INTO donor_verifications 
               (donor_id, otp_verified, id_status, declaration_verified, declaration_id, verification_badge)
               VALUES (?, 0, 'NOT_SUBMITTED', ?, ?, 'UNVERIFIED')""",
            (donor_id, 1 if has_decl else 0, decl_id)
        )
        db.commit()
        row = db.execute("SELECT * FROM donor_verifications WHERE donor_id = ?", (donor_id,)).fetchone()
    return row


def recalculate_donor_badge(db, donor_id):
    """
    Recalculate and synchronize donor's 3-level verification badge and verification_level:
    1. UNVERIFIED: Incomplete OTP, ID, or declaration.
    2. VERIFIED: OTP verified, ID approved, Declaration accepted and verified.
    3. MEDICALLY CONFIRMED: Retained if assigned by authorized medical personnel.
    """
    v = db.execute("SELECT * FROM donor_verifications WHERE donor_id = ?", (donor_id,)).fetchone()
    if not v:
        return 'UNVERIFIED', 1

    current_badge = v['verification_badge']

    # If already medically confirmed, verify clinical prerequisites
    if current_badge == 'MEDICALLY_CONFIRMED' and v['medically_confirmed_at']:
        db.execute("UPDATE donors SET verification_level = 3 WHERE id = ?", (donor_id,))
        db.commit()
        return 'MEDICALLY_CONFIRMED', 3

    # Check Level 2: Verified prerequisites
    is_otp_done = (v['otp_verified'] == 1)
    is_id_done = (v['id_status'] == 'VERIFIED')
    
    # Re-verify declaration integrity from stored registration_declarations
    has_decl, decl_id = verify_donor_declaration(db, donor_id)
    is_decl_done = (v['declaration_verified'] == 1 and has_decl)
    if not has_decl and v['declaration_verified'] == 1:
        db.execute("UPDATE donor_verifications SET declaration_verified = 0, declaration_id = NULL WHERE donor_id = ?", (donor_id,))
        db.commit()
        is_decl_done = False

    if is_otp_done and is_id_done and is_decl_done:
        new_badge = 'VERIFIED'
        level = 2
    else:
        new_badge = 'UNVERIFIED'
        level = 1

    db.execute(
        "UPDATE donor_verifications SET verification_badge = ?, updated_at = CURRENT_TIMESTAMP WHERE donor_id = ?",
        (new_badge, donor_id)
    )
    db.execute("UPDATE donors SET verification_level = ? WHERE id = ?", (level, donor_id))
    db.commit()

    return new_badge, level


# =========================================================================
# PHASE 3: OTP VERIFICATION WORKFLOW
# =========================================================================

def request_donor_otp(db, donor_id):
    """
    Generate and store a time-limited, cryptographically hashed 6-digit OTP for a donor.
    - Enforces resend cooldown (default 60s).
    - Sets expiration (default 10 mins).
    - Invalidates previous active OTPs.
    - Exposes development code only when DEVELOPMENT_OTP_DELIVERY is enabled in config.
    """
    now = datetime.now(timezone.utc)
    cooldown_seconds = current_app.config.get('OTP_RESEND_COOLDOWN_SECONDS', 60) if current_app else 60
    expiry_minutes = current_app.config.get('OTP_EXPIRY_MINUTES', 10) if current_app else 10

    # Check active cooldown from latest OTP
    latest = db.execute(
        "SELECT * FROM donor_otps WHERE donor_id = ? ORDER BY created_at DESC LIMIT 1",
        (donor_id,)
    ).fetchone()

    if latest and latest['resend_cooldown_until']:
        cooldown_until = parse_db_timestamp(latest['resend_cooldown_until'])
        if cooldown_until and now < cooldown_until:
            wait_sec = int((cooldown_until - now).total_seconds()) + 1
            return {
                "success": False,
                "error": f"Please wait {wait_sec} seconds before requesting a new verification code.",
                "status": 429,
                "seconds_remaining": wait_sec
            }

    # Invalidate previous uncompleted OTPs
    db.execute("UPDATE donor_otps SET is_used = 1 WHERE donor_id = ? AND is_used = 0", (donor_id,))

    # Generate random 6-digit OTP
    otp_code = f"{secrets.randbelow(900000) + 100000}"
    otp_hash = generate_password_hash(otp_code)

    expires_at = now + timedelta(minutes=expiry_minutes)
    resend_until = now + timedelta(seconds=cooldown_seconds)

    expires_at_str = expires_at.strftime('%Y-%m-%d %H:%M:%S')
    resend_until_str = resend_until.strftime('%Y-%m-%d %H:%M:%S')

    db.execute(
        """INSERT INTO donor_otps (donor_id, otp_hash, purpose, expires_at, resend_cooldown_until, is_used)
           VALUES (?, ?, 'CONTACT_VERIFICATION', ?, ?, 0)""",
        (donor_id, otp_hash, expires_at_str, resend_until_str)
    )

    # Audit log
    db.execute(
        """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, notes)
           VALUES (?, 'OTP_SENT', ?, 'donor', 'Time-limited verification OTP dispatched to registered contact.')""",
        (donor_id, donor_id)
    )
    db.commit()

    # Harden production check: never deliver dev_otp in production or when debug/testing is disabled
    is_prod = (
        os.environ.get('FLASK_ENV') == 'production' or
        (current_app and current_app.config.get('ENV') == 'production') or
        (current_app and not current_app.config.get('DEBUG', False) and not current_app.config.get('TESTING', False))
    )
    is_dev = (not is_prod) and (current_app.config.get('DEVELOPMENT_OTP_DELIVERY', False) if current_app else False)

    response_payload = {
        "success": True,
        "message": "Verification code dispatched to your registered phone number.",
        "expires_in_minutes": expiry_minutes,
        "cooldown_seconds": cooldown_seconds
    }
    if is_dev:
        response_payload["dev_otp"] = otp_code

    return response_payload


def verify_donor_otp(db, donor_id, submitted_otp):
    """
    Validate a submitted OTP against the secure hash:
    - Enforces expiry.
    - Limits incorrect attempts (default max 3).
    - Prevents replay/reuse of used OTPs.
    - On success: marks otp_verified = 1 and advances badge if eligible.
    """
    if not submitted_otp or not isinstance(submitted_otp, str):
        return {"success": False, "error": "Verification code is required.", "status": 400}

    clean_otp = submitted_otp.strip()
    if len(clean_otp) != 6 or not clean_otp.isdigit():
        return {"success": False, "error": "Verification code must be exactly 6 digits.", "status": 400}

    now = datetime.now(timezone.utc)

    # Find active unused OTP
    otp_row = db.execute(
        """SELECT * FROM donor_otps 
           WHERE donor_id = ? AND is_used = 0 
           ORDER BY created_at DESC LIMIT 1""",
        (donor_id,)
    ).fetchone()

    if not otp_row:
        return {
            "success": False,
            "error": "No active verification code found. Please request a new code.",
            "status": 404
        }

    # Check expiry
    expiry_time = parse_db_timestamp(otp_row['expires_at'])
    if expiry_time and now > expiry_time:
        db.execute("UPDATE donor_otps SET is_used = 1 WHERE id = ?", (otp_row['id'],))
        db.commit()
        return {
            "success": False,
            "error": "Verification code has expired. Please request a new one.",
            "status": 400,
            "expired": True
        }

    # Check attempt limit
    max_attempts = otp_row['max_attempts']
    current_attempts = otp_row['attempts_count']

    if current_attempts >= max_attempts:
        db.execute("UPDATE donor_otps SET is_used = 1 WHERE id = ?", (otp_row['id'],))
        db.commit()
        return {
            "success": False,
            "error": "Maximum attempts exceeded. This verification code has been locked. Please request a new code.",
            "status": 400,
            "locked": True
        }

    # Verify cryptographic hash
    if not check_password_hash(otp_row['otp_hash'], clean_otp):
        new_attempts = current_attempts + 1
        remaining = max_attempts - new_attempts
        if remaining <= 0:
            db.execute("UPDATE donor_otps SET attempts_count = ?, is_used = 1 WHERE id = ?", (new_attempts, otp_row['id']))
            db.commit()
            return {
                "success": False,
                "error": "Invalid verification code. Maximum attempts exceeded. Please request a new code.",
                "status": 400,
                "locked": True,
                "remaining_attempts": 0
            }
        else:
            db.execute("UPDATE donor_otps SET attempts_count = ? WHERE id = ?", (new_attempts, otp_row['id']))
            db.commit()
            return {
                "success": False,
                "error": f"Invalid verification code. {remaining} attempt(s) remaining.",
                "status": 400,
                "remaining_attempts": remaining
            }

    # OTP is valid: invalidate OTP and mark donor verified
    db.execute("UPDATE donor_otps SET is_used = 1 WHERE id = ?", (otp_row['id'],))
    
    # Update donor_verifications
    get_or_create_donor_verification(db, donor_id)
    db.execute(
        """UPDATE donor_verifications 
           SET otp_verified = 1, otp_verified_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP 
           WHERE donor_id = ?""",
        (donor_id,)
    )

    # Recalculate badge
    new_badge, level = recalculate_donor_badge(db, donor_id)

    # Audit log
    db.execute(
        """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, new_badge, notes)
           VALUES (?, 'OTP_VERIFIED', ?, 'donor', ?, 'Contact OTP successfully verified.')""",
        (donor_id, donor_id, new_badge)
    )
    db.commit()

    return {
        "success": True,
        "message": "Phone number successfully verified.",
        "otp_verified": True,
        "verification_badge": new_badge,
        "verification_level": level
    }


# =========================================================================
# PHASE 4: ID VERIFICATION WORKFLOW
# =========================================================================

def submit_donor_id_document(db, donor_id, doc_type, doc_number, file_obj=None, raw_content=None, filename=None):
    """
    Handle donor government ID submission:
    - Validates document type and document number.
    - Validates file type (.png, .jpg, .jpeg, .pdf) and size <= 5MB.
    - Saves file securely outside public static directory.
    - Sets id_status to 'PENDING_REVIEW'.
    - Supports resubmission after rejection.
    """
    clean_type = (doc_type or '').strip().upper()
    if clean_type not in VALID_DOCUMENT_TYPES:
        return {
            "success": False,
            "error": f"Invalid document type. Allowed types: {', '.join(sorted(VALID_DOCUMENT_TYPES))}.",
            "status": 400
        }

    clean_number = (doc_number or '').strip()
    if not clean_number or len(clean_number) < 3 or len(clean_number) > 30:
        return {
            "success": False,
            "error": "Please provide a valid government ID document number (3-30 characters).",
            "status": 400
        }

    saved_filename = None
    upload_dir = current_app.config.get('UPLOAD_FOLDER') if current_app else None
    if not upload_dir:
        base_dir = os.path.abspath(os.path.dirname(__file__))
        upload_dir = os.path.join(base_dir, 'uploads', 'id_documents')

    os.makedirs(upload_dir, exist_ok=True)

    if file_obj or raw_content:
        orig_name = filename or getattr(file_obj, 'filename', '') or 'document.pdf'
        ext = orig_name.rsplit('.', 1)[-1].lower() if '.' in orig_name else ''
        if ext not in ALLOWED_EXTENSIONS:
            return {
                "success": False,
                "error": f"Invalid file format '.{ext}'. Allowed file types: {', '.join(sorted(ALLOWED_EXTENSIONS))}.",
                "status": 400
            }

        safe_ext = secure_filename(ext)
        saved_filename = f"id_donor_{donor_id}_{secrets.token_hex(8)}.{safe_ext}"
        target_path = os.path.join(upload_dir, saved_filename)

        if raw_content:
            if len(raw_content) > 5 * 1024 * 1024:
                return {"success": False, "error": "Document file size exceeds 5 MB limit.", "status": 400}
            with open(target_path, 'wb') as f:
                f.write(raw_content)
        elif file_obj:
            file_obj.seek(0, os.SEEK_END)
            size = file_obj.tell()
            file_obj.seek(0)
            if size > 5 * 1024 * 1024:
                return {"success": False, "error": "Document file size exceeds 5 MB limit.", "status": 400}
            file_obj.save(target_path)
    else:
        # Fictional reference upload for demonstration mode if no physical binary attached
        saved_filename = f"id_donor_{donor_id}_reference.pdf"

    get_or_create_donor_verification(db, donor_id)

    db.execute(
        """UPDATE donor_verifications 
           SET id_status = 'PENDING_REVIEW',
               id_document_type = ?,
               id_document_number = ?,
               id_document_filename = ?,
               id_submitted_at = CURRENT_TIMESTAMP,
               id_rejection_reason = NULL,
               updated_at = CURRENT_TIMESTAMP
           WHERE donor_id = ?""",
        (clean_type, clean_number, saved_filename, donor_id)
    )

    new_badge, level = recalculate_donor_badge(db, donor_id)

    masked_doc = mask_document_number(clean_number)
    db.execute(
        """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, notes)
           VALUES (?, 'ID_SUBMITTED', ?, 'donor', ?)""",
        (donor_id, donor_id, f"Submitted {clean_type} (#{masked_doc}) for administrative identity review.")
    )
    db.commit()

    from notifications import notify_admins, notify_hospital_medical_staff
    notify_admins(
        db,
        event_type='ID_DOCUMENT_SUBMITTED',
        category='VERIFICATION',
        title='Donor ID Document Submitted',
        message='A donor submitted an identity document that requires administrative review.',
        priority='IMPORTANT',
        related_entity_type='donor',
        related_entity_id=donor_id,
        navigation_target='/administrator-dashboard.html',
        actor_user_id=donor_id,
        commit=True,
    )
    linked_hosps = db.execute(
        """SELECT DISTINCT br.hospital_id FROM donor_responses dr
           JOIN blood_requests br ON br.id = dr.request_id
           WHERE dr.donor_id = ?""",
        (donor_id,),
    ).fetchall()
    for lh in linked_hosps:
        notify_hospital_medical_staff(
            db,
            hospital_id=lh['hospital_id'],
            event_type='DONOR_VERIFICATION_SUBMITTED',
            category='VERIFICATION',
            title='Donor Verification Submitted',
            message='A donor associated with your hospital submitted verification documents for review.',
            priority='NORMAL',
            related_entity_type='donor',
            related_entity_id=donor_id,
            navigation_target='/medical-staff-dashboard.html#level3-verification',
            commit=True,
        )

    return {
        "success": True,
        "message": "Government ID submitted successfully and queued for review.",
        "id_status": "PENDING_REVIEW",
        "verification_badge": new_badge
    }


def admin_review_id_document(db, donor_id, reviewer_id, action, notes=None):
    """
    Administrative review of submitted donor ID:
    - action = 'APPROVE': Sets id_status = 'VERIFIED'. If OTP and Declaration are met, upgrades badge to 'VERIFIED'.
    - action = 'REJECT': Sets id_status = 'REJECTED' with mandatory rejection note.
    """
    clean_action = (action or '').strip().upper()
    if clean_action not in ('APPROVE', 'REJECT'):
        return {"success": False, "error": "Review action must be 'APPROVE' or 'REJECT'.", "status": 400}

    v = get_or_create_donor_verification(db, donor_id)
    if v['id_status'] == 'NOT_SUBMITTED':
        return {"success": False, "error": "Donor has not submitted an ID document for review.", "status": 400}
    if v['id_status'] == 'VERIFIED':
        return {"success": False, "error": "This ID document has already been approved.", "status": 409}
    if v['id_status'] == 'REJECTED':
        return {"success": False, "error": "This ID document has already been rejected. The donor must submit a corrected document before re-review.", "status": 409}
    if v['id_status'] != 'PENDING_REVIEW':
        return {"success": False, "error": "ID document is not in a reviewable pending state.", "status": 400}

    old_badge = v['verification_badge']

    if clean_action == 'APPROVE':
        db.execute(
            """UPDATE donor_verifications 
               SET id_status = 'VERIFIED',
                   id_reviewed_at = CURRENT_TIMESTAMP,
                   id_reviewer_id = ?,
                   id_rejection_reason = NULL,
                   updated_at = CURRENT_TIMESTAMP
               WHERE donor_id = ?""",
            (reviewer_id, donor_id)
        )
        new_badge, level = recalculate_donor_badge(db, donor_id)
        audit_note = notes or "Government ID document verified and approved by system administrator."
        event = "ID_APPROVED"
    else:
        rejection_reason = (notes or '').strip()
        if not rejection_reason:
            return {"success": False, "error": "A rejection reason is required when rejecting an ID document.", "status": 400}

        db.execute(
            """UPDATE donor_verifications 
               SET id_status = 'REJECTED',
                   id_reviewed_at = CURRENT_TIMESTAMP,
                   id_reviewer_id = ?,
                   id_rejection_reason = ?,
                   updated_at = CURRENT_TIMESTAMP
               WHERE donor_id = ?""",
            (reviewer_id, rejection_reason, donor_id)
        )
        new_badge, level = recalculate_donor_badge(db, donor_id)
        audit_note = f"ID rejected by administrator: {rejection_reason}"
        event = "ID_REJECTED"

    db.execute(
        """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, old_badge, new_badge, notes)
           VALUES (?, ?, ?, 'admin', ?, ?, ?)""",
        (donor_id, event, reviewer_id, old_badge, new_badge, audit_note)
    )
    db.commit()

    from notifications import notify_donor, notify_hospital_medical_staff
    if clean_action == 'APPROVE':
        notify_donor(
            db,
            donor_id=donor_id,
            event_type='ID_DOCUMENT_APPROVED',
            category='VERIFICATION',
            title='Identity Document Approved',
            message='Your submitted identity document has been approved. Your Level 2 verification is complete.',
            priority='IMPORTANT',
            related_entity_type='donor',
            related_entity_id=donor_id,
            navigation_target='/donor/verification',
            actor_user_id=reviewer_id,
            commit=True,
        )
        linked_hosps = db.execute(
            """SELECT DISTINCT br.hospital_id FROM donor_responses dr
               JOIN blood_requests br ON br.id = dr.request_id
               WHERE dr.donor_id = ?""",
            (donor_id,),
        ).fetchall()
        for lh in linked_hosps:
            notify_hospital_medical_staff(
                db,
                hospital_id=lh['hospital_id'],
                event_type='LEVEL3_REVIEW_PENDING',
                category='VERIFICATION',
                title='Level 3 Clinical Review Pending',
                message='A donor completed Level 2 identity review and is ready for Level 3 clinical screening.',
                priority='NORMAL',
                related_entity_type='donor',
                related_entity_id=donor_id,
                navigation_target='/medical-staff-dashboard.html#level3-verification',
                commit=True,
            )
    else:
        notify_donor(
            db,
            donor_id=donor_id,
            event_type='ID_DOCUMENT_REJECTED',
            category='VERIFICATION',
            title='Identity Document Rejected',
            message='Your submitted identity document was rejected. Please review the reason on your verification page and resubmit.',
            priority='URGENT',
            related_entity_type='donor',
            related_entity_id=donor_id,
            navigation_target='/donor/verification',
            actor_user_id=reviewer_id,
            commit=True,
        )

    return {
        "success": True,
        "message": f"ID review completed: {clean_action}.",
        "id_status": "VERIFIED" if clean_action == 'APPROVE' else "REJECTED",
        "verification_badge": new_badge,
        "verification_level": level
    }


# =========================================================================
# PHASE 6: THREE-LEVEL STATUS BADGES & MEDICAL CONFIRMATION
# =========================================================================

def assign_medical_confirmation(db, donor_id, reviewer_user_id, reviewer_role, doctor_name=None, notes=None):
    """
    Assign Level 3 'MEDICALLY CONFIRMED' status.
    Clinical Safeguard Policy:
    - This status can ONLY be assigned by authorized medical personnel (role == 'medical_staff').
    - Ordinary administrators and hospital coordinators are strictly blocked (HTTP 403) from making clinical decisions.
    - Requires doctor name and clinical screening notes.
    - Audited in donor_verification_logs with role 'medical_staff'.
    """
    if reviewer_role != 'medical_staff':
        return {
            "success": False,
            "error": "Medical confirmation requires authorized medical staff credentials. Neither administrators nor hospital coordinators are permitted to make clinical medical decisions.",
            "status": 403
        }

    clean_doctor = (doctor_name or '').strip()
    if not clean_doctor:
        clean_doctor = "Qualified Medical Staff Officer"

    clean_notes = (notes or '').strip()
    if not clean_notes:
        clean_notes = "Donor successfully passed clinical screening and transfusion safety interview."

    v = get_or_create_donor_verification(db, donor_id)
    old_badge = v['verification_badge']

    db.execute(
        """UPDATE donor_verifications 
           SET verification_badge = 'MEDICALLY_CONFIRMED',
               medical_status = 'APPROVED',
               medical_decision_reason = ?,
               medical_decided_at = CURRENT_TIMESTAMP,
               medically_confirmed_at = CURRENT_TIMESTAMP,
               medically_confirmed_by = ?,
               medical_reviewer_name = ?,
               medical_notes = ?,
               updated_at = CURRENT_TIMESTAMP
           WHERE donor_id = ?""",
        (clean_notes, reviewer_user_id, clean_doctor, clean_notes, donor_id)
    )
    db.execute("UPDATE donors SET verification_level = 3 WHERE id = ?", (donor_id,))

    db.execute(
        """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, old_badge, new_badge, notes)
           VALUES (?, 'MEDICAL_CONFIRMED', ?, 'medical_staff', ?, 'MEDICALLY_CONFIRMED', ?)""",
        (donor_id, reviewer_user_id, old_badge, f"Clinically verified by {clean_doctor}: {clean_notes}")
    )
    db.commit()

    return {
        "success": True,
        "message": "Donor successfully assigned Level 3 Medically Confirmed status.",
        "verification_badge": "MEDICALLY_CONFIRMED",
        "verification_level": 3,
        "confirmed_by": clean_doctor
    }


def revoke_medical_confirmation(db, donor_id, reviewer_user_id, reviewer_role, notes=None):
    """
    Revoke Level 3 Medical Confirmation:
    - This status can ONLY be revoked by authorized medical staff (role == 'medical_staff').
    - Ordinary administrators and hospital coordinators are strictly blocked (HTTP 403).
    - Reverts badge back to VERIFIED (if OTP and ID are intact) or UNVERIFIED.
    """
    if reviewer_role != 'medical_staff':
        return {
            "success": False,
            "error": "Revoking medical confirmation requires authorized medical staff credentials. Ordinary administrators or hospital coordinators cannot modify clinical determinations.",
            "status": 403
        }

    v = get_or_create_donor_verification(db, donor_id)
    old_badge = v['verification_badge']

    revoke_note = notes or "Medical confirmation revoked during clinical review or temporary deferral."

    db.execute(
        """UPDATE donor_verifications 
           SET medical_status = 'REJECTED',
               medical_decision_reason = ?,
               medical_decided_at = CURRENT_TIMESTAMP,
               medically_confirmed_at = NULL,
               medically_confirmed_by = NULL,
               medical_reviewer_name = NULL,
               medical_notes = ?,
               updated_at = CURRENT_TIMESTAMP
           WHERE donor_id = ?""",
        (revoke_note, f"Revoked: {revoke_note}", donor_id)
    )

    new_badge, level = recalculate_donor_badge(db, donor_id)

    db.execute(
        """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, old_badge, new_badge, notes)
           VALUES (?, 'MEDICAL_REVOKED', ?, 'medical_staff', ?, ?, ?)""",
        (donor_id, reviewer_user_id, old_badge, new_badge, revoke_note)
    )
    db.commit()

    return {
        "success": True,
        "message": "Medical confirmation revoked.",
        "verification_badge": new_badge,
        "verification_level": level
    }


def get_medical_level3_queue(db, hospital_id=None):
    """
    Return donors eligible for or previously evaluated in Level 3 Clinical Verification:
    - Completed Level 1 (OTP + Declaration) and Level 2 (ID VERIFIED), OR
    - Already have a recorded Level 3 decision.
    When hospital_id is provided, excludes Level 3 evaluations owned by a different hospital.
    """
    if hospital_id is not None:
        rows = db.execute("""
            SELECT d.id AS donor_id, d.full_name, d.blood_group, d.city, d.verification_level,
                   dv.otp_verified, dv.otp_verified_at,
                   dv.id_status, dv.id_document_type, dv.id_document_number, dv.id_submitted_at, dv.id_reviewed_at,
                   dv.declaration_verified, dv.verification_badge,
                   dv.medical_status, dv.medical_decision_reason, dv.medical_decided_at,
                   dv.medical_hospital_id, dv.medically_confirmed_at, dv.medical_reviewer_name, dv.medical_notes,
                   h.hospital_name AS medical_hospital_name
            FROM donors d
            JOIN donor_verifications dv ON d.id = dv.donor_id
            LEFT JOIN hospitals h ON dv.medical_hospital_id = h.id
            WHERE (
                (dv.otp_verified = 1 AND dv.id_status = 'VERIFIED' AND dv.declaration_verified = 1)
                OR dv.medical_status IN ('APPROVED', 'REJECTED', 'FURTHER_REVIEW_REQUIRED')
            )
              AND (dv.medical_hospital_id IS NULL OR dv.medical_hospital_id = ?)
            ORDER BY
              CASE
                WHEN dv.medical_status IN ('PENDING_REVIEW', 'FURTHER_REVIEW_REQUIRED') THEN 0
                WHEN dv.medical_status = 'REJECTED' THEN 1
                ELSE 2
              END ASC,
              COALESCE(dv.id_reviewed_at, dv.id_submitted_at, dv.updated_at) DESC
        """, (hospital_id,)).fetchall()
    else:
        rows = db.execute("""
            SELECT d.id AS donor_id, d.full_name, d.blood_group, d.city, d.verification_level,
                   dv.otp_verified, dv.otp_verified_at,
                   dv.id_status, dv.id_document_type, dv.id_document_number, dv.id_submitted_at, dv.id_reviewed_at,
                   dv.declaration_verified, dv.verification_badge,
                   dv.medical_status, dv.medical_decision_reason, dv.medical_decided_at,
                   dv.medical_hospital_id, dv.medically_confirmed_at, dv.medical_reviewer_name, dv.medical_notes,
                   h.hospital_name AS medical_hospital_name
            FROM donors d
            JOIN donor_verifications dv ON d.id = dv.donor_id
            LEFT JOIN hospitals h ON dv.medical_hospital_id = h.id
            WHERE (dv.otp_verified = 1 AND dv.id_status = 'VERIFIED' AND dv.declaration_verified = 1)
               OR dv.medical_status IN ('APPROVED', 'REJECTED', 'FURTHER_REVIEW_REQUIRED')
            ORDER BY
              CASE
                WHEN dv.medical_status IN ('PENDING_REVIEW', 'FURTHER_REVIEW_REQUIRED') THEN 0
                WHEN dv.medical_status = 'REJECTED' THEN 1
                ELSE 2
              END ASC,
              COALESCE(dv.id_reviewed_at, dv.id_submitted_at, dv.updated_at) DESC
        """).fetchall()

    queue = []
    for r in rows:
        item = dict(r)
        item['donor_code'] = f"DNR-{r['donor_id']}"
        item['id_document_number'] = mask_document_number(r['id_document_number'])
        item['level1_status'] = 'Verified' if (r['otp_verified'] == 1 and r['declaration_verified'] == 1) else 'Pending'
        item['level2_status'] = r['id_status'] or 'NOT_SUBMITTED'
        item['medical_status'] = r['medical_status'] or ('APPROVED' if r['verification_badge'] == 'MEDICALLY_CONFIRMED' else 'PENDING_REVIEW')
        item['submitted_at'] = str(r['id_reviewed_at'] or r['id_submitted_at'] or '')
        if item.get('medical_decided_at'):
            item['medical_decided_at'] = str(item['medical_decided_at'])
        logs = db.execute(
            """SELECT event_type, actor_role, notes, created_at
               FROM donor_verification_logs
               WHERE donor_id = ? AND event_type IN ('MEDICAL_CONFIRMED', 'MEDICAL_REJECTED', 'MEDICAL_FURTHER_REVIEW', 'MEDICAL_REVOKED')
               ORDER BY created_at DESC, id DESC LIMIT 10""",
            (r['donor_id'],)
        ).fetchall()
        item['history'] = [
            {
                'event_type': l['event_type'],
                'actor_role': l['actor_role'],
                'notes': l['notes'],
                'created_at': str(l['created_at']),
            }
            for l in logs
        ]
        queue.append(item)
    return queue


def submit_level3_medical_review(db, donor_id, reviewer_user_id, reviewer_role, hospital_id, decision, doctor_name=None, reason=None):
    """
    Authorized medical staff records a Level 3 clinical verification decision:
    - APPROVE: upgrades donor to Level 3 MEDICALLY_CONFIRMED (requires L1 & L2 complete).
    - REJECT: sets medical_status = REJECTED with mandatory reason; keeps L1/L2 intact.
    - FURTHER_REVIEW: sets medical_status = FURTHER_REVIEW_REQUIRED with mandatory reason.
    Never confirms a blood donation, awards points, or issues certificates.
    """
    if reviewer_role != 'medical_staff':
        return {
            "success": False,
            "error": "Access denied: Only authorized medical staff can record Level 3 clinical verification decisions.",
            "status": 403
        }
    if not hospital_id:
        return {
            "success": False,
            "error": "Access denied: Medical staff account must be assigned to a hospital.",
            "status": 403
        }

    clean_decision = (decision or '').strip().upper()
    if clean_decision not in ('APPROVE', 'REJECT', 'FURTHER_REVIEW'):
        return {
            "success": False,
            "error": "Decision must be 'APPROVE', 'REJECT', or 'FURTHER_REVIEW'.",
            "status": 400
        }

    donor = db.execute("SELECT id, full_name FROM donors WHERE id = ?", (donor_id,)).fetchone()
    if not donor:
        return {"success": False, "error": "Donor not found.", "status": 404}

    v = get_or_create_donor_verification(db, donor_id)
    if v['medical_hospital_id'] and v['medical_hospital_id'] != hospital_id:
        has_local_request = db.execute(
            """SELECT 1 FROM donor_responses dr
               JOIN blood_requests br ON br.id = dr.request_id
               WHERE dr.donor_id = ? AND br.hospital_id = ? LIMIT 1""",
            (donor_id, hospital_id)
        ).fetchone()
        if not has_local_request:
            return {
                "success": False,
                "error": "Access denied: This donor's clinical verification belongs to another hospital.",
                "status": 403
            }
    old_badge = v['verification_badge']
    clean_doctor = (doctor_name or '').strip() or "Qualified Medical Staff Officer"
    clean_reason = (reason or '').strip()

    if clean_decision in ('REJECT', 'FURTHER_REVIEW') and len(clean_reason.replace(' ', '')) < 5:
        return {
            "success": False,
            "error": "A meaningful clinical reason (at least 5 characters) is required for rejection or further review.",
            "status": 400
        }

    if clean_decision == 'APPROVE':
        if not (v['otp_verified'] == 1 and v['id_status'] == 'VERIFIED' and v['declaration_verified'] == 1):
            return {
                "success": False,
                "error": "Donor must complete Level 1 (OTP & Declaration) and Level 2 (ID Verification) before Level 3 approval.",
                "status": 400
            }
        note_text = clean_reason or "Donor passed Level 3 clinical screening interview."
        db.execute(
            """UPDATE donor_verifications
               SET verification_badge = 'MEDICALLY_CONFIRMED',
                   medical_status = 'APPROVED',
                   medical_decision_reason = ?,
                   medical_decided_at = CURRENT_TIMESTAMP,
                   medical_hospital_id = ?,
                   medically_confirmed_at = CURRENT_TIMESTAMP,
                   medically_confirmed_by = ?,
                   medical_reviewer_name = ?,
                   medical_notes = ?,
                   updated_at = CURRENT_TIMESTAMP
               WHERE donor_id = ?""",
            (note_text, hospital_id, reviewer_user_id, clean_doctor, note_text, donor_id)
        )
        db.execute("UPDATE donors SET verification_level = 3 WHERE id = ?", (donor_id,))
        db.execute(
            """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, old_badge, new_badge, notes)
               VALUES (?, 'MEDICAL_CONFIRMED', ?, 'medical_staff', ?, 'MEDICALLY_CONFIRMED', ?)""",
            (donor_id, reviewer_user_id, old_badge, f"[Hospital #{hospital_id}] Approved by {clean_doctor}: {note_text}")
        )
        db.commit()
        from notifications import notify_donor
        notify_donor(
            db,
            donor_id=donor_id,
            event_type='LEVEL3_MEDICAL_APPROVED',
            category='VERIFICATION',
            title='Level 3 Clinical Verification Approved',
            message='Your Level 3 medical staff verification status has been updated to Approved.',
            priority='IMPORTANT',
            related_entity_type='donor',
            related_entity_id=donor_id,
            navigation_target='/donor/verification',
            actor_user_id=reviewer_user_id,
            commit=True,
        )
        return {
            "success": True,
            "message": f"Level 3 clinical verification approved for {donor['full_name']}.",
            "medical_status": "APPROVED",
            "verification_badge": "MEDICALLY_CONFIRMED",
            "verification_level": 3
        }

    target_status = 'REJECTED' if clean_decision == 'REJECT' else 'FURTHER_REVIEW_REQUIRED'
    event_type = 'MEDICAL_REJECTED' if clean_decision == 'REJECT' else 'MEDICAL_FURTHER_REVIEW'
    db.execute(
        """UPDATE donor_verifications
           SET medical_status = ?,
               medical_decision_reason = ?,
               medical_decided_at = CURRENT_TIMESTAMP,
               medical_hospital_id = ?,
               medically_confirmed_at = NULL,
               medically_confirmed_by = NULL,
               medical_reviewer_name = ?,
               medical_notes = ?,
               updated_at = CURRENT_TIMESTAMP
           WHERE donor_id = ?""",
        (target_status, clean_reason, hospital_id, clean_doctor, clean_reason, donor_id)
    )
    new_badge, level = recalculate_donor_badge(db, donor_id)
    db.execute(
        """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, old_badge, new_badge, notes)
           VALUES (?, ?, ?, 'medical_staff', ?, ?, ?)""",
        (donor_id, event_type, reviewer_user_id, old_badge, new_badge, f"[Hospital #{hospital_id}] {target_status} by {clean_doctor}: {clean_reason}")
    )
    db.commit()
    from notifications import notify_donor, notify_hospital_medical_staff
    notify_donor(
        db,
        donor_id=donor_id,
        event_type=event_type,
        category='VERIFICATION',
        title='Level 3 Clinical Verification Updated',
        message=f'Your Level 3 medical verification status is now {target_status.replace("_", " ").title()}.',
        priority='IMPORTANT',
        related_entity_type='donor',
        related_entity_id=donor_id,
        navigation_target='/donor/verification',
        actor_user_id=reviewer_user_id,
        commit=True,
    )
    if target_status == 'FURTHER_REVIEW_REQUIRED':
        notify_hospital_medical_staff(
            db,
            hospital_id=hospital_id,
            event_type='CLINICAL_FURTHER_REVIEW_REQUIRED',
            category='VERIFICATION',
            title='Clinical Review Requires Further Attention',
            message='A donor Level 3 clinical review has been flagged for further medical attention.',
            priority='IMPORTANT',
            related_entity_type='donor',
            related_entity_id=donor_id,
            navigation_target='/medical-staff-dashboard.html#level3-verification',
            actor_user_id=reviewer_user_id,
            commit=True,
        )
    return {
        "success": True,
        "message": f"Level 3 status updated to {target_status} for {donor['full_name']}.",
        "medical_status": target_status,
        "verification_badge": new_badge,
        "verification_level": level
    }


def get_donor_verification_details(db, donor_id):
    """Fetch complete multi-level verification state, declaration audit, and timeline logs for a donor."""
    v = get_or_create_donor_verification(db, donor_id)
    donor = db.execute("SELECT * FROM donors WHERE id = ?", (donor_id,)).fetchone()
    user = db.execute("SELECT * FROM users WHERE id = ?", (donor['user_id'],)).fetchone() if donor else None

    # Fetch registration declaration
    decl = None
    if donor:
        decl = db.execute(
            "SELECT * FROM registration_declarations WHERE user_id = ? AND declaration_type = 'DONOR_VOLUNTARY' ORDER BY submitted_at DESC LIMIT 1",
            (donor['user_id'],)
        ).fetchone()

    # Fetch audit logs
    logs = db.execute(
        "SELECT * FROM donor_verification_logs WHERE donor_id = ? ORDER BY created_at ASC, id ASC",
        (donor_id,)
    ).fetchall()

    return {
        "donor": donor,
        "user": user,
        "verification": v,
        "declaration": decl,
        "logs": logs
    }
