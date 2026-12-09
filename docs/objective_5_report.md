# BLOODCY – Objective 5: Non-Monetary Donor Benefits, Points and Rewards Redemption System
## Comprehensive Implementation, Security & Verification Report

**Project:** BLOODCY – Smart Blood Emergency Coordination System  
**Objective:** Objective 5 – Non-Monetary Donor Benefits, Points and Rewards Redemption System  
**Implementation Directory:** `C:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep\`  
**Date of Audit & Certification:** 2026-11-28  
**Status:** FULLY IMPLEMENTED & CERTIFIED (100% Tests Passing Across Objectives 1–7)

---

## 1. Executive Summary & Objective Requirement

The official requirement for Objective 5 states:
> *"Implement a non-monetary donor benefits system that lets donors redeem points from confirmed donations for goodies, certificates and health check-up coupons, encouraging repeat participation while preserving voluntary, unpaid donation."*

The implementation of Objective 5 strictly adheres to the core ethical and legal framework governing blood donation in India (National Blood Transfusion Council and Drugs & Cosmetics Act):
1. **Voluntary, Unpaid Blood Donation Safeguards:** Points and rewards are strictly non-monetary recognition benefits. No cash payments, financial remuneration, or commercial incentives are offered or possible.
2. **Clinical Medical Staff Gate:** Points are **only** awarded after an explicitly verified, completed blood donation confirmed by licensed medical staff (`role = 'medical_staff'`). Accepting an emergency alert, registering, being placed on standby, or incomplete donations never award points.
3. **Immutable Double-Entry Ledger:** All points awarded, deducted, or refunded are tracked via an append-only transaction ledger (`points_transactions`) with database-level `CHECK (balance_after >= 0)` constraints.
4. **Three Recognition Categories:** Goodies (merchandise like donor pins, bottles, mugs), Official Certificates (recognition certificates, badges), and Health Check-up Coupons (subsidized preventive lab tests).
5. **Clear Academic Demonstration Labelling:** All rewards in the catalogue are explicitly marked with `is_demo = 1` and carry mandatory non-monetary disclaimers.

---

## 2. Inspection Summary: Baseline vs. New Implementation

Prior to implementing Objective 5, the codebase was inspected:
- **Existing User Roles:** `donor`, `hospital`, `admin`, `medical_staff` (implemented in Objective 6).
- **Existing Donor Points Column:** `donors.reward_points` existed in `schema.sql` (default 0), but lacked an audit ledger, confirmation rules, or authorization gates.
- **Existing Legacy Table:** A stub `reward_redemptions` table existed with 4 columns (`donor_id`, `reward_title`, `points_spent`, `redeemed_at`) lacking status, audit fields, stock tracking, or refund handling.
- **Missing Infrastructure:** No table existed for tracking clinical donation confirmations, no points transaction ledger existed, no catalogue table existed, and no administrative approval lifecycle existed.

**What was added:**
- 5 new relational database tables (`donation_confirmations`, `points_transactions`, `rewards_catalogue`, `reward_redemptions`, `rewards_audit_log`).
- Complete business logic engine in `bloodcy_prep/rewards.py`.
- REST API endpoints in `bloodcy_prep/routes/rewards.py`.
- Modern, accessible donor rewards wallet & redemption UI in `bloodcy_prep/templates/donor-rewards.html`.
- Administrator redemption approval, catalogue management, and clinical confirmation audit UI in `bloodcy_prep/templates/administrator-dashboard.html`.
- Automated test suite in `bloodcy_prep/test_objective_5.py` (26 test cases).

---

## 3. Files Created and Modified

All modifications were strictly confined to `bloodcy_prep/`. The original `bloodcy/` directory was left completely untouched.

| File Path | Action | Description |
|---|---|---|
| `bloodcy_prep/schema.sql` | Modified | Added 5 Objective 5 tables, updated `reward_redemptions`, added composite indexes. |
| `bloodcy_prep/config.py` | Modified | Configured points policy constants (`POINTS_PER_UNIT_DONATED`, urgency bonuses, rare blood bonuses). |
| `bloodcy_prep/rewards.py` | Created | Core business logic: clinical confirmation, wallet calculation, catalogue, redemption lifecycle, refunds, demo seed data. |
| `bloodcy_prep/routes/rewards.py` | Created | API endpoints for clinical confirmation, wallet retrieval, redemption submission, and admin management. |
| `bloodcy_prep/routes/main.py` | Modified | Updated `donor_rewards()` and `admin_dashboard()` to pass live rewards and confirmation data. |
| `bloodcy_prep/db.py` | Modified | Added `_apply_objective5_migrations()` and seeded demo rewards on startup. |
| `bloodcy_prep/app.py` | Modified | Registered `rewards_bp` blueprint under `/api`. |
| `bloodcy_prep/templates/donor-rewards.html` | Modified | Live Jinja2 template with wallet stats, catalogue cards, category filters, and redemption history. |
| `bloodcy_prep/templates/administrator-dashboard.html` | Modified | Replaced Tab 6 preview with redemption review table, catalogue manager, and clinical audit log. |
| `bloodcy_prep/test_objective_5.py` | Created | Comprehensive automated test suite with 26 test cases. |

---

## 4. Database Schema Changes

### 1. `donation_confirmations`
Records verified donations confirmed exclusively by licensed medical staff.
```sql
CREATE TABLE IF NOT EXISTS donation_confirmations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    request_id INTEGER NOT NULL,
    confirmed_by_user_id INTEGER NOT NULL,
    doctor_name TEXT NOT NULL,
    donation_date DATE NOT NULL,
    units_donated INTEGER NOT NULL DEFAULT 1 CHECK (units_donated > 0),
    points_awarded INTEGER NOT NULL CHECK (points_awarded > 0),
    notes TEXT,
    revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0, 1)),
    revocation_reason TEXT,
    revoked_by_user_id INTEGER,
    revoked_at TIMESTAMP,
    confirmed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(donor_id, request_id),
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
    FOREIGN KEY (confirmed_by_user_id) REFERENCES users(id) ON DELETE RESTRICT
);
```

### 2. `points_transactions`
Immutable append-only double-entry transaction ledger.
```sql
CREATE TABLE IF NOT EXISTS points_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    transaction_type TEXT NOT NULL CHECK (
        transaction_type IN ('DONATION_CREDIT', 'REDEMPTION_DEBIT', 'REFUND_CREDIT', 'ADJUSTMENT_DEBIT', 'ADJUSTMENT_CREDIT')
    ),
    points INTEGER NOT NULL CHECK (points != 0),
    balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
    description TEXT NOT NULL,
    related_confirmation_id INTEGER,
    related_redemption_id INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    FOREIGN KEY (related_confirmation_id) REFERENCES donation_confirmations(id) ON DELETE SET NULL,
    FOREIGN KEY (related_redemption_id) REFERENCES reward_redemptions(id) ON DELETE SET NULL
);
```

### 3. `rewards_catalogue`
Demonstration rewards across Goodies, Certificates, and Health Coupons.
```sql
CREATE TABLE IF NOT EXISTS rewards_catalogue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reward_name TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('GOODIE', 'CERTIFICATE', 'HEALTH_COUPON')),
    points_required INTEGER NOT NULL CHECK (points_required > 0),
    stock_quantity INTEGER NOT NULL DEFAULT -1,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    is_demo INTEGER NOT NULL DEFAULT 1 CHECK (is_demo IN (0, 1)),
    demo_disclaimer TEXT NOT NULL DEFAULT 'Academic demonstration benefit only. Non-monetary voluntary blood donation recognition.',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

