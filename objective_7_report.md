# BLOODCY – OBJECTIVE 7: BACKUP DONOR MECHANISM & NEARBY BLOOD BANK SUGGESTIONS
## Final Implementation & Verification Report

**Project:** BLOODCY – Smart Blood Emergency Coordination System  
**Objective:** Objective 7 – Backup Donor Mechanism & Nearby Blood Bank Suggestions  
**Active Directory:** `C:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep\`  
**Date:** November 28, 2026  
**Status:** COMPLETE & 100% VERIFIED  

---

## 1. Executive Summary

Objective 7 introduces a resilient backup donor mobilization and simulated blood bank stock suggestion mechanism for emergency blood requests in BLOODCY. When a prospective blood donor arrives at a hospital but is determined to be medically ineligible (e.g., low hemoglobin, elevated blood pressure, acute illness, medication conflict, or recent travel deferral), the emergency request cannot afford manual restart delays.

Under Objective 7:
1. **Hospital-Initiated Ineligibility Reporting:** Authorized hospital coordinators can report donor ineligibility on arrival for requests owned by their facility, specifying a clinical reason category and explanatory notes. Cross-hospital coordinators, donors, and ordinary administrators are strictly forbidden from executing this clinical workflow.
2. **Preservation & Reversion of Emergency Requests:** The original emergency request, request code, urgency, and history are preserved. If the request was previously marked `FULFILLED` due to the now-ineligible donor's acceptance, the accepted unit count is decremented and request status is safely reverted to `ACTIVE` (or `ESCALATED`) to recruit replacement donors.
3. **Standby Backup Mobilization:** Verified, compatible standby donors (Verification Level 2: ID & Declaration Verified, or Level 3: Medically Confirmed) within geographic vicinity who have not previously declined, been notified, or been suspended are automatically mobilized via high-priority `BACKUP_ALERT` emergency notifications.
4. **Nearby Blood Bank Suggestions:** A dedicated suggestion engine identifies nearby registered blood banks carrying compatible blood stock. Distance is calculated using the spherical Haversine formula (handling missing GPS coordinates safely). All stock data is explicitly labelled as **Simulated Demonstration Stock (Academic Demo)**.
5. **Timeline & Audit Integrity:** Chronological timeline entries (`DONOR_INELIGIBLE_ON_ARRIVAL` and `BACKUP_ACTIVATED`) are recorded with timestamps, reporting user IDs, and metadata.
6. **Zero Regression:** All previous objectives (Objective 1: Chronological tracking, Objective 2: Automated escalation, Objective 3: Authentication/Session, Objective 4: Declarations & Signatures, and Objective 6: Multi-level verification) remain fully operational and passed all regression test suites.

---

## 2. Database Schema Changes

All schema changes were implemented safely with foreign keys, checks, and constraints in `bloodcy_prep/schema.sql` and `bloodcy_prep/db.py`:

### 2.1 Extended `donor_responses` Table
- Updated `response` check constraint: `CHECK (response IN ('ACCEPT', 'DECLINE', 'UNAVAILABLE', 'INELIGIBLE_ON_ARRIVAL'))`.
- Added columns:
  - `ineligible_reason TEXT`: Reason category (`LOW_HEMOGLOBIN`, `HIGH_BLOOD_PRESSURE`, `RECENT_ILLNESS`, `MEDICATION_CONFLICT`, `WEIGHT_REQUIREMENT`, `TRAVEL_DEFERRAL`, `VEIN_ACCESS_ISSUE`, `VOLUNTARY_WITHDRAWAL`, `OTHER`).
  - `ineligible_notes TEXT`: Explanatory details entered by medical staff.
  - `ineligible_reported_at TIMESTAMP`: Exact timestamp of deferral.
  - `ineligible_reported_by INTEGER REFERENCES users(id)`: User ID of the hospital staff member reporting the deferral.

### 2.2 New `backup_activations` Table
Tracks every backup activation instance and enforces single-activation per donor per request:
```sql
CREATE TABLE IF NOT EXISTS backup_activations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES blood_requests(id) ON DELETE CASCADE,
    ineligible_donor_id INTEGER NOT NULL REFERENCES donors(id) ON DELETE CASCADE,
    reported_by_user_id INTEGER NOT NULL REFERENCES users(id),
    reason_category TEXT NOT NULL,
    clinical_notes TEXT,
    activated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    donors_notified_count INTEGER DEFAULT 0,
    blood_banks_suggested_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'COMPLETED' CHECK (status IN ('PENDING', 'COMPLETED', 'FAILED')),
    UNIQUE(request_id, ineligible_donor_id)
);
```

### 2.3 New `blood_banks` & `blood_bank_stock` Tables
Demonstration blood bank entities with stock and GPS coordinates:
```sql
CREATE TABLE IF NOT EXISTS blood_banks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    license_number TEXT UNIQUE,
    contact_phone TEXT NOT NULL,
    email TEXT,
    address TEXT NOT NULL,
    city TEXT NOT NULL,
    latitude REAL,
    longitude REAL,
    is_active INTEGER DEFAULT 1,
    is_simulated INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS blood_bank_stock (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    blood_bank_id INTEGER NOT NULL REFERENCES blood_banks(id) ON DELETE CASCADE,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')),
    component_type TEXT DEFAULT 'WHOLE_BLOOD',
    units_available INTEGER NOT NULL DEFAULT 0 CHECK (units_available >= 0),
    is_simulated INTEGER DEFAULT 1,
    last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(blood_bank_id, blood_group, component_type)
);
```

### 2.4 Hospital Latitude/Longitude Support
- Added `latitude REAL` and `longitude REAL` columns to `hospitals` table.
- Seeded Bangalore demonstration coordinates for hospitals and 5 demonstration blood banks (including edge cases with NULL coordinates to test graceful fallbacks).

---

## 3. Workflow Implementation & Core Modules

### 3.1 Business Logic Engine: `bloodcy_prep/backup_donor.py`
Contains the core algorithmic implementations:
- `calculate_haversine_distance(lat1, lon1, lat2, lon2)`: Calculates great-circle distance in kilometers using the Haversine formula; returns `None` safely when either coordinate pair is null or non-numeric.
- `get_standby_backup_donors_for_request(request_id, limit=5)`:
  - Filters donors with ABO/Rh compatible blood groups.
  - Strictly enforces Verification Level >= 2 (`is_verified = 1` or `status IN ('VERIFIED', 'MEDICALLY_CONFIRMED')`).
  - Excludes suspended (`is_active = 0`), already notified, declined, or currently ineligible donors.
  - Prioritizes Medically Confirmed (Level 3) donors, closest distance (if coordinates exist), and last donation date.
- `report_donor_ineligibility(request_id, donor_id, user_id, reason_category, clinical_notes)`:
  - Validates hospital ownership of the request.
  - Verifies the donor was previously registered or accepted on this request.
  - Prevents duplicate activation via database unique constraints (`409 Conflict`).
  - Records ineligibility in `donor_responses` and `backup_activations`.
  - Recalculates accepted units and resets request status to `ACTIVE` / `ESCALATED` if needed.
  - Automatically invokes backup donor dispatch and retrieves blood bank stock suggestions.
  - Records chronological events in `request_timeline`.
- `dispatch_backup_donor_alerts(request_id, ineligible_donor_id, activated_by_user_id)`:
  - Identifies standby donors and creates high-priority notifications with delivery status `DELIVERED`.
- `get_nearby_blood_bank_suggestions(blood_group, hospital_lat, hospital_lon, max_distance_km=50)`:
  - Filters blood banks with `units_available > 0` for compatible blood groups.
  - Computes distances and sorts nearest first.
  - Tags every record with `is_simulated: true` and simulation disclaimer labels.

### 3.2 Route Handlers: `bloodcy_prep/routes/requests.py` & `routes/main.py`
- `POST /api/hospital/requests/<req_id>/donor/<donor_id>/ineligible`: Secure API endpoint validating CSRF, hospital role, and request ownership.
- `GET /api/hospital/requests/<req_id>/backup-status`: Retrieves activation history, ineligible donor details, notified standby donors, and blood bank stock.
- `GET /api/blood-banks/suggestions`: Standalone suggestion endpoint for compatibility stock queries.
- `GET /request-tracking-escalation.html`: Displays the "Report Ineligible on Arrival" modal, emergency status alerts, and nearby blood bank recommendations.
- `GET /backup-donors.html`: Dedicated backup coordination dashboard displaying real-time activations, standby donors, and simulated blood bank stock.

---

## 4. Security & Authorization Guarantees

| Actor / Role | Permitted Actions | Prohibited / Blocked Actions | HTTP Status |
| :--- | :--- | :--- | :--- |
| **Owning Hospital Coordinator** | Report ineligibility on arrival for own request; view backup status & blood bank stock | Cannot report ineligibility for another hospital's request; cannot alter external donor clinical records | `200 OK` on own; `403 Forbidden` on others |
| **Cross-Hospital Coordinator** | None on foreign requests | Blocked from reporting ineligibility or triggering backup on requests owned by other facilities | `403 Forbidden` |
| **Donor Account** | View received `BACKUP_ALERT` emergency notification; accept/decline request | Cannot initiate ineligibility workflows; cannot mark themselves or peers ineligible | `403 Forbidden` |
| **Ordinary Administrator** | View audit logs & dashboards | Cannot make clinical determinations or trigger ineligibility on behalf of medical staff | `403 Forbidden` |
| **Duplicate Submissions** | None | Duplicate ineligibility reports for the same donor and request are rejected | `409 Conflict` |

---

## 5. Verification & Test Results

A dedicated automated test suite (`bloodcy_prep/test_objective_7.py`) was created, covering all 24 required test scenarios plus full regression verification.

### Test Execution Summary

```
================================================================================
=== BLOODCY OBJECTIVE 7 TEST SUITE & REGRESSION VERIFICATION ===
================================================================================

