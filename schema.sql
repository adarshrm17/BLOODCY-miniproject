-- BLOODCY - Smart Blood Emergency Coordination System
-- Database Schema for SQLite3

PRAGMA foreign_keys = ON;

-- 1. Core Users Table (Authentication & Role Management)
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('donor', 'hospital', 'admin', 'medical_staff')),
    hospital_id INTEGER REFERENCES hospitals(id) ON DELETE SET NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 1b. Explicit Multi-Role Assignments (supports coordinator + medical_staff roles & hospital association)
CREATE TABLE IF NOT EXISTS user_roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('donor', 'hospital', 'admin', 'medical_staff')),
    hospital_id INTEGER,
    granted_by_user_id INTEGER,
    association_status TEXT NOT NULL DEFAULT 'APPROVED' CHECK (association_status IN ('APPROVED', 'SUSPENDED', 'REVOKED')),
    approved_by_user_id INTEGER,
    approved_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, role),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (hospital_id) REFERENCES hospitals(id) ON DELETE SET NULL,
    FOREIGN KEY (granted_by_user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (approved_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- 1c. Medical Staff Profiles (Created & Managed by Hospital Coordinator)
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

-- 1d. Hospital Staff Account Management Audit Log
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

-- 2. Donors Profile Table (Supports Multi-level Verification & Reward Points)
CREATE TABLE IF NOT EXISTS donors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')),
    phone TEXT NOT NULL,
    city TEXT NOT NULL,
    registration_status TEXT NOT NULL DEFAULT 'PENDING_VERIFICATION' CHECK (registration_status IN ('PENDING_VERIFICATION', 'ACTIVE', 'SUSPENDED')),
    verification_level INTEGER NOT NULL DEFAULT 1 CHECK (verification_level IN (1, 2, 3)),
    reward_points INTEGER NOT NULL DEFAULT 0,
    is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1)),
    signature_data TEXT, -- Base64 digital signature string
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- 3. Hospitals Profile Table (Medical Institution Registration & Authorization)
CREATE TABLE IF NOT EXISTS hospitals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    hospital_name TEXT NOT NULL,
    license_number TEXT UNIQUE,
    official_email TEXT,
    contact_person TEXT,
    phone TEXT NOT NULL,
    address TEXT NOT NULL,
    city TEXT,
    state TEXT,
    pin_code TEXT,
    latitude REAL DEFAULT 12.9667,
    longitude REAL DEFAULT 77.6000,
    registration_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (registration_status IN ('PENDING_REVIEW', 'APPROVED', 'REJECTED')),
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    signature_data TEXT, -- Authorized coordinator signature
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- 4. Emergency Blood Requests Table (Chronological Tracking & Escalation)
CREATE TABLE IF NOT EXISTS blood_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_code TEXT UNIQUE NOT NULL,
    hospital_id INTEGER NOT NULL,
    patient_id_code TEXT NOT NULL,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')),
    units_needed INTEGER NOT NULL DEFAULT 1,
    urgency_level TEXT NOT NULL CHECK (urgency_level IN ('CRITICAL', 'URGENT', 'STANDARD')),
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'OPEN', 'FULFILLED', 'ESCALATED', 'EXPIRED', 'CANCELLED', 'CLOSED')),
    current_escalation_stage INTEGER NOT NULL DEFAULT 1,
    last_escalated_at TIMESTAMP,
    notes TEXT,
    location_details TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP,
    FOREIGN KEY (hospital_id) REFERENCES hospitals(id) ON DELETE CASCADE
);

-- 5. Chronological Audit Trail & Escalation Logs
CREATE TABLE IF NOT EXISTS request_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    details TEXT,
    actor_id INTEGER,
    actor_role TEXT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE
);

-- 5b. Donor Responses Table (Objective 1 & 7)
CREATE TABLE IF NOT EXISTS donor_responses (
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
);

-- 5c. Automated Request Escalations History (Objective 2)
CREATE TABLE IF NOT EXISTS request_escalations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    escalation_level INTEGER NOT NULL,
    donors_targeted INTEGER NOT NULL DEFAULT 0,
    escalation_status TEXT NOT NULL CHECK (escalation_status IN ('TRIGGERED', 'COMPLETED', 'SKIPPED', 'HALTED')),
    notes TEXT,
    triggered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE
);

