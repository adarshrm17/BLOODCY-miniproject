"""
BLOODCY - Transactional Email Service
Uses standard-library smtplib with environment-configured SMTP credentials.
Never hardcodes credentials, never pretends emails were sent when unconfigured,
and never includes sensitive ID document images or full ID numbers in emails.
"""

from email.message import EmailMessage
import os
import smtplib
from flask import current_app, has_app_context


def _get_mail_settings():
    """Read SMTP settings dynamically from Flask config or environment variables."""
    cfg = current_app.config if has_app_context() else {}
    server = (os.environ.get('BLOODCY_MAIL_SERVER') or os.environ.get('MAIL_SERVER') or cfg.get('MAIL_SERVER') or '').strip()
    port = int(os.environ.get('BLOODCY_MAIL_PORT') or os.environ.get('MAIL_PORT') or cfg.get('MAIL_PORT') or 587)
    use_tls = str(os.environ.get('BLOODCY_MAIL_USE_TLS') or os.environ.get('MAIL_USE_TLS') or cfg.get('MAIL_USE_TLS', True)).lower() in ('1', 'true', 'yes')
    use_ssl = str(os.environ.get('BLOODCY_MAIL_USE_SSL') or os.environ.get('MAIL_USE_SSL') or cfg.get('MAIL_USE_SSL', False)).lower() in ('1', 'true', 'yes')
    username = (os.environ.get('BLOODCY_MAIL_USERNAME') or os.environ.get('MAIL_USERNAME') or cfg.get('MAIL_USERNAME') or '').strip()
    password = os.environ.get('BLOODCY_MAIL_PASSWORD') or os.environ.get('MAIL_PASSWORD') or cfg.get('MAIL_PASSWORD') or ''
    sender = (os.environ.get('BLOODCY_MAIL_SENDER') or os.environ.get('MAIL_DEFAULT_SENDER') or cfg.get('MAIL_DEFAULT_SENDER') or username or '').strip()
    test_backend = cfg.get('EMAIL_TEST_BACKEND') if has_app_context() else None
    return {
        'server': server,
        'port': port,
        'use_tls': use_tls,
        'use_ssl': use_ssl,
        'username': username,
        'password': password,
        'sender': sender,
        'test_backend': test_backend,
    }


def is_email_configured(settings=None):
    """Return True only when an SMTP server and sender (or test backend) are configured."""
    s = settings or _get_mail_settings()
    if callable(s.get('test_backend')):
        return True
    if not s['server'] or not s['sender']:
        return False
    if s['username'] and not s['password']:
        return False
    return True


def _log_email_event(db, donor_id, reviewer_id, event_type, note):
    """Record email delivery outcome in donor_verification_logs without exposing private content."""
    try:
        db.execute(
            """INSERT INTO donor_verification_logs (donor_id, event_type, actor_id, actor_role, notes)
               VALUES (?, ?, ?, 'system', ?)""",
            (donor_id, event_type, reviewer_id, note),
        )
        db.commit()
    except Exception:
        pass


def send_id_review_email(db, donor_id, reviewer_id, action, rejection_reason=None):
    """
    Send a privacy-preserving approval or rejection notification to the donor's registered email.
    Never attaches ID images, full ID numbers, or sensitive verification details.
    """
    donor = db.execute(
        """SELECT d.id, d.full_name, u.email
           FROM donors d
           JOIN users u ON d.user_id = u.id
           WHERE d.id = ?""",
        (donor_id,),
    ).fetchone()

    if not donor or not donor['email']:
        return {
            'sent': False,
            'status': 'NO_RECIPIENT',
            'message': 'Donor email address is unavailable.',
        }

    clean_action = (action or '').strip().upper()
    donor_name = donor['full_name'] or 'Donor'
    recipient_email = donor['email']

    if clean_action == 'APPROVE':
        subject = 'BLOODCY — Government ID Verification Approved'
        body = (
            f"Hello {donor_name},\n\n"
            "Your submitted government ID document has been reviewed and approved by a BLOODCY administrator.\n\n"
            "Please note: ID approval completes administrative identity review only. "
            "Final medical eligibility to donate blood is determined separately by authorized medical staff.\n\n"
            "You can view your current verification status anytime from your BLOODCY Donor Verification page.\n\n"
            "— BLOODCY Smart Blood Emergency Coordination System"
        )
    else:
        safe_reason = (rejection_reason or '').strip() or 'Document did not meet verification requirements.'
        subject = 'BLOODCY — Government ID Verification Rejected (Action Required)'
        body = (
            f"Hello {donor_name},\n\n"
            "Your submitted government ID document could not be approved during administrative review.\n\n"
            f"Recorded Reason: {safe_reason}\n\n"
            "Next Steps: Please sign in to your BLOODCY Donor Dashboard, open the Verification page, "
            "and submit a clear, corrected government ID document for review.\n\n"
            "— BLOODCY Smart Blood Emergency Coordination System"
        )

    settings = _get_mail_settings()
    if not is_email_configured(settings):
        _log_email_event(
            db,
            donor_id,
            reviewer_id,
            'ID_REVIEW_EMAIL_SKIPPED',
            f"Email notification skipped for {clean_action}: SMTP provider is not configured.",
        )
        return {
            'sent': False,
            'status': 'NOT_CONFIGURED',
            'message': 'Email notification not sent: SMTP email provider is not configured.',
        }

    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = settings['sender']
    msg['To'] = recipient_email
    msg.set_content(body)

    try:
        if callable(settings.get('test_backend')):
            settings['test_backend'](msg)
        elif settings['use_ssl']:
            with smtplib.SMTP_SSL(settings['server'], settings['port'], timeout=10) as smtp:
                if settings['username'] and settings['password']:
                    smtp.login(settings['username'], settings['password'])
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(settings['server'], settings['port'], timeout=10) as smtp:
                smtp.ehlo()
                if settings['use_tls']:
                    smtp.starttls()
                    smtp.ehlo()
                if settings['username'] and settings['password']:
                    smtp.login(settings['username'], settings['password'])
                smtp.send_message(msg)

        _log_email_event(
            db,
            donor_id,
            reviewer_id,
            'ID_REVIEW_EMAIL_SENT',
            f"ID review email ({clean_action}) delivered via configured mail provider.",
        )
        return {
            'sent': True,
            'status': 'SENT',
            'message': 'Notification email sent to registered donor email.',
        }
    except Exception as exc:
        _log_email_event(
            db,
            donor_id,
            reviewer_id,
            'ID_REVIEW_EMAIL_FAILED',
            f"Email delivery failed for {clean_action}: {type(exc).__name__}.",
        )
        return {
            'sent': False,
            'status': 'FAILED',
            'message': f"Email notification failed ({type(exc).__name__}).",
        }
