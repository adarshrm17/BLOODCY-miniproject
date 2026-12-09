import os
import tempfile
import unittest
from werkzeug.security import generate_password_hash

from app import create_app
from db import get_db, init_db
from notifications import create_notification, sanitize_navigation_target
from escalation import escalate_request
from verification import submit_donor_id_document, admin_review_id_document, submit_level3_medical_review
from rewards import confirm_donation, create_redemption, process_redemption
from certificates import revoke_certificate, restore_certificate


SAMPLE_SIG = "data:image/png;base64," + ("A" * 200)


class TestCentralizedNotifications(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")
        self.upload_dir = tempfile.mkdtemp()
        self.app = create_app("testing")
        self.app.config.update({
            "TESTING": True,
            "DATABASE": self.db_path,
            "UPLOAD_FOLDER": self.upload_dir,
            "SECRET_KEY": "test-notif-secret",
        })
        with self.app.app_context():
            init_db()
            db = get_db()
            # Admin
            self.admin_uid = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'admin', 1)",
                ("admin@notif.demo", generate_password_hash("AdminPass123!")),
            ).lastrowid
            db.execute("INSERT INTO user_roles (user_id, role, association_status) VALUES (?, 'admin', 'APPROVED')", (self.admin_uid,))

            # Hospital A + Coordinator A + Medical Staff A
            self.coord_a_uid = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'hospital', 1)",
                ("coord.a@notif.demo", generate_password_hash("CoordPass123!")),
            ).lastrowid
            self.hosp_a_id = db.execute(
                """INSERT INTO hospitals (user_id, hospital_name, license_number, official_email, contact_person, phone, address, city, registration_status, is_verified)
                   VALUES (?, 'Alpha Hospital', 'LIC-A-1', 'coord.a@notif.demo', 'Coord A', '+919800000001', '1 Alpha St', 'Bengaluru', 'APPROVED', 1)""",
                (self.coord_a_uid,),
            ).lastrowid
            db.execute("UPDATE users SET hospital_id = ? WHERE id = ?", (self.hosp_a_id, self.coord_a_uid))
            db.execute("INSERT INTO user_roles (user_id, role, hospital_id, association_status) VALUES (?, 'hospital', ?, 'APPROVED')", (self.coord_a_uid, self.hosp_a_id))

            self.med_a_uid = db.execute(
                "INSERT INTO users (email, password_hash, role, hospital_id, is_active) VALUES (?, ?, 'medical_staff', ?, 1)",
                ("med.a@notif.demo", generate_password_hash("MedPass123!"), self.hosp_a_id),
            ).lastrowid
            db.execute("INSERT INTO user_roles (user_id, role, hospital_id, association_status) VALUES (?, 'medical_staff', ?, 'APPROVED')", (self.med_a_uid, self.hosp_a_id))

            # Hospital B + Coordinator B + Medical Staff B
            self.coord_b_uid = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'hospital', 1)",
                ("coord.b@notif.demo", generate_password_hash("CoordPass456!")),
            ).lastrowid
            self.hosp_b_id = db.execute(
                """INSERT INTO hospitals (user_id, hospital_name, license_number, official_email, contact_person, phone, address, city, registration_status, is_verified)
                   VALUES (?, 'Beta Hospital', 'LIC-B-2', 'coord.b@notif.demo', 'Coord B', '+919800000002', '2 Beta St', 'Mysuru', 'APPROVED', 1)""",
                (self.coord_b_uid,),
            ).lastrowid
            db.execute("UPDATE users SET hospital_id = ? WHERE id = ?", (self.hosp_b_id, self.coord_b_uid))
            db.execute("INSERT INTO user_roles (user_id, role, hospital_id, association_status) VALUES (?, 'hospital', ?, 'APPROVED')", (self.coord_b_uid, self.hosp_b_id))

            self.med_b_uid = db.execute(
                "INSERT INTO users (email, password_hash, role, hospital_id, is_active) VALUES (?, ?, 'medical_staff', ?, 1)",
                ("med.b@notif.demo", generate_password_hash("MedPass456!"), self.hosp_b_id),
            ).lastrowid
            db.execute("INSERT INTO user_roles (user_id, role, hospital_id, association_status) VALUES (?, 'medical_staff', ?, 'APPROVED')", (self.med_b_uid, self.hosp_b_id))

            # Donor 1 & Donor 2
            self.donor1_uid = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'donor', 1)",
                ("donor1@notif.demo", generate_password_hash("DonorPass123!")),
            ).lastrowid
            self.donor1_id = db.execute(
                "INSERT INTO donors (user_id, full_name, blood_group, phone, city, registration_status, verification_level, is_available) VALUES (?, 'Donor One', 'O-', '+919700000001', 'Bengaluru', 'ACTIVE', 2, 1)",
                (self.donor1_uid,),
            ).lastrowid
            db.execute("INSERT INTO donor_verifications (donor_id, otp_verified, id_status, declaration_verified, verification_badge) VALUES (?, 1, 'PENDING_REVIEW', 1, 'UNVERIFIED')", (self.donor1_id,))

            self.donor2_uid = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'donor', 1)",
                ("donor2@notif.demo", generate_password_hash("DonorPass123!")),
            ).lastrowid
            self.donor2_id = db.execute(
                "INSERT INTO donors (user_id, full_name, blood_group, phone, city, registration_status, verification_level, is_available) VALUES (?, 'Donor Two', 'O-', '+919700000002', 'Bengaluru', 'ACTIVE', 3, 1)",
                (self.donor2_uid,),
            ).lastrowid
            db.execute("INSERT INTO donor_verifications (donor_id, otp_verified, id_status, declaration_verified, verification_badge, medical_status) VALUES (?, 1, 'VERIFIED', 1, 'MEDICALLY_CONFIRMED', 'APPROVED')", (self.donor2_id,))

            # Reward item
            self.reward_id = db.execute(
                "INSERT INTO rewards_catalogue (reward_name, description, category, points_required, stock_quantity, is_active, is_demo) VALUES ('Health Checkup Voucher', 'Demo health voucher', 'HEALTH_COUPON', 50, 5, 1, 1)"
            ).lastrowid
            db.commit()

    def tearDown(self):
        os.close(self.db_fd)
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def _login(self, client, email, password, role):
        tok = client.get("/api/auth/csrf").get_json()["csrf_token"]
        return client.post(
            "/api/auth/login",
            json={"email": email, "password": password, "selected_role": role},
            headers={"X-CSRFToken": tok},
        )

    def _csrf(self, client):
        return client.get("/api/auth/csrf").get_json()["csrf_token"]

    def test_01_bell_in_all_four_dashboards_and_notification_center_page(self):
        for uid, role, url in [
            (self.donor1_uid, "donor", "/donor-dashboard.html"),
            (self.coord_a_uid, "hospital", "/hospital-dashboard.html"),
            (self.med_a_uid, "medical_staff", "/medical-staff-dashboard.html"),
            (self.admin_uid, "admin", "/administrator-dashboard.html"),
        ]:
            c = self.app.test_client()
            with c.session_transaction() as s:
                s["user_id"] = uid
                s["role"] = role
            r = c.get(url)
            self.assertEqual(r.status_code, 200)
            html = r.get_data(as_text=True)
            self.assertIn("notif-bell-btn", html)
            self.assertIn("notif-unread-badge", html)
            self.assertIn("/static/js/notifications.js", html)
            self.assertIn("/notifications", html)
            center = c.get("/notifications")
            self.assertEqual(center.status_code, 200)

    def test_02_common_lifecycle_filters_pagination_archive_delete_csrf_and_persistence(self):
        with self.app.app_context():
            db = get_db()
            for i in range(6):
                create_notification(
                    db,
                    recipient_user_id=self.donor1_uid,
                    recipient_role="donor",
                    event_type=f"TEST_EVT_{i}",
                    category="REQUESTS" if i < 4 else "REWARDS",
                    title=f"Title {i}",
                    message=f"Message {i}",
                    priority="URGENT" if i == 0 else ("IMPORTANT" if i == 1 else "NORMAL"),
                    navigation_target="/donor-dashboard.html",
                    deduplication_key=f"test_k_{i}",
                    commit=True,
                )
            # Duplicate deduplication_key must not insert a 7th row
            create_notification(
                db,
                recipient_user_id=self.donor1_uid,
                recipient_role="donor",
                event_type="TEST_EVT_0",
                category="REQUESTS",
                title="Dup",
                message="Dup",
                deduplication_key="test_k_0",
                commit=True,
            )

        c = self.app.test_client()
        self._login(c, "donor1@notif.demo", "DonorPass123!", "donor")

        # Unread count & pagination
        cnt = c.get("/api/notifications/unread-count").get_json()
        self.assertEqual(cnt["unread_count"], 6)
        page1 = c.get("/api/notifications?per_page=4&page=1").get_json()
        self.assertEqual(len(page1["notifications"]), 4)
        self.assertTrue(page1["has_more"])
        self.assertEqual(page1["notifications"][0]["priority"], "URGENT")

        # Category filter
        rew = c.get("/api/notifications?category=REWARDS").get_json()
        self.assertEqual(rew["total"], 2)

        # CSRF enforced
        first_id = page1["notifications"][0]["id"]
        self.assertEqual(c.post(f"/api/notifications/{first_id}/read").status_code, 403)
        self.assertEqual(c.post("/api/notifications/read-all").status_code, 403)
        self.assertEqual(c.post(f"/api/notifications/{first_id}/archive").status_code, 403)
        self.assertEqual(c.delete(f"/api/notifications/{first_id}").status_code, 403)

        # Mark one read & verify unread/read filters
        tok = self._csrf(c)
        self.assertEqual(c.post(f"/api/notifications/{first_id}/read", headers={"X-CSRFToken": tok}).status_code, 200)
        self.assertEqual(c.get("/api/notifications?status=read").get_json()["total"], 1)
        self.assertEqual(c.get("/api/notifications?status=unread").get_json()["total"], 5)

        # Archive & Delete
        self.assertEqual(c.post(f"/api/notifications/{first_id}/archive", headers={"X-CSRFToken": tok}).status_code, 200)
        self.assertEqual(c.get("/api/notifications?status=archived").get_json()["total"], 1)
        self.assertEqual(c.delete(f"/api/notifications/{first_id}", headers={"X-CSRFToken": tok}).status_code, 200)

        # Mark all read & persistence across logout/login
        self.assertEqual(c.post("/api/notifications/read-all", headers={"X-CSRFToken": tok}).status_code, 200)
        self.assertEqual(c.get("/api/notifications/unread-count").get_json()["unread_count"], 0)
        c.get("/logout")
        c2 = self.app.test_client()
        self._login(c2, "donor1@notif.demo", "DonorPass123!", "donor")
        self.assertEqual(c2.get("/api/notifications/unread-count").get_json()["unread_count"], 0)
        self.assertEqual(c2.get("/api/notifications?status=read").get_json()["total"], 5)

    def test_03_security_unauthenticated_cross_user_cross_hospital_and_nav_sanitization(self):
        # Unauthenticated blocked
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/notifications").status_code, 401)
        self.assertEqual(anon.get("/api/notifications/unread-count").status_code, 401)
        self.assertEqual(anon.get("/notifications").status_code, 302)

        # Safe navigation target sanitization
        self.assertIsNone(sanitize_navigation_target("javascript:alert(1)"))
        self.assertIsNone(sanitize_navigation_target("//evil.com/phish"))
        self.assertEqual(sanitize_navigation_target("/donor-dashboard.html"), "/donor-dashboard.html")

        with self.app.app_context():
            db = get_db()
            n_d1 = create_notification(db, self.donor1_uid, "donor", "E1", "SYSTEM", "D1", "Private D1", commit=True)
            n_ha = create_notification(db, self.coord_a_uid, "hospital", "E2", "REQUESTS", "HA", "Hosp A", hospital_id=self.hosp_a_id, commit=True)
            n_ma = create_notification(db, self.med_a_uid, "medical_staff", "E3", "VERIFICATION", "MA", "Med A", hospital_id=self.hosp_a_id, commit=True)

        # Donor 2 cannot access/read/archive/delete Donor 1's notification
        d2 = self.app.test_client()
        self._login(d2, "donor2@notif.demo", "DonorPass123!", "donor")
        tok_d2 = self._csrf(d2)
        self.assertEqual(d2.post(f"/api/notifications/{n_d1}/read", headers={"X-CSRFToken": tok_d2}).status_code, 404)
        self.assertEqual(d2.post(f"/api/notifications/{n_d1}/archive", headers={"X-CSRFToken": tok_d2}).status_code, 404)
        self.assertEqual(d2.delete(f"/api/notifications/{n_d1}", headers={"X-CSRFToken": tok_d2}).status_code, 404)

        # Coordinator B cannot access Hospital A's notification
        cb = self.app.test_client()
        self._login(cb, "coord.b@notif.demo", "CoordPass456!", "hospital")
        tok_cb = self._csrf(cb)
        self.assertEqual(cb.post(f"/api/notifications/{n_ha}/read", headers={"X-CSRFToken": tok_cb}).status_code, 404)

        # Medical Staff B cannot access Hospital A's notification
        mb = self.app.test_client()
        self._login(mb, "med.b@notif.demo", "MedPass456!", "medical_staff")
        tok_mb = self._csrf(mb)
        self.assertEqual(mb.post(f"/api/notifications/{n_ma}/read", headers={"X-CSRFToken": tok_mb}).status_code, 404)

    def test_04_role_events_donor_coordinator_medical_staff_admin(self):
        # 1. Repeated failed logins trigger Admin A07
        bad_c = self.app.test_client()
        for _ in range(3):
            tok = self._csrf(bad_c)
            bad_c.post("/api/auth/login", json={"email": "admin@notif.demo", "password": "WrongPassword!"}, headers={"X-CSRFToken": tok})

        # 2. Coordinator A creates Medical Staff -> H09
        ca = self.app.test_client()
        self._login(ca, "coord.a@notif.demo", "CoordPass123!", "hospital")
        tok_ca = self._csrf(ca)
        staff_res = ca.post(
            "/api/hospital/staff",
            json={"full_name": "Dr. Priya", "email": "dr.priya@notif.demo", "designation": "MO", "password": "StaffPass123!", "declaration": True},
            headers={"X-CSRFToken": tok_ca},
        )
        self.assertEqual(staff_res.status_code, 201)

        # 3. Coordinator A creates blood request -> Donor D01/D02
        tok_ca = self._csrf(ca)
        req_res = ca.post(
            "/api/hospital/requests",
            json={"blood_group": "O-", "units_needed": 1, "urgency_level": "CRITICAL", "patient_id_code": "PAT-99"},
            headers={"X-CSRFToken": tok_ca},
        )
        self.assertEqual(req_res.status_code, 201)
        req_id = req_res.get_json()["request"]["id"]

        # 4. Donor 2 accepts request -> Coordinator H01/H02/H07 + Medical Staff M05
        d2 = self.app.test_client()
        self._login(d2, "donor2@notif.demo", "DonorPass123!", "donor")
        tok_d2 = self._csrf(d2)
        resp = d2.post(f"/api/donor/requests/{req_id}/respond", json={"response": "ACCEPT"}, headers={"X-CSRFToken": tok_d2})
        self.assertEqual(resp.status_code, 200)

        # 5. Verification, Donation Confirmation, Rewards, Certificates
        with self.app.app_context():
            db = get_db()
            # Donor 1 submits ID -> Admin + privacy-safe check
            sub_res = submit_donor_id_document(db, self.donor1_id, "NATIONAL_ID", "123456789012", raw_content=b"\x89PNG\r\n\x1a\nFAKE", filename="doc1.png")
            self.assertTrue(sub_res["success"])
            rev_id_res = admin_review_id_document(db, self.donor1_id, self.admin_uid, "APPROVE")
            self.assertTrue(rev_id_res["success"])
            submit_level3_medical_review(db, self.donor1_id, self.med_a_uid, "medical_staff", self.hosp_a_id, "APPROVE", doctor_name="Dr. Med A", reason="Fit to donate")

            # Confirm donation -> D08, D09, D11, M06
            conf_res = confirm_donation(db, self.donor2_id, req_id, self.med_a_uid, "medical_staff", "Dr. Med A", "2026-12-09", 1)
            self.assertTrue(conf_res["success"])
            cert_code = conf_res["certificate"]["certificate_id"]

            # Redeem reward & approve -> A06, D10
            rdm_res = create_redemption(db, self.donor2_id, self.reward_id)
            self.assertTrue(rdm_res["success"])
            process_redemption(db, rdm_res["redemption_id"], self.admin_uid, "APPROVED", notes="Approved for pickup")

            # Revoke & Restore certificate -> D12, A05
            revoke_certificate(db, cert_code, self.admin_uid, "admin", "Issued with incorrect test date")
            restore_certificate(db, cert_code, self.admin_uid, "admin", "Verified valid donation confirmation")

            # Verify privacy: no full Aadhaar number in any notification message
            all_msgs = [r["message"] for r in db.execute("SELECT message FROM notifications").fetchall()]
            self.assertTrue(all("123456789012" not in m for m in all_msgs))

            # Verify each role received its expected event types
            admin_evts = {r["event_type"] for r in db.execute("SELECT event_type FROM notifications WHERE recipient_user_id = ?", (self.admin_uid,)).fetchall()}
            self.assertTrue({"REPEATED_FAILED_LOGIN", "ID_DOCUMENT_SUBMITTED", "REDEMPTION_REQUIRES_ATTENTION", "CERTIFICATE_REVOKED", "CERTIFICATE_RESTORED"}.issubset(admin_evts))

            coord_evts = {r["event_type"] for r in db.execute("SELECT event_type FROM notifications WHERE recipient_user_id = ?", (self.coord_a_uid,)).fetchall()}
            self.assertTrue({"STAFF_CREATED", "DONOR_ACCEPTED_REQUEST", "REQUEST_FULFILLED"}.issubset(coord_evts))

            med_evts = {r["event_type"] for r in db.execute("SELECT event_type FROM notifications WHERE recipient_user_id = ?", (self.med_a_uid,)).fetchall()}
            self.assertTrue({"DONATION_CONFIRMATION_PENDING", "DONATION_CONFIRMATION_COMPLETED"}.issubset(med_evts))

            d2_evts = {r["event_type"] for r in db.execute("SELECT event_type FROM notifications WHERE recipient_user_id = ?", (self.donor2_uid,)).fetchall()}
            self.assertTrue({"URGENT_BLOOD_REQUEST", "DONATION_CONFIRMED", "REWARD_POINTS_CREDITED", "CERTIFICATE_ISSUED", "REDEMPTION_APPROVED", "CERTIFICATE_REVOKED", "CERTIFICATE_RESTORED"}.issubset(d2_evts))


if __name__ == "__main__":
    unittest.main()