-- 5d. In-App Notifications for Donors (Objective 2 & 7)
CREATE TABLE IF NOT EXISTS request_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    donor_id INTEGER NOT NULL,
    escalation_level INTEGER NOT NULL DEFAULT 1,
    notification_type TEXT NOT NULL DEFAULT 'IN_APP' CHECK (notification_type IN ('IN_APP', 'SMS_SIMULATED', 'EMAIL_SIMULATED', 'BACKUP_ALERT')),
    delivery_status TEXT NOT NULL DEFAULT 'DELIVERED' CHECK (delivery_status IN ('DELIVERED', 'READ', 'FAILED')),
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    read_at TIMESTAMP,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(request_id, donor_id),
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE
);

-- 6. Backup Donors & Standby Mechanism (Objective 7)
CREATE TABLE IF NOT EXISTS backup_donors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    blood_group TEXT NOT NULL,
    standby_status TEXT NOT NULL DEFAULT 'STANDBY' CHECK (standby_status IN ('STANDBY', 'ACTIVATED', 'OFFLINE')),
    last_notified_at TIMESTAMP,
    UNIQUE(donor_id),
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE
);

-- 6b. Backup Donor Activation Records (Objective 7)
CREATE TABLE IF NOT EXISTS backup_activations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    ineligible_donor_id INTEGER NOT NULL,
    reason_category TEXT NOT NULL CHECK (reason_category IN (
        'LOW_HEMOGLOBIN', 'RECENT_MEDICATION', 'ELEVATED_BP',
        'VEIN_ACCESS_ISSUE', 'TEMPORARY_DEFERRAL', 'OTHER'
    )),
    notes TEXT,
    reported_by INTEGER NOT NULL,
    activated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    donors_alerted INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'COMPLETED', 'CANCELLED')),
    UNIQUE(request_id, ineligible_donor_id),
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
    FOREIGN KEY (ineligible_donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    FOREIGN KEY (reported_by) REFERENCES users(id) ON DELETE CASCADE
);

-- 6c. Demonstration Blood Banks & Stock (Objective 7)
CREATE TABLE IF NOT EXISTS blood_banks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    license_number TEXT,
    address TEXT NOT NULL,
    city TEXT NOT NULL,
    latitude REAL,
    longitude REAL,
    phone TEXT NOT NULL,
    email TEXT,
    operating_hours TEXT DEFAULT '24/7 Emergency Blood Desk',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    is_simulated INTEGER NOT NULL DEFAULT 1 CHECK (is_simulated IN (0, 1)),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS blood_bank_stock (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    blood_bank_id INTEGER NOT NULL,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')),
    units_available INTEGER NOT NULL DEFAULT 0,
    last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_simulated INTEGER NOT NULL DEFAULT 1 CHECK (is_simulated IN (0, 1)),
    UNIQUE(blood_bank_id, blood_group),
    FOREIGN KEY (blood_bank_id) REFERENCES blood_banks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_backup_donors_status ON backup_donors(standby_status, blood_group);
CREATE INDEX IF NOT EXISTS idx_blood_bank_stock_group ON blood_bank_stock(blood_group, units_available);
CREATE INDEX IF NOT EXISTS idx_backup_activations_req ON backup_activations(request_id);

-- 7. OBJECTIVE 5: Non-Monetary Donor Benefits, Points & Rewards System

-- 7a. Completed Donation Confirmations (Medical Staff Only)
-- Points ONLY awarded after medical staff explicitly confirm a completed donation.
CREATE TABLE IF NOT EXISTS donation_confirmations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    request_id INTEGER NOT NULL,
    confirmation_ref TEXT UNIQUE NOT NULL,         -- Unique reference code (e.g. CONF-2026-XXXX)
    confirmed_by_user_id INTEGER NOT NULL,          -- Must be medical_staff role
    doctor_name TEXT NOT NULL,
    donation_date TEXT NOT NULL,                    -- Date donation was actually completed
    units_donated INTEGER NOT NULL DEFAULT 1 CHECK (units_donated > 0),
    points_awarded INTEGER NOT NULL DEFAULT 0 CHECK (points_awarded >= 0),
    confirmation_status TEXT NOT NULL DEFAULT 'CONFIRMED' CHECK (
        confirmation_status IN ('CONFIRMED', 'REVOKED')
    ),
    notes TEXT,
    revoked_by_user_id INTEGER,
    revoked_at TIMESTAMP,
    revoke_reason TEXT,
    confirmed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(donor_id, request_id),                   -- One confirmation per donor per request
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
    FOREIGN KEY (confirmed_by_user_id) REFERENCES users(id) ON DELETE RESTRICT,
    FOREIGN KEY (revoked_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- 7b. Immutable Points Transaction Ledger
-- All wallet mutations happen only through this ledger; no direct balance edits permitted.
CREATE TABLE IF NOT EXISTS points_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    transaction_type TEXT NOT NULL CHECK (
        transaction_type IN ('DONATION_AWARD', 'REDEMPTION_DEBIT', 'REFUND_CREDIT', 'ADJUSTMENT_CREDIT', 'ADJUSTMENT_DEBIT')
    ),
    points INTEGER NOT NULL CHECK (points != 0),    -- Positive for credit, negative for debit
    balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
    description TEXT NOT NULL,
    related_confirmation_id INTEGER,                -- FK to donation_confirmations
    related_redemption_id INTEGER,                  -- FK to reward_redemptions (Objective 5)
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    FOREIGN KEY (related_confirmation_id) REFERENCES donation_confirmations(id) ON DELETE SET NULL
);

-- 7c. Rewards Catalogue
CREATE TABLE IF NOT EXISTS rewards_catalogue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reward_name TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('GOODIE', 'CERTIFICATE', 'HEALTH_COUPON')),
    points_required INTEGER NOT NULL CHECK (points_required > 0),
    stock_quantity INTEGER NOT NULL DEFAULT -1 CHECK (stock_quantity >= -1),   -- -1 = unlimited
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    is_demo INTEGER NOT NULL DEFAULT 1 CHECK (is_demo IN (0, 1)),
    demo_disclaimer TEXT DEFAULT 'Academic Demonstration Reward — not a real commercial offering.',
    created_by_user_id INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- 7d. Reward Redemption Records (Full Lifecycle)