### 4. `reward_redemptions`
Redemption request lifecycle records.
```sql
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
```

### 5. `rewards_audit_log`
Audit records for administrative actions and point adjustments.
```sql
CREATE TABLE IF NOT EXISTS rewards_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id INTEGER,
    details TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE SET NULL
);
```

---

## 5. Donation Confirmation Workflow & Points Policy

### 5.1 Authorization Gate
- **Authorized:** `medical_staff` role exclusively via `@medical_staff_required`.
- **Forbidden (HTTP 403):** Ordinary donors, hospital coordinators, and system administrators.
- **Duplicate Protection:** Prevented by `UNIQUE(donor_id, request_id)` at the database level and an active confirmation check returning HTTP 409 Conflict.

### 5.2 Configurable Points Policy
Points are computed transparently based on system configuration (`config.py`):
$$\text{Points} = (\text{Units} \times \text{Base Points}) + \text{Urgency Bonus} + \text{Rare Blood Bonus}$$

- **Base Points:** 100 points per unit donated (`POINTS_PER_UNIT_DONATED = 100`)
- **Urgency Bonuses:**
  - `CRITICAL`: +50 points (`POINTS_BONUS_CRITICAL_URGENCY = 50`)
  - `URGENT`: +25 points (`POINTS_BONUS_URGENT = 25`)
  - `STANDARD`: 0 points