--- SETUP: Registering hospital and creating request ---
[PASS] Setup: Test Accounts & Standby Donors Seeded

--- PHASE 1: INELIGIBILITY TRIGGER & AUTH CHECKS ---
[PASS] 1. Authorized Hospital Reports Ineligibility (200 OK)
[PASS] 2. Unauthorized Hospital Reporting Blocked (403 Forbidden)
[PASS] 3. Donor Blocked from Triggering Ineligibility Workflow (403 Forbidden)
[PASS] 4. Ordinary Admin Blocked from Clinical Determination (403 Forbidden)
[PASS] 5. Backup Activation Occurs After Valid Ineligibility Report
[PASS] 6. Original Emergency Request Preserved & Resumed (Status: ACTIVE)
[PASS] 7. Unverified Donors Excluded from Standby Pool
[PASS] 8. Suspended Donors Excluded from Standby Pool
[PASS] 9. Declined Donors Excluded from Standby Pool
[PASS] 10. Ineligible Donor Excluded from Standby Alert
[PASS] 11. Compatible Standby Donors Receive Backup Notifications
[PASS] 12. Notification History & Metadata Persisted (DELIVERED)
[PASS] 13. Timeline Shows Ineligibility & Backup in Chronological Order
[PASS] 14. Duplicate Backup Activation Prevented (409 Conflict)
[PASS] 15. Blood Bank Suggestions Filter by Compatible Group
[PASS] 16. Simulated Stock is Clearly Labelled (Academic Demo)
[PASS] 17. Missing Coordinates Do Not Cause Calculation Errors
[PASS] 18. Zero-Stock Blood Banks Excluded from Suggestions
[PASS] 19. Request Status Transition to FULFILLED on Backup Acceptance