CREATE TABLE IF NOT EXISTS reward_redemptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    redemption_ref TEXT UNIQUE NOT NULL,            -- e.g. RDM-2026-XXXX
    donor_id INTEGER NOT NULL,
    reward_id INTEGER NOT NULL,
    reward_name_snapshot TEXT NOT NULL,             -- Preserve name at time of redemption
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

-- 7e. Reward Management Audit Log
CREATE TABLE IF NOT EXISTS rewards_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,       -- e.g. 'REWARD_CREATED', 'REWARD_UPDATED', 'REDEMPTION_APPROVED', etc.
    target_type TEXT,           -- e.g. 'reward', 'redemption', 'confirmation'
    target_id INTEGER,
    details TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE RESTRICT
);

-- 8. Registration Declarations & E-Signature Audit Trail (Objective 4)
CREATE TABLE IF NOT EXISTS registration_declarations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    declaration_type TEXT NOT NULL CHECK (declaration_type IN ('DONOR_VOLUNTARY', 'HOSPITAL_INSTITUTIONAL')),
    declaration_version TEXT NOT NULL,
    declaration_text TEXT NOT NULL,
    signature_data TEXT NOT NULL,
    signer_name TEXT NOT NULL,
    ip_address TEXT,
    submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- 9. Multi-Level Donor Verifications (Objective 6)
CREATE TABLE IF NOT EXISTS donor_verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL UNIQUE,
    -- Step 1: Contact OTP Verification
    otp_verified INTEGER NOT NULL DEFAULT 0 CHECK (otp_verified IN (0, 1)),
    otp_verified_at TIMESTAMP,
    -- Step 2: Government ID Document Review
    id_status TEXT NOT NULL DEFAULT 'NOT_SUBMITTED' CHECK (id_status IN ('NOT_SUBMITTED', 'PENDING_REVIEW', 'VERIFIED', 'REJECTED')),
    id_document_type TEXT, -- 'NATIONAL_ID', 'PASSPORT', 'DRIVING_LICENSE', 'VOTER_ID'
    id_document_number TEXT,
    id_document_filename TEXT,
    id_submitted_at TIMESTAMP,
    id_reviewed_at TIMESTAMP,
    id_reviewer_id INTEGER,
    id_rejection_reason TEXT,
    -- Step 3: Registration Declaration & E-Signature Check (Objective 4 link)
    declaration_verified INTEGER NOT NULL DEFAULT 0 CHECK (declaration_verified IN (0, 1)),
    declaration_id INTEGER,
    -- Three-Level User-Facing Status Badge
    verification_badge TEXT NOT NULL DEFAULT 'UNVERIFIED' CHECK (verification_badge IN ('UNVERIFIED', 'VERIFIED', 'MEDICALLY_CONFIRMED')),
    -- Level 3 Medical Staff Confirmation (strictly authorized medical personnel)
    medical_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (medical_status IN ('PENDING_REVIEW', 'APPROVED', 'REJECTED', 'FURTHER_REVIEW_REQUIRED')),
    medical_decision_reason TEXT,
    medical_decided_at TIMESTAMP,
    medical_hospital_id INTEGER REFERENCES hospitals(id) ON DELETE SET NULL,
    medically_confirmed_at TIMESTAMP,
    medically_confirmed_by INTEGER,
    medical_reviewer_name TEXT,
    medical_notes TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    FOREIGN KEY (id_reviewer_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (medically_confirmed_by) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (declaration_id) REFERENCES registration_declarations(id) ON DELETE SET NULL
);

