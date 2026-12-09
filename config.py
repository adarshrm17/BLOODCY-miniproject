import os


def _load_local_env():
    """Load key=value pairs from .env into os.environ without overwriting existing variables."""
    env_path = os.path.join(os.path.abspath(os.path.dirname(__file__)), '.env')
    if not os.path.isfile(env_path):
        return
    with open(env_path, 'r', encoding='utf-8') as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, val = line.split('=', 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)


_load_local_env()


class Config:
    """Base application configuration for BLOODCY."""
    # Base directory of the project
    BASE_DIR = os.path.abspath(os.path.dirname(__file__))
    
    # Secret key for session management and CSRF protection
    SECRET_KEY = os.environ.get('SECRET_KEY', 'bloodcy-dev-secret-key-2026-prototype')
    
    # SQLite Database configuration
    DATABASE = os.path.join(BASE_DIR, 'bloodcy.db')
    
    # Session cookie security settings
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    PERMANENT_SESSION_LIFETIME = 3600  # 1 hour session lifetime
    
    # Application metadata
    PROJECT_NAME = "BLOODCY — Smart Blood Emergency Coordination System"
    PROJECT_VERSION = "1.0.0-foundation"

    # Public base URL for QR certificate verification (falls back to localhost when unset)
    PUBLIC_BASE_URL = (os.environ.get('BLOODCY_PUBLIC_BASE_URL') or '').strip().rstrip('/')
    
    # External service architecture placeholders (no API keys required yet)
    MAPS_PROVIDER = os.environ.get('MAPS_PROVIDER', 'mock')
    SMS_GATEWAY = os.environ.get('SMS_GATEWAY', 'mock')
    EMAIL_GATEWAY = os.environ.get('EMAIL_GATEWAY', 'smtp' if (os.environ.get('BLOODCY_MAIL_SERVER') or os.environ.get('MAIL_SERVER')) else 'unconfigured')

    # SMTP Email Configuration (read strictly from environment variables; never hardcode credentials)
    MAIL_SERVER = (os.environ.get('BLOODCY_MAIL_SERVER') or os.environ.get('MAIL_SERVER') or '').strip()
    MAIL_PORT = int(os.environ.get('BLOODCY_MAIL_PORT') or os.environ.get('MAIL_PORT') or 587)
    MAIL_USE_TLS = (os.environ.get('BLOODCY_MAIL_USE_TLS') or os.environ.get('MAIL_USE_TLS') or 'true').lower() in ('1', 'true', 'yes')
    MAIL_USE_SSL = (os.environ.get('BLOODCY_MAIL_USE_SSL') or os.environ.get('MAIL_USE_SSL') or 'false').lower() in ('1', 'true', 'yes')
    MAIL_USERNAME = (os.environ.get('BLOODCY_MAIL_USERNAME') or os.environ.get('MAIL_USERNAME') or '').strip()
    MAIL_PASSWORD = os.environ.get('BLOODCY_MAIL_PASSWORD') or os.environ.get('MAIL_PASSWORD') or ''
    MAIL_DEFAULT_SENDER = (os.environ.get('BLOODCY_MAIL_SENDER') or os.environ.get('MAIL_DEFAULT_SENDER') or MAIL_USERNAME or '').strip()

    # Objective 2: Automated Escalation Configuration
    ESCALATION_WAITING_SECONDS = int(os.environ.get('ESCALATION_WAITING_SECONDS', 300))  # 5 minutes default
    MAX_ESCALATION_STAGE = int(os.environ.get('MAX_ESCALATION_STAGE', 3))
    ESCALATION_BATCH_SIZE = int(os.environ.get('ESCALATION_BATCH_SIZE', 5))
    AUTO_ESCALATION_ENABLED = os.environ.get('AUTO_ESCALATION_ENABLED', 'true').lower() in ('1', 'true', 'yes')
    ESCALATION_CHECK_INTERVAL_SECONDS = int(os.environ.get('ESCALATION_CHECK_INTERVAL_SECONDS', 60))

    # Objective 6: Multi-Level Donor Verification Configuration
    MINIMUM_DONOR_VERIFICATION_LEVEL = int(os.environ.get('MINIMUM_DONOR_VERIFICATION_LEVEL', 2))
    OTP_EXPIRY_MINUTES = int(os.environ.get('OTP_EXPIRY_MINUTES', 10))
    OTP_MAX_ATTEMPTS = int(os.environ.get('OTP_MAX_ATTEMPTS', 3))
    OTP_RESEND_COOLDOWN_SECONDS = int(os.environ.get('OTP_RESEND_COOLDOWN_SECONDS', 60))
    DEVELOPMENT_OTP_DELIVERY = False  # Only enabled in Development and Testing
    SEED_DEMO_DATA = False
    UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads', 'id_documents')
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB max file upload
    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'pdf'}

    # Objective 5: Non-Monetary Donor Points Policy
    POINTS_PER_UNIT_DONATED = int(os.environ.get('POINTS_PER_UNIT_DONATED', 100))
    POINTS_BONUS_CRITICAL_URGENCY = int(os.environ.get('POINTS_BONUS_CRITICAL_URGENCY', 50))
    POINTS_BONUS_URGENT = int(os.environ.get('POINTS_BONUS_URGENT', 25))
    POINTS_BONUS_RARE_BLOOD = int(os.environ.get('POINTS_BONUS_RARE_BLOOD', 50))   # For O-, AB-


class DevelopmentConfig(Config):
    DEBUG = True
    TESTING = False
    DEVELOPMENT_OTP_DELIVERY = True
    SEED_DEMO_DATA = True


class TestingConfig(Config):
    DEBUG = False
    TESTING = True
    DATABASE = os.path.join(Config.BASE_DIR, 'test_bloodcy.db')
    ESCALATION_WAITING_SECONDS = 0  # Default to zero for testing, configurable per test
    AUTO_ESCALATION_ENABLED = False
    DEVELOPMENT_OTP_DELIVERY = True
    SEED_DEMO_DATA = True
    OTP_RESEND_COOLDOWN_SECONDS = 0  # Allow immediate re-requests during fast test cycles if needed


class ProductionConfig(Config):
    DEBUG = False
    TESTING = False
    DEVELOPMENT_OTP_DELIVERY = False
    SEED_DEMO_DATA = False


config = {
    'development': DevelopmentConfig,
    'testing': TestingConfig,
    'production': ProductionConfig,
    'default': DevelopmentConfig
}