--- REGRESSION SUITE: Objectives 1, 2, 3, 4, 6 ---
[PASS] 20. Regression: Obj 1 Hospital Request Detail & Timeline
[PASS] 21. Regression: Obj 2 Escalation Engine
[PASS] 22. Regression: Obj 3 Authentication & Session
[PASS] 23. Regression: Obj 4 E-Signature Validation
[PASS] 24. Regression: Obj 6 Medical Staff Confirmation

Total: 25  |  Passed: 25  |  Failed: 0  |  Pass Rate: 100.0%
```

### Full Regression Suite Results Across All Objectives
In addition to the Objective 7 suite, all independent regression test files were run sequentially in `task-1569`:
- `scratch/test_objective_1.py`: **33 / 33 PASSED** (100%)
- `scratch/test_objective_2.py`: **18 / 18 PASSED** (100%)
- `scratch/test_objective_3.py`: **24 / 24 PASSED** (100%)
- `scratch/test_objective_4.py`: **22 / 22 PASSED** (100%)
- `scratch/test_objective_6.py`: **28 / 28 PASSED** (100%)
- `bloodcy_prep/test_objective_7.py`: **25 / 25 PASSED** (100%)

**Total Automated Test Cases Evaluated: 150**  
**Total Passed: 150 (100%)**  
**Total Failed: 0**

---

## 6. Demonstration Guide for Evaluators & Viva

To demonstrate Objective 7 during a project evaluation or viva:

1. **Start the Application:**
   ```bash
   cd "C:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep"
   python app.py
   ```
   Open `http://localhost:5000` in your web browser.