-- 10. Time-limited, Hashed OTP Storage (Objective 6)
CREATE TABLE IF NOT EXISTS donor_otps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    otp_hash TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'CONTACT_VERIFICATION',
    expires_at TIMESTAMP NOT NULL,
    attempts_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    resend_cooldown_until TIMESTAMP NOT NULL,
    is_used INTEGER NOT NULL DEFAULT 0 CHECK (is_used IN (0, 1)),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE
);

-- 11. Multi-Level Donor Verification Audit Trail (Objective 6)
CREATE TABLE IF NOT EXISTS donor_verification_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    event_type TEXT NOT NULL, -- 'OTP_SENT', 'OTP_VERIFIED', 'ID_SUBMITTED', 'ID_APPROVED', 'ID_REJECTED', 'MEDICAL_CONFIRMED', 'MEDICAL_REVOKED'
    actor_id INTEGER,
    actor_role TEXT,
    old_badge TEXT,
    new_badge TEXT,
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE
);

-- Indexes for performance and lookup
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_donors_blood_group ON donors(blood_group, is_available);
CREATE INDEX IF NOT EXISTS idx_requests_status ON blood_requests(status, blood_group);
CREATE INDEX IF NOT EXISTS idx_requests_code ON blood_requests(request_code);
CREATE INDEX IF NOT EXISTS idx_requests_hospital ON blood_requests(hospital_id);
CREATE INDEX IF NOT EXISTS idx_logs_request ON request_logs(request_id);
CREATE INDEX IF NOT EXISTS idx_donor_responses_req ON donor_responses(request_id);
CREATE INDEX IF NOT EXISTS idx_donor_responses_donor ON donor_responses(donor_id);
CREATE INDEX IF NOT EXISTS idx_escalations_request ON request_escalations(request_id);
CREATE INDEX IF NOT EXISTS idx_notifications_donor ON request_notifications(donor_id, is_read);
CREATE INDEX IF NOT EXISTS idx_notifications_request ON request_notifications(request_id);
CREATE INDEX IF NOT EXISTS idx_declarations_user ON registration_declarations(user_id);
CREATE INDEX IF NOT EXISTS idx_verifications_donor ON donor_verifications(donor_id);
CREATE INDEX IF NOT EXISTS idx_verifications_badge ON donor_verifications(verification_badge);
CREATE INDEX IF NOT EXISTS idx_otps_donor ON donor_otps(donor_id, is_used);
CREATE INDEX IF NOT EXISTS idx_verification_logs_donor ON donor_verification_logs(donor_id);

-- Objective 5 Indexes
CREATE INDEX IF NOT EXISTS idx_donation_confirmations_donor ON donation_confirmations(donor_id);
CREATE INDEX IF NOT EXISTS idx_donation_confirmations_request ON donation_confirmations(request_id);
CREATE INDEX IF NOT EXISTS idx_points_transactions_donor ON points_transactions(donor_id, created_at);
CREATE INDEX IF NOT EXISTS idx_rewards_catalogue_active ON rewards_catalogue(is_active, category);
CREATE INDEX IF NOT EXISTS idx_reward_redemptions_donor ON reward_redemptions(donor_id, status);
CREATE INDEX IF NOT EXISTS idx_reward_redemptions_status ON reward_redemptions(status);
CREATE INDEX IF NOT EXISTS idx_rewards_audit_log_actor ON rewards_audit_log(actor_user_id);

-- 12. Donation Completion Certificates (First Donation & Milestones 10/20/30/40/50)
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

-- =========================================================================
-- CENTRALIZED REAL-TIME IN-APP NOTIFICATION SYSTEM
-- =========================================================================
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

CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_dedup
    ON notifications(recipient_user_id, deduplication_key)
    WHERE deduplication_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_notifications_recipient_feed
    ON notifications(recipient_user_id, deleted_at, archived_at, is_read, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_notifications_category
    ON notifications(recipient_user_id, category, created_at DESC);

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