- **Rare Blood Group Bonus:**
  - `O-` or `AB-`: +50 points (`POINTS_BONUS_RARE_BLOOD = 50`)
  - Other blood groups: 0 points

*Example:* A donor donating 1 unit of O- blood for a CRITICAL emergency receives:
$$100 + 50 + 50 = 200 \text{ recognition points}$$

### 5.3 Safeguard Against Inappropriate Point Awarding
- Accepting a request: **0 points awarded**.
- Responding to an alert: **0 points awarded**.
- Registering as a donor: **0 points awarded** (initial balance is strictly 0).
- Being listed on standby: **0 points awarded**.
- Revoking a confirmation: Revocation by medical staff executes an atomic `ADJUSTMENT_DEBIT` ledger entry, deducting the awarded points without mutating past audit entries.

---

## 6. Rewards Catalogue & Redemption Lifecycle

### 6.1 Catalogue Seed Data
9 initial demonstration items are seeded across the three required categories:
1. **GOODIE (Physical Merchandise):**
   - BLOODCY Hero Stainless Water Bottle (750ml) — 150 pts
   - LifeSaver Ceramic Coffee Mug — 100 pts
   - Blood Drop Lapel Pin & Lanyard Set — 50 pts
2. **CERTIFICATE (Honors & Recognition):**
   - Official Certificate of Voluntary Blood Donation — 50 pts
   - Digital Lifesaver Excellence Badge & Social Card — 75 pts
   - Annual Voluntary Donor Commendation Plaque — 250 pts
3. **HEALTH_COUPON (Wellness & Preventive Care):**
   - Complete Blood Count (CBC) Health Check-up Coupon — 120 pts
   - Comprehensive Lipid & Lipid Profile Screening Voucher — 200 pts
   - Annual Preventive Health Screening Package — 350 pts

### 6.2 Redemption Finite State Machine (FSM)
```
          [SUBMITTED]
               │
               ▼
           (PENDING)
          /         \
   Admin /           \ Admin
Approve /             \ Reject
       ▼               ▼
  (APPROVED)      (REJECTED) ──> [Refund Points via REFUND_CREDIT + Restore Stock]
       │
 Admin │
Fulfil │
       ▼
  (FULFILLED)
```
- When a redemption is submitted: Points are atomically debited (`REDEMPTION_DEBIT`) and stock is decremented.
- If rejected or cancelled: A compensatory ledger transaction (`REFUND_CREDIT`) is appended, the donor balance is restored, and stock is incremented.
- Invalid state transitions (e.g. attempting to approve a rejected request) return HTTP 400.

---

## 7. Security & Ethical Safeguards

1. **Anti-Commercialization Guarantee:**
   - No monetary payout endpoint exists.
   - Points are non-transferable between donors.
   - Catalogue descriptions strictly prohibit cash exchange or resale.
