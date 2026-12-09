import sqlite3
import os
from flask import g, current_app
from werkzeug.security import generate_password_hash

DEMO_SIGNATURE_DATA = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAK8AAAA8CAYAAACiWb4eAAAABHNCSVQICAgIfAhkiAAAAAlwSFlzAAALE"
    "wAACxMBAJqcGAAAAFFJREFUeJztwTEBAAAAwqD1T20ND6AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAD4G4uBAAETyZ7TAAAAAElFTkSuQmCC"
)

def get_db():
    """Retrieve or create a thread-local SQLite database connection."""
    if 'db' not in g:
        db_path = current_app.config['DATABASE']
        parent_dir = os.path.dirname(db_path)
        if parent_dir and not os.path.exists(parent_dir):
            os.makedirs(parent_dir, exist_ok=True)
            
        g.db = sqlite3.connect(
            db_path,
            detect_types=sqlite3.PARSE_DECLTYPES
        )
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON;")
    return g.db


def close_db(e=None):
    """Close the database connection at the end of the request."""
    db = g.pop('db', None)
    if db is not None:
        db.close()


def init_db(seed_demo=None):
    """Initialize database tables using schema.sql and seed fictional demonstration data if permitted."""
    db = get_db()

    # Pre-migration: check if old 4-column stub reward_redemptions exists and replace it
    try:
        cols = {r[1] for r in db.execute("PRAGMA table_info(reward_redemptions)").fetchall()}
        if cols and 'redemption_ref' not in cols:
            db.execute("DROP TABLE IF EXISTS reward_redemptions")
            db.commit()
    except Exception:
        pass

    schema_path = os.path.join(current_app.config['BASE_DIR'], 'schema.sql')
    with open(schema_path, 'r', encoding='utf-8') as f:
        db.executescript(f.read())

    # Objective 5: Safe dynamic migrations for new Objective 5 columns / tables
    _apply_objective5_migrations(db)

    # Certificate Feature: Safe migration for existing databases
    _apply_certificate_migrations(db)

    # Medical Staff <-> Hospital association migration
    _apply_medical_staff_migrations(db)

    # Objective 7: Ensure hospitals coordinates and donor_responses ineligibility columns exist on legacy DBs
    _apply_objective_7_migrations(db)

    # Multi-role assignments & Level 3 clinical verification status columns
    _apply_user_roles_and_level3_migrations(db)

    # Ensure demo rewards and blood banks exist
    from rewards import seed_demo_rewards
    seed_demo_rewards(db)
    seed_demo_blood_banks(db)

    if seed_demo is None:
        is_prod = (
            os.environ.get('FLASK_ENV') == 'production' or
            (current_app and current_app.config.get('ENV') == 'production') or
            (current_app and not current_app.config.get('DEBUG', False) and not current_app.config.get('TESTING', False))
        )
        seed_demo = (current_app.config.get('SEED_DEMO_DATA', False) if current_app else False) and not is_prod

    if seed_demo:
        seed_demonstration_data(db)

    db.commit()


