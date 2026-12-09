# BLOODCY — Pre-GitHub Source Code Cleanup Audit

**Project Audited:** `C:\Users\Adars\OneDrive\my project\mini project\bloodcy_prep\`  
**Original Reference Directory:** `C:\Users\Adars\OneDrive\my project\mini project\bloodcy\` (untouched)  
**Audit Mode:** Inspection-only (no source files modified, moved, or deleted)

---

## 1. Project Structure Overview

`bloodcy_prep/` is a Flask + SQLite + Jinja2 + Tailwind CSS (CDN) + Vanilla JS application organized into:

- **Application Entry & Config:** `app.py`, `run.py`, `config.py`, `requirements.txt`, `init_db.py`, `db.py`, `schema.sql`
- **Core Domain Modules:** `auth.py`, `verification.py`, `escalation.py`, `backup_donor.py`, `rewards.py`, `certificates.py`, `notifications.py`, `email_service.py`
- **Flask Blueprints (`routes/`):** `__init__.py`, `main.py`, `auth.py`, `requests.py`, `verification.py`, `rewards.py`, `certificates.py`, `notifications.py` (`93` total registered URL rules, `0` duplicate routes)
- **Templates (`templates/`):** `17` HTML templates (including `_notification_bell.html` partial and `certificates/` templates)
- **Static Assets (`static/`):** `static/js/notifications.js`, `static/css/tailwind.config.js`, `static/img/project_thumbnail.jpg`
- **Test Suites:** `test_notifications.py`, `test_hospital_staff_account_management.py`, `test_certificates.py`, `test_objective_5.py`, `test_objective_7.py`
- **Audit / Dev / Generated Artifacts:** `scratch_audit.py`, `link_audit.json`, `prep_manifest.json`, `objective_5_report.md`, `objective_7_final_audit.md`, `objective_7_report.md`, `source_code_inspection_report.md`, `index.html`, `.env`, `bloodcy.db`, `test_bloodcy.db`, `.venv312/`, `uploads/`, `__pycache__/`

---

## 2. Files Classified as Required

### Production / Runtime Core
- `app.py`, `run.py`, `config.py`, `requirements.txt`, `db.py`, `init_db.py`, `schema.sql`
- `auth.py`, `verification.py`, `escalation.py`, `backup_donor.py`, `rewards.py`, `certificates.py`, `notifications.py`, `email_service.py`
- `routes/__init__.py`, `routes/main.py`, `routes/auth.py`, `routes/requests.py`, `routes/verification.py`, `routes/rewards.py`, `routes/certificates.py`, `routes/notifications.py`
- `static/js/notifications.js`
- Runtime templates (`15` active templates):
  - `landing-login.html`
  - `donor-registration.html`, `hospital-registration.html`
  - `donor-dashboard.html`, `donor-verification.html`, `donor-rewards.html`
  - `hospital-dashboard.html`, `medical-staff-dashboard.html`, `administrator-dashboard.html`
  - `request-tracking-escalation.html`, `backup-donors.html`
  - `notifications.html`, `_notification_bell.html`
  - `certificates/verify_certificate.html`
  - `certificates/first_donation_certificate.html` & `certificates/milestone_certificate.html` *(dynamically selected via `template_name` in `certificates.py:529-531` — NOT unused)*

### Automated Test Suites (Keep in Repository)
- `test_notifications.py`
- `test_hospital_staff_account_management.py`
- `test_certificates.py`
- `test_objective_5.py`
- `test_objective_7.py`

### Database Schema Coverage
- All `28` tables defined in `schema.sql` are actively referenced in application queries (`0` unreferenced tables).

---

## 3. Files & Symbols That Appear Unused (With Evidence)

### Unreferenced / Obsolete Files
1. `bloodcy_prep/index.html` (`21,306 B`) & `bloodcy_prep/templates/index.html` (`21,306 B`)
   - **Evidence:** Both files are byte-for-byte identical. `routes/main.py` serves `@bp.route('/')` and `@bp.route('/index.html')` by rendering `landing-login.html`, never `index.html`.
2. `static/img/project_thumbnail.jpg` (`173,235 B`)
   - **Evidence:** Zero references across all `.py` and `.html` files in `bloodcy_prep/`.
3. `static/css/tailwind.config.js` (`3,933 B`)
   - **Evidence:** Not loaded via `<script src="...">` in any template; all templates embed Tailwind config inline and only reference `../../tailwind.config.js` in `data-stitch-original-src` metadata attributes from the original Stitch export.
4. Development/audit scratch & report artifacts:
   - `scratch_audit.py` (`5,609 B`) — one-off link inspection script.
   - `link_audit.json` (`11,317 B`) — generated output from link audit.
   - `prep_manifest.json` (`3,907 B`) — initial Stitch-to-Flask preparation manifest.
   - `objective_5_report.md`, `objective_7_final_audit.md`, `objective_7_report.md`, `source_code_inspection_report.md` — historical phase reports.

### Unused Python Imports (AST-verified)
- `auth.py`: `flash`
- `backup_donor.py`: `get_db`, `get_compatible_recipient_groups`
- `escalation.py`: `time`
- `init_db.py`: `os`
- `verification.py`: `get_db`
- `routes/auth.py`: `re`
- `routes/main.py`: `login_required`, `hospital_or_medical_staff_required`
- `routes/notifications.py`: `g`
- `routes/rewards.py`: `VALID_REWARD_CATEGORIES`
- `routes/verification.py`: `redirect`, `url_for`, `hospital_required`, `get_or_create_donor_verification`, `recalculate_donor_badge`

### Route & Endpoint Check
- `0` duplicate routes or conflicting HTTP method/path pairs across `93` Flask URL rules.

---

## 4. Duplicate or Obsolete Files

- **Exact Duplicate:** `bloodcy_prep/index.html` and `bloodcy_prep/templates/index.html` are identical Stitch landing exports superseded by `templates/landing-login.html`.
- **Superseded Phase Reports:** `objective_5_report.md`, `objective_7_report.md`, `objective_7_final_audit.md`, `source_code_inspection_report.md`, `prep_manifest.json`, `link_audit.json` (may be archived into a `docs/` folder or removed before publishing if not needed in the repo).

---

## 5. Dependencies Check

`requirements.txt` contains only four direct dependencies:
- `Flask>=3.0.0` (core web framework)
- `Werkzeug>=3.0.0` (password hashing & WSGI utilities)
- `qrcode>=8.0` (used in `certificates.py` for QR SVG generation)
- `pypdf>=4.0` (used in `test_certificates.py` / PDF verification)

**Assessment:** No unnecessary third-party packages are listed in `requirements.txt`.

---

## 6. Security-Sensitive & Generated Files to Exclude from GitHub

Current `.gitignore` covers `__pycache__/`, `*.py[cod]`, `*.db`, `.env`, `.venv`, `env/`, `venv/`, `.idea/`, `.vscode/`, `*.log`, `instance/`.

**Critical Gaps Identified:**
1. `.venv312/` — Active Python 3.12 virtual environment directory is **not** matched by `.venv` or `venv/` in `.gitignore`. Must add `.venv312/` (or `.venv*/`).
2. `uploads/` (`uploads/id_documents/`) — Stores uploaded donor government ID documents. Not currently listed in `.gitignore`. **Must be excluded** so private donor identity documents are never pushed to GitHub.
3. `.env` — Already in `.gitignore` (currently holds `BLOODCY_PUBLIC_BASE_URL`). Never commit `.env`; optionally commit a sanitized `.env.example` template instead.
4. `bloodcy.db` and `test_bloodcy.db` — Already covered by `*.db` in `.gitignore`. Verify neither is tracked in git before pushing.
5. `config.py` `SECRET_KEY` fallback (`'bloodcy-dev-secret-key-2026-prototype'`) — Acceptable for local prototype development; production deployments should set `SECRET_KEY` via environment variable.
6. **Simulated / External-Dependent Features:**
   - `email_service.py` reads SMTP credentials from environment variables (`MAIL_SERVER`, `MAIL_USERNAME`, `MAIL_PASSWORD`); remains unconfigured unless env vars are supplied.
   - `blood_banks` stock data is seeded with `is_simulated = 1` (academic demonstration data).
   - `DEVELOPMENT_OTP_DELIVERY` is `True` only in `DevelopmentConfig` / `TestingConfig` and `False` in `ProductionConfig`.

---

## 7. Recommended Cleanup Actions

1. **Update `.gitignore` (High Priority / Zero Risk):** Add `.venv312/`, `uploads/`, and `*.bak` to `.gitignore`.
2. **Remove Unused Python Imports (Low Risk):** Clean up the `10` Python files listed in Section 3.
3. **Remove Obsolete Duplicates & Scratch Scripts (Low Risk):**
   - Delete `bloodcy_prep/index.html`, `bloodcy_prep/templates/index.html`, `scratch_audit.py`, `link_audit.json`, `prep_manifest.json`.
   - Delete or move `static/img/project_thumbnail.jpg` and `static/css/tailwind.config.js` if not needed for documentation.
   - Decide whether to keep or remove the historical markdown reports (`objective_5_report.md`, `objective_7_report.md`, `objective_7_final_audit.md`, `source_code_inspection_report.md`).
4. **Add `.env.example` (Optional):** Document `SECRET_KEY`, `BLOODCY_PUBLIC_BASE_URL`, and `BLOODCY_MAIL_*` keys without real values.

---

## 8. Risks of Proposed Deletions / Consolidations

| Proposed Action | Risk Level | Risk & Mitigation |
| :--- | :--- | :--- |
| Add `.venv312/` and `uploads/` to `.gitignore` | **None** | Only prevents local venv and private uploads from being staged. |
| Remove unused Python imports | **Low** | Verify with `py_compile` and full test suite in case any test imports a symbol transitively. |
| Delete `index.html` & `templates/index.html` | **Low** | Verified `routes/main.py` renders `landing-login.html`; re-test `GET /` and `GET /index.html`. |
| Delete `static/css/tailwind.config.js` | **Low** | Templates use inline Tailwind config; only `data-stitch-original-src` metadata mentions it. |
| Delete `static/img/project_thumbnail.jpg` | **Low** | Unused in app; if needed for a GitHub `README.md`, keep or move to `docs/`. |
| Delete `scratch_audit.py`, `link_audit.json`, `prep_manifest.json` | **None** | Development-only artifacts; not imported by app or tests. |
| Delete `certificates/*.html` | **HIGH (DO NOT DELETE)** | Dynamically rendered in `certificates.py`! Must be kept. |

---

## 9. Tests to Rerun After Cleanup

After applying approved cleanup changes, rerun:
1. `python -m py_compile` across all `.py` files
2. `test_notifications.py`
3. `test_hospital_staff_account_management.py`
4. `test_certificates.py`
5. `test_objective_5.py`
6. `test_objective_7.py`
7. Smoke check of `GET /` and `GET /index.html`

---

## 10. Prioritized Cleanup Plan

1. **P0 — Security & Git Hygiene:** Update `.gitignore` with `.venv312/` and `uploads/`; verify `git status` does not track `.env`, `*.db`, `uploads/`, or `.venv312/`.
2. **P1 — Obsolete Files & Scratch Artifacts:** Remove `index.html`, `templates/index.html`, `scratch_audit.py`, `link_audit.json`, `prep_manifest.json`, and unused `static/img/project_thumbnail.jpg` / `static/css/tailwind.config.js` (and archive/remove historical `.md` reports per preference).
3. **P2 — Code Hygiene:** Remove unused imports across the `10` Python files.
4. **P3 — Verification:** Run `py_compile` and all `5` test suites (`test_notifications.py`, `test_hospital_staff_account_management.py`, `test_certificates.py`, `test_objective_5.py`, `test_objective_7.py`).