2. **Role-Based Access Control (RBAC):**
   - `confirm_donation()`: `@medical_staff_required`.
   - `get_donor_wallet()`: `@donor_required` with strict donor ownership enforcement.
   - `admin_process_redemption()`: `@admin_required`.
3. **Integrity Constraints:**
   - `CHECK (balance_after >= 0)` on `points_transactions` prevents points overdraft.
   - `CHECK (points_deducted > 0)` prevents negative or zero redemption exploits.
   - CSRF protection enabled on all POST/PUT endpoints.

---

## 8. Test Execution & Verification Results

### 8.1 Objective 5 Dedicated Test Suite (`bloodcy_prep/test_objective_5.py`)
26 test cases were executed against an isolated test SQLite database:

| # | Test Case Description | Result | Status Code / Details |
|---|---|---|---|
| 1 | Medical Staff Confirms Completed Donation | PASS | HTTP 200, 200 pts awarded |
| 2 | Ordinary Donor CANNOT Confirm Donation | PASS | HTTP 403 Forbidden |
| 3 | Hospital Coordinator CANNOT Confirm Donation | PASS | HTTP 403 Forbidden |
| 4 | Ordinary Administrator CANNOT Confirm Donation | PASS | HTTP 403 Forbidden |
| 5 | Points Calculated Accurately by Policy (100 base + 50 crit + 50 rare) | PASS | Computed exactly: 200 pts |
| 6 | Accepting a Blood Request Does NOT Award Points | PASS | Balance unchanged at 650 pts |
| 7 | Donor Registration Does NOT Award Points | PASS | HTTP 201, Initial balance: 0 pts |
| 8 | Duplicate Donation Confirmation Returns 409 Conflict | PASS | HTTP 409 Conflict |
| 9 | Database UNIQUE Constraint Prevents Duplicate Confirmations | PASS | `sqlite3.IntegrityError` enforced |
| 10 | Donor Wallet Returns Correct Available Balance | PASS | HTTP 200, balance matches DB |
| 11 | Donor CANNOT Access Another Donor's Wallet | PASS | HTTP 403 Forbidden |
| 12 | Donor CANNOT Directly Mutate Points Balance via API | PASS | HTTP 405 Method Not Allowed |
| 13 | Donor with Insufficient Points CANNOT Redeem Reward | PASS | HTTP 400 Bad Request |
| 14 | Valid Redemption Deducts Points and Logs REDEMPTION_DEBIT | PASS | HTTP 200, -50 pts, ledger verified |
| 15 | Reward Stock Decreases by Exactly 1 | PASS | Stock decremented from 5 to 4 |
| 16 | Rejected Redemption Refunds Points via REFUND_CREDIT and Restores Stock | PASS | HTTP 200, +50 pts, stock restored to 5 |
| 17 | Cancelled Redemption Refunds Points and Restores Stock | PASS | HTTP 200, points & stock restored |
| 18 | Administrator Can Create and Update Rewards Catalogue Items | PASS | Create HTTP 201, Update HTTP 200 |
| 19 | Ordinary Donor CANNOT Manage Rewards Catalogue | PASS | HTTP 403 Forbidden |
| 20 | All Demonstration Rewards Labelled is_demo=1 with Disclaimer | PASS | 12 items verified with disclaimer |
| 21 | Invalid Redemption Status Transition Returns HTTP 400 | PASS | HTTP 400 Bad Request |
| 22 | Balance Cannot Become Negative (CHECK constraint on balance_after) | PASS | `sqlite3.IntegrityError` enforced |
| 23 | Medical Revocation Deducts Points via ADJUSTMENT_DEBIT | PASS | HTTP 200, -200 pts adjustment debit |
| 24 | Objective 6 Medical Staff Verification Authorization Intact | PASS | HTTP 200 / 400 verified |
| 25 | Foundation & Prior Objectives Core API Intact | PASS | HTTP 200 verified |
| 26 | Immutable Points Transaction Ledger Preserves History | PASS | 6 ledger entries audited |