def seed_demo_blood_banks(db):
    """Seed demonstration blood banks and stock if not already present."""
    try:
        cur = db.execute("SELECT COUNT(*) AS cnt FROM blood_banks")
        if cur.fetchone()['cnt'] > 0:
            return
    except Exception:
        return

    demo_banks = [
        ("City Central Blood Bank (Simulated)", "BB-BLR-01", "44 Brigade Road", "Bangalore", 12.9716, 77.6090, "+91 80 2558 1122", "info@citycentralbb.demo"),
        ("Red Cross Metro Blood Depot (Simulated)", "BB-BLR-02", "15 Race Course Road", "Bangalore", 12.9840, 77.5870, "+91 80 2226 8488", "depot@redcrossblr.demo"),
        ("Victoria Emergency Blood Reserve (Simulated)", "BB-BLR-03", "Victoria Hospital Campus, Fort", "Bangalore", 12.9620, 77.5750, "+91 80 2670 1150", "reserve@victoriaemerg.demo"),
        ("Rashtrotthana Blood Centre (Simulated)", "BB-BLR-04", "Kempegowda Nagar, Chamrajpet", "Bangalore", 12.9570, 77.5680, "+91 80 2661 2730", "desk@rashtrotthanabb.demo"),
        ("Eastside Regional Blood Bank (Simulated)", "BB-BLR-05", "Indiranagar 100ft Road", "Bangalore", None, None, "+91 80 2521 9900", "contact@eastsideregional.demo")
    ]

    for name, lic, addr, city, lat, lon, phone, email in demo_banks:
        db.execute(
            """INSERT INTO blood_banks (name, license_number, address, city, latitude, longitude, phone, email, is_active, is_simulated)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 1)""",
            (name, lic, addr, city, lat, lon, phone, email)
        )
        bb_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

        if lic == "BB-BLR-01":
            stocks = [('AB-', 2), ('O-', 3), ('A+', 5), ('B+', 4), ('O+', 6)]
        elif lic == "BB-BLR-02":
            stocks = [('O-', 4), ('AB-', 1), ('A-', 2), ('B-', 3)]
        elif lic == "BB-BLR-03":
            stocks = [('A+', 4), ('B+', 6), ('O+', 8), ('O-', 1)]
        elif lic == "BB-BLR-04":
            stocks = [('AB+', 5), ('A-', 1), ('B-', 2), ('O-', 2)]
        else:
            stocks = [('O-', 1), ('A+', 3), ('B+', 2)]

        for bg, qty in stocks:
            db.execute(
                """INSERT INTO blood_bank_stock (blood_bank_id, blood_group, units_available, is_simulated)
                   VALUES (?, ?, ?, 1)""",
                (bb_id, bg, qty)
            )
    db.commit()


def _apply_objective5_migrations(db):
    """
    Safe dynamic migrations for Objective 5.
    Adds tables and columns that may not exist in older databases without resetting data.
    """
    existing_tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

    # Ensure new Objective 5 tables exist (schema.sql DROP + CREATE handles reward_redemptions replacement)
    new_tables = ['donation_confirmations', 'points_transactions', 'rewards_catalogue', 'rewards_audit_log']
    for t in new_tables:
        if t not in existing_tables:
            # Tables are created by schema.sql executescript above; this is a safety re-check
            pass

    # Ensure reward_redemptions has new columns (old schema had only donor_id, reward_title, points_spent, redeemed_at)
    # The DROP TABLE IF EXISTS in schema.sql will have handled this for fresh installs.
    # For existing live databases that may not have been reset, check for the new 'redemption_ref' column:
    try:
        db.execute("SELECT redemption_ref FROM reward_redemptions LIMIT 1")
    except Exception:
        # Old table exists — migrate it
        db.executescript("""
            ALTER TABLE reward_redemptions RENAME TO reward_redemptions_legacy;
            CREATE TABLE IF NOT EXISTS reward_redemptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                redemption_ref TEXT UNIQUE NOT NULL,
                donor_id INTEGER NOT NULL,
                reward_id INTEGER NOT NULL,
                reward_name_snapshot TEXT NOT NULL,
                points_deducted INTEGER NOT NULL CHECK (points_deducted > 0),
                status TEXT NOT NULL DEFAULT 'PENDING' CHECK (
                    status IN ('PENDING', 'APPROVED', 'REJECTED', 'FULFILLED', 'CANCELLED')
                ),
                rejection_reason TEXT,
                admin_notes TEXT,
                reviewed_by_user_id INTEGER,
                reviewed_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
                FOREIGN KEY (reward_id) REFERENCES rewards_catalogue(id) ON DELETE RESTRICT,
                FOREIGN KEY (reviewed_by_user_id) REFERENCES users(id) ON DELETE SET NULL
            );
        """)