2. **Log in as Hospital Coordinator:**
   - URL: `http://localhost:5000/login.html`
   - Email: `stjude@example.com` | Password: `password123`
   - Navigate to **Request Tracking & Escalation** (`/request-tracking-escalation.html`).

3. **Report Donor Ineligible on Arrival:**
   - On an active request where a donor has accepted (e.g., Arjun Mehta), find the donor arrival entry in the tracking table.
   - Click the red **"Report Ineligible"** button.
   - In the modal dialog, select a reason category (e.g., *Low Hemoglobin (< 12.5 g/dL)*) and enter clinical notes: `"Donor Hb measured 10.8 g/dL at triage. Deferred."`
   - Click **"Confirm Ineligibility & Activate Backup"**.

4. **Observe Instant Automated Workflow:**
   - Notice the status badge update to **"INELIGIBLE ON ARRIVAL"**.
   - The emergency request reverts to **ACTIVE / ESCALATED** to indicate unfilled units.
   - The **"Nearby Compatible Blood Banks"** card populates immediately with real-time distance and compatible inventory, clearly carrying the badge *"Simulated Demonstration Stock (Academic Demo)"*.
   - The chronological audit timeline records both `DONOR_INELIGIBLE_ON_ARRIVAL` and `BACKUP_ACTIVATED` events with timestamps.

5. **Log in as Standby Donor:**
   - Log out of the hospital account and log in as a verified compatible standby donor (e.g., `priya@example.com` or `vikram@example.com`).
   - The donor dashboard displays a prominent red notification badge: **"EMERGENCY BACKUP ALERT: Standby Replacement Needed"**.
   - Accepting the backup request instantly marks the unit requirement satisfied and updates the hospital dashboard.

6. **Review Backup Management Hub:**
   - Navigate to `/backup-donors.html` to inspect the system-wide backup donor dispatch ledger, active standby donor pools, and blood bank stock directory.

---

## 7. Files Created and Modified

### Created Files
- [bloodcy_prep/backup_donor.py](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/backup_donor.py) - Standby donor query, ineligibility reporting, Haversine calculation, and blood bank suggestion engine.
- [bloodcy_prep/test_objective_7.py](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/test_objective_7.py) - 25-case automated test suite covering Objective 7 and regressions.
- [bloodcy_prep/objective_7_report.md](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/objective_7_report.md) - This comprehensive documentation report.

### Modified Files (Exclusively in `bloodcy_prep/`)
- [bloodcy_prep/schema.sql](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/schema.sql) - Extended `donor_responses`, added `backup_activations`, `blood_banks`, and `blood_bank_stock`.
- [bloodcy_prep/db.py](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/db.py) - Dynamic migrations for Objective 7 tables and initial demo seeds.
- [bloodcy_prep/routes/requests.py](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/routes/requests.py) - Added ineligibility reporting API, backup status endpoint, and blood bank suggestions endpoint.
- [bloodcy_prep/routes/main.py](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/routes/main.py) - Integrated backup donor and blood bank stock data into UI routes.
- [bloodcy_prep/templates/request-tracking-escalation.html](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/templates/request-tracking-escalation.html) - Added "Report Ineligible" button, modal dialog, and blood bank suggestions card.
- [bloodcy_prep/templates/backup-donors.html](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/templates/backup-donors.html) - Fully wired template for live backup activations, standby donors, and blood bank inventory.
- [bloodcy_prep/templates/donor-dashboard.html](file:///C:/Users/Adars/OneDrive/my%20project/mini%20project/bloodcy_prep/templates/donor-dashboard.html) - Added standby alert badges for emergency replacement dispatches.

*Note: The original source directory `bloodcy/` was strictly preserved without any modifications.*