**Objective 5 Suite Result:** **26 discovered, 26 passed, 0 failed (100.0% Pass Rate)**

---

### 8.2 Full Platform Regression Suite (Objectives 1 through 7)
All test suites across the BLOODCY project were executed to ensure zero regressions:

| Test Suite | File Location | Tests Discovered | Passed | Failed | Skipped | Pass Rate |
|---|---|---|---|---|---|---|
| **Objective 1** (Request & Response) | `scratch/test_objective_1.py` | 44 | 44 | 0 | 0 | **100.0%** |
| **Objective 2** (Automated Escalation) | `scratch/test_objective_2.py` | 32 | 32 | 0 | 0 | **100.0%** |
| **Objective 3** (Auth & RBAC) | `scratch/test_objective_3.py` | 28 | 28 | 0 | 0 | **100.0%** |
| **Objective 4** (E-Signatures & Audits) | `scratch/test_objective_4.py` | 20 | 20 | 0 | 0 | **100.0%** |
| **Objective 5** (Non-Monetary Benefits) | `bloodcy_prep/test_objective_5.py` | 26 | 26 | 0 | 0 | **100.0%** |
| **Objective 6** (Multi-Level Verification) | `scratch/test_objective_6.py` | 29 | 29 | 0 | 0 | **100.0%** |
| **Objective 7** (Backup Donor & Blood Banks) | `bloodcy_prep/test_objective_7.py` | 28 | 28 | 0 | 0 | **100.0%** |
| **TOTAL** | | **207** | **207** | **0** | **0** | **100.0%** |

---

## 9. Limitations & Academic Demonstration Scope

1. **Demonstration Fulfillment:** In this mini-project prototype, physical goodies and medical vouchers are academic demonstration assets. No external third-party logistics or live hospital diagnostic ERP integrations are connected.
2. **Offline Diagnostic Centers:** Health check-up coupons display unique alphanumeric coupon redemption codes suitable for presentation at partner diagnostic labs during demonstrations.
3. **SMS/Email Notifications:** Point awards and redemption approvals trigger database audit logs and in-app wallet balance updates; real-world SMS delivery is simulated via the in-app notification ledger.

---

## 10. Manual Testing Instructions

To manually test Objective 5 in your web browser:

1. **Start the Bloodcy Prep Application:**
   ```bash
   cd "C:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep"
   python app.py
   ```
   Open `http://127.0.0.1:5000` in your browser.

2. **Log in as Seeded Medical Staff:**
   - **Email:** `dr.kapoor@stjude.bloodcy.demo`
   - **Password:** `Bloodcy@2026`
   - Confirm an active blood donation via the clinical confirmation interface or API.

3. **Log in as Donor (Arjun Mehta):**
   - **Email:** `arjun.mehta@donor.bloodcy.demo`
   - **Password:** `Bloodcy@2026`
   - Navigate to the **Donor Rewards** screen (`/donor/rewards` or `donor-rewards.html`).
   - Observe the updated **Wallet Summary Cards** showing Available Balance, Lifetime Points, and Redemptions.
   - Filter the catalogue by **Goodies**, **Certificates**, or **Health Coupons**.
   - Click **Redeem Benefit** on an item (e.g., *Blood Drop Lapel Pin*).
   - Confirm that points are deducted and the redemption appears in the **Redemption History** table with `PENDING` status.

4. **Log in as Administrator:**
   - **Email:** `admin@bloodcy.demo`
   - **Password:** `Bloodcy@2026`
   - Navigate to **Administrator Dashboard** (`/admin/dashboard`).
   - Click the **Reward Management** tab in the sidebar.
   - View the pending redemption request.
   - Click **Approve** or **Reject**. If rejecting, verify that points are automatically refunded to the donor.
   - Review the **Clinical Donation Confirmations** table to confirm that ordinary administrators can view the audit trail but cannot manually award points.