def _apply_certificate_migrations(db):
    """Ensure donation_certificates and certificate_audit_log tables/indexes exist on existing DBs."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS donation_certificates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            certificate_id TEXT UNIQUE NOT NULL,
            donor_id INTEGER NOT NULL,
            certificate_type TEXT NOT NULL CHECK (certificate_type IN ('FIRST_DONATION', 'MILESTONE')),
            milestone_count INTEGER CHECK (
                (certificate_type = 'FIRST_DONATION' AND milestone_count IS NULL) OR
                (certificate_type = 'MILESTONE' AND milestone_count IN (10, 20, 30, 40, 50))
            ),
            confirmation_id INTEGER NOT NULL,
            confirmation_ref TEXT NOT NULL,
            issued_by_user_id INTEGER NOT NULL,
            issued_by_name TEXT NOT NULL,
            hospital_name TEXT NOT NULL,
            blood_bank_name TEXT NOT NULL,
            donation_date TEXT NOT NULL,
            issue_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'VALID' CHECK (status IN ('VALID', 'REVOKED')),
            revoked_by_user_id INTEGER,
            revoked_at TIMESTAMP,
            revoke_reason TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(confirmation_id, certificate_type),
            FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
            FOREIGN KEY (confirmation_id) REFERENCES donation_confirmations(id) ON DELETE RESTRICT,
            FOREIGN KEY (issued_by_user_id) REFERENCES users(id) ON DELETE RESTRICT,
            FOREIGN KEY (revoked_by_user_id) REFERENCES users(id) ON DELETE SET NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_cert_unique_first
            ON donation_certificates(donor_id)
            WHERE certificate_type = 'FIRST_DONATION' AND status = 'VALID';
        CREATE UNIQUE INDEX IF NOT EXISTS idx_cert_unique_milestone
            ON donation_certificates(donor_id, milestone_count)
            WHERE certificate_type = 'MILESTONE' AND status = 'VALID';
        CREATE INDEX IF NOT EXISTS idx_cert_donor ON donation_certificates(donor_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_cert_code ON donation_certificates(certificate_id);
        CREATE TABLE IF NOT EXISTS certificate_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            certificate_id_fk INTEGER NOT NULL,
            certificate_code TEXT NOT NULL,
            actor_user_id INTEGER NOT NULL,
            actor_role TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (certificate_id_fk) REFERENCES donation_certificates(id) ON DELETE CASCADE,
            FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE RESTRICT
        );
    """)


def _apply_medical_staff_migrations(db):
    """Safely add users.hospital_id, upgrade users role CHECK constraint if needed, and link demo medical_staff."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(users)").fetchall()}
    if 'hospital_id' not in cols:
        db.execute("ALTER TABLE users ADD COLUMN hospital_id INTEGER REFERENCES hospitals(id) ON DELETE SET NULL")
        db.commit()

    # Upgrade legacy users table CHECK constraint if it predates 'medical_staff'
    tbl_row = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
    if tbl_row and "'medical_staff'" not in (tbl_row['sql'] or ''):
        db.execute("PRAGMA foreign_keys = OFF;")
        db.executescript("""
            CREATE TABLE users_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('donor', 'hospital', 'admin', 'medical_staff')),
                hospital_id INTEGER REFERENCES hospitals(id) ON DELETE SET NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO users_new (id, email, password_hash, role, hospital_id, created_at)
            SELECT id, email, password_hash, role, hospital_id, created_at FROM users;
            DROP TABLE users;
            ALTER TABLE users_new RENAME TO users;
            CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
        """)
        db.execute("PRAGMA foreign_keys = ON;")
        db.commit()

    # Ensure demo medical staff user exists in dev/test DBs and is assigned to first hospital
    try:
        is_prod = (
            os.environ.get('FLASK_ENV') == 'production' or
            (current_app and current_app.config.get('ENV') == 'production') or
            (current_app and not current_app.config.get('DEBUG', False) and not current_app.config.get('TESTING', False))
        )
        if not is_prod:
            hosp = db.execute("SELECT id FROM hospitals WHERE hospital_name LIKE '%St. Jude%' ORDER BY id ASC LIMIT 1").fetchone()
            if not hosp:
                hosp = db.execute("SELECT id FROM hospitals ORDER BY id ASC LIMIT 1").fetchone()
            if hosp:
                staff = db.execute("SELECT id, hospital_id FROM users WHERE email = 'dr.kapoor@stjude.bloodcy.demo'").fetchone()
                if not staff:
                    pwd_hash = generate_password_hash("Bloodcy@2026")
                    db.execute(
                        "INSERT INTO users (email, password_hash, role, hospital_id) VALUES (?, ?, 'medical_staff', ?)",
                        ("dr.kapoor@stjude.bloodcy.demo", pwd_hash, hosp['id'])
                    )
                elif staff['hospital_id'] is None:
                    db.execute("UPDATE users SET hospital_id = ? WHERE id = ?", (hosp['id'], staff['id']))
                db.commit()
    except Exception:
        pass


def _apply_objective_7_migrations(db):
    """Ensure hospitals.latitude/longitude and donor_responses ineligibility columns/CHECK exist on legacy DBs."""
    try:
        hosp_cols = {r[1] for r in db.execute("PRAGMA table_info(hospitals)").fetchall()}
        if 'latitude' not in hosp_cols:
            db.execute("ALTER TABLE hospitals ADD COLUMN latitude REAL DEFAULT 12.9667")
        if 'longitude' not in hosp_cols:
            db.execute("ALTER TABLE hospitals ADD COLUMN longitude REAL DEFAULT 77.6000")
        db.commit()
    except Exception:
        db.rollback()

    try:
        dr_cols = {r[1] for r in db.execute("PRAGMA table_info(donor_responses)").fetchall()}
        dr_sql_row = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='donor_responses'"
        ).fetchone()
        dr_sql = dr_sql_row[0] if dr_sql_row and dr_sql_row[0] else ''
        if 'ineligible_reason' not in dr_cols or 'INELIGIBLE_ON_ARRIVAL' not in dr_sql:
            db.execute("PRAGMA foreign_keys = OFF")
            db.execute("DROP TABLE IF EXISTS donor_responses_new")
            db.execute("""
                CREATE TABLE donor_responses_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id INTEGER NOT NULL,
                    donor_id INTEGER NOT NULL,
                    response TEXT NOT NULL CHECK (response IN ('ACCEPT', 'DECLINE', 'UNAVAILABLE', 'INELIGIBLE_ON_ARRIVAL')),
                    response_notes TEXT,
                    responded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    ineligible_reason TEXT,
                    ineligible_notes TEXT,
                    ineligible_reported_at TIMESTAMP,
                    ineligible_reported_by INTEGER,
                    UNIQUE(request_id, donor_id),
                    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
                    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
                    FOREIGN KEY (ineligible_reported_by) REFERENCES users(id) ON DELETE SET NULL
                )
            """)
            db.execute("""
                INSERT INTO donor_responses_new (id, request_id, donor_id, response, response_notes, responded_at)
                SELECT id, request_id, donor_id, response, response_notes, responded_at FROM donor_responses
            """)
            db.execute("DROP TABLE donor_responses")
            db.execute("ALTER TABLE donor_responses_new RENAME TO donor_responses")
            db.commit()
            db.execute("PRAGMA foreign_keys = ON")
    except Exception:
        db.rollback()
        try:
            db.execute("PRAGMA foreign_keys = ON")
        except Exception:
            pass


def _apply_user_roles_and_level3_migrations(db):
    """Create user_roles table, backfill existing users, and add Level 3 clinical status columns."""
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS user_roles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('donor', 'hospital', 'admin', 'medical_staff')),
                hospital_id INTEGER,
                granted_by_user_id INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, role),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (hospital_id) REFERENCES hospitals(id) ON DELETE SET NULL,
                FOREIGN KEY (granted_by_user_id) REFERENCES users(id) ON DELETE SET NULL
            );
        """)
        # Add is_active to users if missing
        user_cols = {r[1] for r in db.execute("PRAGMA table_info(users)").fetchall()}
        if 'is_active' not in user_cols:
            db.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")

        # Add hospital association metadata to user_roles if missing
        ur_cols = {r[1] for r in db.execute("PRAGMA table_info(user_roles)").fetchall()}
        if 'association_status' not in ur_cols:
            db.execute("ALTER TABLE user_roles ADD COLUMN association_status TEXT NOT NULL DEFAULT 'APPROVED'")
        if 'approved_by_user_id' not in ur_cols:
            db.execute("ALTER TABLE user_roles ADD COLUMN approved_by_user_id INTEGER")
        if 'approved_at' not in ur_cols:
            db.execute("ALTER TABLE user_roles ADD COLUMN approved_at TIMESTAMP")

        # Add optional institutional fields to hospitals if missing
        hosp_cols = {r[1] for r in db.execute("PRAGMA table_info(hospitals)").fetchall()}
        if 'official_email' not in hosp_cols:
            db.execute("ALTER TABLE hospitals ADD COLUMN official_email TEXT")
        if 'state' not in hosp_cols:
            db.execute("ALTER TABLE hospitals ADD COLUMN state TEXT")
        if 'pin_code' not in hosp_cols:
            db.execute("ALTER TABLE hospitals ADD COLUMN pin_code TEXT")

        # Ensure medical_staff_profiles and hospital_staff_audit_log tables exist
        db.execute("""
            CREATE TABLE IF NOT EXISTS medical_staff_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE,
                hospital_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                phone TEXT,
                designation TEXT NOT NULL,
                registration_number TEXT,
                department TEXT,
                declaration_accepted INTEGER NOT NULL DEFAULT 1 CHECK (declaration_accepted IN (0, 1)),
                created_by_coordinator_id INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (hospital_id) REFERENCES hospitals(id) ON DELETE CASCADE,
                FOREIGN KEY (created_by_coordinator_id) REFERENCES users(id) ON DELETE SET NULL
            );
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS hospital_staff_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hospital_id INTEGER NOT NULL,
                staff_user_id INTEGER NOT NULL,
                actor_user_id INTEGER NOT NULL,
                action_type TEXT NOT NULL CHECK (action_type IN ('STAFF_CREATED', 'STAFF_UPDATED', 'STAFF_ACTIVATED', 'STAFF_DEACTIVATED', 'STAFF_APPROVED')),
                details TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (hospital_id) REFERENCES hospitals(id) ON DELETE CASCADE,
                FOREIGN KEY (staff_user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            );
        """)

        # Backfill primary role from users
        db.execute("""
            INSERT OR IGNORE INTO user_roles (user_id, role, hospital_id, association_status)
            SELECT u.id, u.role,
                   COALESCE(u.hospital_id, (SELECT h.id FROM hospitals h WHERE h.user_id = u.id LIMIT 1)),
                   'APPROVED'
            FROM users u
        """)
        # Backfill users.hospital_id for hospital coordinators whose hospital_id was NULL
        db.execute("""
            UPDATE users
            SET hospital_id = (SELECT h.id FROM hospitals h WHERE h.user_id = users.id LIMIT 1)
            WHERE role = 'hospital' AND hospital_id IS NULL
              AND EXISTS (SELECT 1 FROM hospitals h WHERE h.user_id = users.id)
        """)
        # Ensure existing separate medical_staff accounts have a profile row if missing
        db.execute("""
            INSERT OR IGNORE INTO medical_staff_profiles (
                user_id, hospital_id, full_name, designation, department, declaration_accepted
            )
            SELECT u.id,
                   COALESCE(u.hospital_id, (SELECT ur.hospital_id FROM user_roles ur WHERE ur.user_id = u.id AND ur.role = 'medical_staff' LIMIT 1)),
                   CASE
                       WHEN u.email = 'dr.kapoor@stjude.bloodcy.demo' THEN 'Dr. Kapoor'
                       ELSE substr(u.email, 1, instr(u.email, '@') - 1)
                   END,
                   'Medical Officer',
                   'Blood Bank & Transfusion Medicine',
                   1
            FROM users u
            WHERE u.role = 'medical_staff'
              AND COALESCE(u.hospital_id, (SELECT ur.hospital_id FROM user_roles ur WHERE ur.user_id = u.id AND ur.role = 'medical_staff' LIMIT 1)) IS NOT NULL
        """)
        db.commit()
    except Exception:
        db.rollback()

    try:
        db.execute("""
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipient_user_id INTEGER NOT NULL,
                recipient_role TEXT NOT NULL CHECK (recipient_role IN ('donor', 'hospital', 'medical_staff', 'admin')),
                hospital_id INTEGER,
                event_type TEXT NOT NULL,
                category TEXT NOT NULL CHECK (category IN (
                    'REQUESTS', 'VERIFICATION', 'DONATIONS', 'REWARDS', 'CERTIFICATES', 'STAFF', 'SYSTEM'
                )),
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'NORMAL' CHECK (priority IN ('NORMAL', 'IMPORTANT', 'URGENT')),
                related_entity_type TEXT,
                related_entity_id INTEGER,
                navigation_target TEXT,
                deduplication_key TEXT,
                is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
                read_at TIMESTAMP,
                archived_at TIMESTAMP,
                deleted_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (recipient_user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (hospital_id) REFERENCES hospitals(id) ON DELETE SET NULL
            );
        """)
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_dedup
                ON notifications(recipient_user_id, deduplication_key)
                WHERE deduplication_key IS NOT NULL;
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_notifications_recipient_feed
                ON notifications(recipient_user_id, deleted_at, archived_at, is_read, created_at DESC);
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_notifications_category
                ON notifications(recipient_user_id, category, created_at DESC);
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS notification_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                notification_id INTEGER,
                recipient_user_id INTEGER,
                actor_user_id INTEGER,
                action TEXT NOT NULL CHECK (action IN ('CREATED', 'READ', 'READ_ALL', 'ARCHIVED', 'DELETED', 'DELIVERY_ERROR')),
                event_type TEXT,
                details TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (notification_id) REFERENCES notifications(id) ON DELETE SET NULL,
                FOREIGN KEY (recipient_user_id) REFERENCES users(id) ON DELETE SET NULL,
                FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            );
        """)
        db.commit()
    except Exception:
        db.rollback()

    try:
        dv_cols = {r[1] for r in db.execute("PRAGMA table_info(donor_verifications)").fetchall()}
        if 'medical_status' not in dv_cols:
            db.execute("ALTER TABLE donor_verifications ADD COLUMN medical_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW'")
        if 'medical_decision_reason' not in dv_cols:
            db.execute("ALTER TABLE donor_verifications ADD COLUMN medical_decision_reason TEXT")
        if 'medical_decided_at' not in dv_cols:
            db.execute("ALTER TABLE donor_verifications ADD COLUMN medical_decided_at TIMESTAMP")
        if 'medical_hospital_id' not in dv_cols:
            db.execute("ALTER TABLE donor_verifications ADD COLUMN medical_hospital_id INTEGER")
        # Backfill existing Level 3 confirmed rows
        db.execute("""
            UPDATE donor_verifications
            SET medical_status = 'APPROVED',
                medical_decided_at = COALESCE(medical_decided_at, medically_confirmed_at),
                medical_decision_reason = COALESCE(medical_decision_reason, medical_notes)
            WHERE verification_badge = 'MEDICALLY_CONFIRMED'
              AND medically_confirmed_at IS NOT NULL
              AND (medical_status IS NULL OR medical_status = 'PENDING_REVIEW')
        """)
        db.commit()
    except Exception:
        db.rollback()


def seed_demonstration_data(db):
    """Insert fictional demo users matching the Stitch prototype preset credentials."""
    cur = db.execute("SELECT COUNT(*) AS cnt FROM users")
    if cur.fetchone()['cnt'] > 0:
        return  # Data already seeded

    default_pwd_hash = generate_password_hash("Bloodcy@2026")

    # 1. Demo Donor
    db.execute(
        "INSERT INTO users (email, password_hash, role) VALUES (?, ?, ?)",
        ("arjun.mehta@donor.bloodcy.demo", default_pwd_hash, "donor")
    )
    donor_user_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']
    db.execute(
        """INSERT INTO donors (user_id, full_name, blood_group, phone, city, registration_status, verification_level, reward_points, is_available, signature_data)
           VALUES (?, ?, ?, ?, ?, 'ACTIVE', 2, 450, 1, ?)""",
        (donor_user_id, "Arjun Mehta", "O-", "+91 98765 43210", "Bangalore", DEMO_SIGNATURE_DATA)
    )
    donor_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

    # Donor Declaration Audit Record
    db.execute(
        """INSERT INTO registration_declarations (user_id, declaration_type, declaration_version, declaration_text, signature_data, signer_name, ip_address)
           VALUES (?, 'DONOR_VOLUNTARY', 'v1.0-donor-voluntary',
                   'I confirm that the details provided are accurate, that my blood donation is strictly voluntary and non-monetary, and that final medical eligibility will be determined by qualified hospital medical staff.',
                   ?, 'Arjun Mehta', '127.0.0.1')""",
        (donor_user_id, DEMO_SIGNATURE_DATA)
    )
    decl_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

    # Objective 6: Multi-Level Donor Verification record for Arjun Mehta
    # Fictional educational preview record - NOT a real clinical determination
    db.execute(
        """INSERT INTO donor_verifications 
           (donor_id, otp_verified, otp_verified_at, id_status, id_document_type, id_document_number, 
            id_submitted_at, id_reviewed_at, declaration_verified, declaration_id, verification_badge, 
            medically_confirmed_at, medical_reviewer_name, medical_notes)
           VALUES (?, 1, CURRENT_TIMESTAMP, 'VERIFIED', 'NATIONAL_ID', 'NAT-4410-BLR', 
                   CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 1, ?, 'MEDICALLY_CONFIRMED', 
                   CURRENT_TIMESTAMP, 'Dr. S. Kapoor (MD)', '[DEMO PREVIEW - Fictional demonstration record for educational preview; not clinical authorization] Medically screened and confirmed active eligible for emergency coordination.')""",
        (donor_id, decl_id)
    )
    db.execute("UPDATE donors SET verification_level = 3 WHERE id = ?", (donor_id,))

    # 2. Demo Hospital Coordinator
    db.execute(
        "INSERT INTO users (email, password_hash, role) VALUES (?, ?, ?)",
        ("coordinator@stjude.bloodcy.demo", default_pwd_hash, "hospital")
    )
    hosp_user_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']
    db.execute(
        """INSERT INTO hospitals (user_id, hospital_name, license_number, contact_person, phone, address, city, registration_status, is_verified, signature_data)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'APPROVED', 1, ?)""",
        (hosp_user_id, "St. Jude Memorial Hospital", "HOSP-BLR-2026-9812", "Dr. Elena Vance", "+91 80 2345 6789", "12 Richmond Road", "Bangalore", DEMO_SIGNATURE_DATA)
    )
    hospital_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']

    # Hospital Declaration Audit Record
    db.execute(
        """INSERT INTO registration_declarations (user_id, declaration_type, declaration_version, declaration_text, signature_data, signer_name, ip_address)
           VALUES (?, 'HOSPITAL_INSTITUTIONAL', 'v1.0-hospital-institutional',
                   'I certify that this facility is an authorized medical institution and will conduct all donor medical eligibility screenings under qualified medical personnel.',
                   ?, 'Dr. Elena Vance', '127.0.0.1')""",
        (hosp_user_id, DEMO_SIGNATURE_DATA)
    )

    # 3. Demo Administrator
    db.execute(
        "INSERT INTO users (email, password_hash, role) VALUES (?, ?, ?)",
        ("admin@bloodcy.demo", default_pwd_hash, "admin")
    )

    # 3b. Demo Authorized Medical Staff (Clinical Reviewer assigned to St. Jude Memorial Hospital)
    db.execute(
        "INSERT INTO users (email, password_hash, role, hospital_id) VALUES (?, ?, ?, ?)",
        ("dr.kapoor@stjude.bloodcy.demo", default_pwd_hash, "medical_staff", hospital_id)
    )

    # 4. Fictional active blood request for demonstration (Objective 1 & 2)
    db.execute(
        """INSERT INTO blood_requests (request_code, hospital_id, patient_id_code, blood_group, units_needed, urgency_level, status, current_escalation_stage, last_escalated_at, notes, location_details)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?)""",
        ("REQ-2026-0842", hospital_id, "PAT-EMERG-8812", "O-", 2, "CRITICAL", "OPEN", 1, "Immediate blood requirement for emergency trauma surgery.", "Emergency Trauma Unit Desk B")
    )
    req_id = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']
    
    db.execute(
        """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
           VALUES (?, ?, ?, ?, ?)""",
        (req_id, "REQUEST_CREATED", "Dr. Elena Vance dispatched Critical request for 2 units of O-.", hosp_user_id, "hospital")
    )
    db.execute(
        """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
           VALUES (?, ?, ?, ?, ?)""",
        (req_id, "DONORS_NOTIFIED", "3 Medically Confirmed O- donors within 5 km alerted (simulated).", hosp_user_id, "hospital")
    )
    db.execute(
        """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
           VALUES (?, ?, ?, ?, ?)""",
        (req_id, "DONOR_RESPONDED", "Arjun Mehta (O-) clicked YES. Awaiting 1 additional donor.", donor_user_id, "donor")
    )

    # Initial demo donor response
    db.execute(
        """INSERT INTO donor_responses (request_id, donor_id, response, response_notes)
           VALUES (?, ?, ?, ?)""",
        (req_id, donor_id, "ACCEPT", "Available immediately. ETA 15 mins.")
    )

    # Demo Escalation record (Objective 2)
    db.execute(
        """INSERT INTO request_escalations (request_id, escalation_level, donors_targeted, escalation_status, notes)
           VALUES (?, 1, 3, 'TRIGGERED', 'Initial Stage 1 primary donor alert dispatched.')""",
        (req_id,)
    )

    # Demo in-app notification for donor (Objective 2)
    db.execute(
        """INSERT INTO request_notifications (request_id, donor_id, escalation_level, notification_type, delivery_status, is_read, title, message)
           VALUES (?, ?, 1, 'IN_APP', 'DELIVERED', 0, 'Emergency Blood Request: O-', 'Critical urgency: St. Jude Regional Medical Center requires 2 units of O- blood.')""",
        (req_id, donor_id)
    )

    # Historical completed request
    db.execute(
        """INSERT INTO blood_requests (request_code, hospital_id, patient_id_code, blood_group, units_needed, urgency_level, status, current_escalation_stage, notes, location_details)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("REQ-2026-0834", hospital_id, "PAT-GEN-7719", "B+", 1, "URGENT", "FULFILLED", 1, "Elective transfusion requirement fulfilled.", "Surgery Ward 3")
    )
    req_id_past = db.execute("SELECT last_insert_rowid() AS id").fetchone()['id']
    db.execute(
        """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
           VALUES (?, ?, ?, ?, ?)""",
        (req_id_past, "REQUEST_CREATED", "Blood request created for 1 unit of B+.", hosp_user_id, "hospital")
    )
    db.execute(
        """INSERT INTO request_logs (request_id, event_type, details, actor_id, actor_role)
           VALUES (?, ?, ?, ?, ?)""",
        (req_id_past, "REQUEST_FULFILLED", "Units received and verified at hospital blood desk.", hosp_user_id, "hospital")
    )

    # 5. Standby Backup Donor record
    db.execute(
        """INSERT INTO backup_donors (donor_id, blood_group, standby_status)
           VALUES (?, ?, ?)""",
        (donor_id, "O-", "STANDBY")
    )

    # 5b. Objective 5: Seed demo rewards catalogue (academic demonstration items only)
    from rewards import seed_demo_rewards
    seed_demo_rewards(db, admin_user_id=None)

    # 6. Objective 7: Demonstration Blood Banks and Simulated Stock (idempotent)
    seed_demo_blood_banks(db)


def init_app(app):
    """Register database teardown and custom Flask CLI command."""
    app.teardown_appcontext(close_db)
    
    @app.cli.command('init-db')
    def init_db_command():
        """Clear existing data and create new tables."""
        init_db(seed_demo=True)
        print("Initialized the SQLite database with BLOODCY schema and demonstration data.")
