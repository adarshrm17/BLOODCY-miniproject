import os
import tempfile
import unittest
from werkzeug.security import generate_password_hash

from app import create_app
from db import get_db, init_db


SAMPLE_SIG = "data:image/png;base64," + ("A" * 200)


class TestHospitalStaffAccountManagement(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")
        self.upload_dir = tempfile.mkdtemp()
        self.app = create_app("testing")
        self.app.config.update({
            "TESTING": True,
            "DATABASE": self.db_path,
            "UPLOAD_FOLDER": self.upload_dir,
            "SECRET_KEY": "test-secret-key",
        })
        with self.app.app_context():
            init_db()
            db = get_db()
            # Seed Hospital A (id=1) + Coordinator A
            cur_u1 = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'hospital', 1)",
                ("coord.a@hospa.demo", generate_password_hash("CoordPass123!")),
            )
            self.coord_a_uid = cur_u1.lastrowid
            cur_h1 = db.execute(
                """INSERT INTO hospitals (user_id, hospital_name, license_number, official_email, contact_person, phone, address, city, registration_status, is_verified)
                   VALUES (?, 'Hospital Alpha', 'LIC-ALPHA-01', 'coord.a@hospa.demo', 'Coordinator Alpha', '+919800000001', '100 Alpha Road', 'Bengaluru', 'APPROVED', 1)""",
                (self.coord_a_uid,),
            )
            self.hosp_a_id = cur_h1.lastrowid
            db.execute("UPDATE users SET hospital_id = ? WHERE id = ?", (self.hosp_a_id, self.coord_a_uid))
            db.execute(
                "INSERT INTO user_roles (user_id, role, hospital_id, association_status) VALUES (?, 'hospital', ?, 'APPROVED')",
                (self.coord_a_uid, self.hosp_a_id),
            )

            # Seed Hospital B (id=2) + Coordinator B
            cur_u2 = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'hospital', 1)",
                ("coord.b@hospb.demo", generate_password_hash("CoordPass456!")),
            )
            self.coord_b_uid = cur_u2.lastrowid
            cur_h2 = db.execute(
                """INSERT INTO hospitals (user_id, hospital_name, license_number, official_email, contact_person, phone, address, city, registration_status, is_verified)
                   VALUES (?, 'Hospital Beta', 'LIC-BETA-02', 'coord.b@hospb.demo', 'Coordinator Beta', '+919800000002', '200 Beta Road', 'Mysuru', 'APPROVED', 1)""",
                (self.coord_b_uid,),
            )
            self.hosp_b_id = cur_h2.lastrowid
            db.execute("UPDATE users SET hospital_id = ? WHERE id = ?", (self.hosp_b_id, self.coord_b_uid))
            db.execute(
                "INSERT INTO user_roles (user_id, role, hospital_id, association_status) VALUES (?, 'hospital', ?, 'APPROVED')",
                (self.coord_b_uid, self.hosp_b_id),
            )

            # Seed Donors for isolation tests
            cur_du1 = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'donor', 1)",
                ("donor.alpha@donor.demo", generate_password_hash("DonorPass123!")),
            )
            self.donor_a_uid = cur_du1.lastrowid
            cur_d1 = db.execute(
                "INSERT INTO donors (user_id, full_name, blood_group, phone, city, registration_status, verification_level) VALUES (?, 'Donor Alpha', 'O+', '+919700000001', 'Bengaluru', 'ACTIVE', 2)",
                (self.donor_a_uid,),
            )
            self.donor_a_id = cur_d1.lastrowid
            doc_a_path = os.path.join(self.upload_dir, "donor_a_id.png")
            with open(doc_a_path, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\nFAKEPNG_A")
            db.execute(
                """INSERT INTO donor_verifications (donor_id, otp_verified, id_status, id_document_type, id_document_number, id_document_filename, declaration_verified, verification_badge, medical_status)
                   VALUES (?, 1, 'VERIFIED', 'AADHAAR', '123456789012', 'donor_a_id.png', 1, 'VERIFIED', 'PENDING_REVIEW')""",
                (self.donor_a_id,),
            )

            cur_du2 = db.execute(
                "INSERT INTO users (email, password_hash, role, is_active) VALUES (?, ?, 'donor', 1)",
                ("donor.beta@donor.demo", generate_password_hash("DonorPass123!")),
            )
            self.donor_b_uid = cur_du2.lastrowid
            cur_d2 = db.execute(
                "INSERT INTO donors (user_id, full_name, blood_group, phone, city, registration_status, verification_level) VALUES (?, 'Donor Beta', 'A+', '+919700000002', 'Mysuru', 'ACTIVE', 2)",
                (self.donor_b_uid,),
            )
            self.donor_b_id = cur_d2.lastrowid
            doc_b_path = os.path.join(self.upload_dir, "donor_b_id.png")
            with open(doc_b_path, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\nFAKEPNG_B")
            db.execute(
                """INSERT INTO donor_verifications (donor_id, otp_verified, id_status, id_document_type, id_document_number, id_document_filename, declaration_verified, verification_badge, medical_status, medical_hospital_id)
                   VALUES (?, 1, 'VERIFIED', 'AADHAAR', '987654321098', 'donor_b_id.png', 1, 'MEDICALLY_CONFIRMED', 'APPROVED', ?)""",
                (self.donor_b_id, self.hosp_b_id),
            )

            # Seed blood requests + donor responses
            cur_req_a = db.execute(
                "INSERT INTO blood_requests (request_code, hospital_id, patient_id_code, blood_group, units_needed, urgency_level, status) VALUES ('REQ-A-001', ?, 'PAT-A1', 'O+', 1, 'URGENT', 'ACTIVE')",
                (self.hosp_a_id,),
            )
            self.req_a_id = cur_req_a.lastrowid
            db.execute(
                "INSERT INTO donor_responses (request_id, donor_id, response) VALUES (?, ?, 'ACCEPT')",
                (self.req_a_id, self.donor_a_id),
            )

            cur_req_b = db.execute(
                "INSERT INTO blood_requests (request_code, hospital_id, patient_id_code, blood_group, units_needed, urgency_level, status) VALUES ('REQ-B-001', ?, 'PAT-B1', 'A+', 1, 'URGENT', 'ACTIVE')",
                (self.hosp_b_id,),
            )
            self.req_b_id = cur_req_b.lastrowid
            db.execute(
                "INSERT INTO donor_responses (request_id, donor_id, response) VALUES (?, ?, 'ACCEPT')",
                (self.req_b_id, self.donor_b_id),
            )
            db.commit()

    def tearDown(self):
        os.close(self.db_fd)
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def _get_csrf(self, client):
        resp = client.get("/api/auth/csrf")
        return resp.get_json()["csrf_token"]

    def _login(self, client, email, password, selected_role):
        token = self._get_csrf(client)
        return client.post(
            "/api/auth/login",
            json={"email": email, "password": password, "selected_role": selected_role},
            headers={"X-CSRFToken": token},
        )

    def _create_staff_via_coord(self, client, email="staff.a1@hospa.demo", full_name="Dr. Asha Rao", hospital_id=None):
        token = self._get_csrf(client)
        payload = {
            "full_name": full_name,
            "email": email,
            "phone": "+919811112222",
            "designation": "Medical Officer",
            "registration_number": "KMC-10293",
            "department": "Transfusion Medicine",
            "password": "StaffPassword123!",
            "declaration": True,
        }
        if hospital_id is not None:
            payload["hospital_id"] = hospital_id
        return client.post("/api/hospital/staff", json=payload, headers={"X-CSRFToken": token})

    def test_01_hospital_registration_creates_coordinator_account(self):
        client = self.app.test_client()
        token = self._get_csrf(client)
        res = client.post(
            "/api/auth/register/hospital",
            json={
                "hospital_name": "City Care Hospital",
                "contact_person": "Dr. Meera Nair",
                "email": "coord@citycare.demo",
                "phone": "+918041239000",
                "address": "42 Residency Road, Bengaluru",
                "license_number": "KA-CITY-9901",
                "city": "Bengaluru",
                "pin_code": "560025",
                "password": "CityCarePass123!",
                "declaration": True,
                "signature_data": SAMPLE_SIG,
            },
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        self.assertTrue(data["success"])
        with self.app.app_context():
            db = get_db()
            u = db.execute("SELECT id, role, hospital_id, is_active FROM users WHERE email = 'coord@citycare.demo'").fetchone()
            self.assertIsNotNone(u)
            self.assertEqual(u["role"], "hospital")
            self.assertEqual(u["is_active"], 1)
            self.assertIsNotNone(u["hospital_id"])
            h = db.execute("SELECT registration_status, is_verified, license_number FROM hospitals WHERE id = ?", (u["hospital_id"],)).fetchone()
            self.assertEqual(h["registration_status"], "PENDING_REVIEW")
            self.assertEqual(h["is_verified"], 0)
            self.assertEqual(h["license_number"], "KA-CITY-9901")

    def test_02_no_public_medical_staff_self_registration(self):
        client = self.app.test_client()
        res_404 = client.post("/api/auth/register/medical-staff", json={"email": "x@y.com"})
        self.assertEqual(res_404.status_code, 404)

        token = self._get_csrf(client)
        res_donor = client.post(
            "/api/auth/register/donor",
            json={
                "full_name": "Injected Role",
                "email": "inject@donor.demo",
                "blood_group": "O+",
                "phone": "+919876543210",
                "city": "Bengaluru",
                "password": "Password123!",
                "role": "medical_staff",
                "declaration": True,
                "signature_data": SAMPLE_SIG,
            },
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(res_donor.status_code, 201)
        with self.app.app_context():
            db = get_db()
            u = db.execute("SELECT role FROM users WHERE email = 'inject@donor.demo'").fetchone()
            self.assertEqual(u["role"], "donor")

    def test_03_coordinator_creates_separate_medical_staff_and_auto_authorizes(self):
        client = self.app.test_client()
        login_res = self._login(client, "coord.a@hospa.demo", "CoordPass123!", "hospital")
        self.assertEqual(login_res.status_code, 200)

        create_res = self._create_staff_via_coord(client)
        self.assertEqual(create_res.status_code, 201)
        body = create_res.get_json()
        self.assertTrue(body["success"])
        staff = body["staff"]
        self.assertEqual(staff["hospital_id"], self.hosp_a_id)
        self.assertEqual(staff["association_status"], "APPROVED")
        self.assertTrue(staff["is_active"])
        self.assertNotIn("password_hash", staff)

        # Verify CSRF enforcement on staff creation
        no_csrf = client.post(
            "/api/hospital/staff",
            json={"full_name": "No CSRF", "email": "nocsrf@hospa.demo", "designation": "MO", "password": "Password123!", "declaration": True},
        )
        self.assertEqual(no_csrf.status_code, 403)

    def test_04_coordinator_cannot_create_staff_for_another_hospital_or_duplicate_email(self):
        client = self.app.test_client()
        self._login(client, "coord.a@hospa.demo", "CoordPass123!", "hospital")

        # Attempt cross-hospital creation
        cross_res = self._create_staff_via_coord(client, email="cross@hospb.demo", hospital_id=self.hosp_b_id)
        self.assertEqual(cross_res.status_code, 403)

        # Duplicate email rejected safely without overwriting existing coordinator/staff
        dup_res = self._create_staff_via_coord(client, email="coord.b@hospb.demo")
        self.assertEqual(dup_res.status_code, 409)
        with self.app.app_context():
            db = get_db()
            u = db.execute("SELECT role, hospital_id FROM users WHERE email = 'coord.b@hospb.demo'").fetchone()
            self.assertEqual(u["role"], "hospital")
            self.assertEqual(u["hospital_id"], self.hosp_b_id)

    def test_05_separate_login_and_strict_role_separation(self):
        coord_client = self.app.test_client()
        self._login(coord_client, "coord.a@hospa.demo", "CoordPass123!", "hospital")
        self._create_staff_via_coord(coord_client, email="dr.asha@hospa.demo")

        # Coordinator cannot log in as medical_staff
        coord_as_med = self._login(self.app.test_client(), "coord.a@hospa.demo", "CoordPass123!", "medical_staff")
        self.assertEqual(coord_as_med.status_code, 403)

        # Coordinator cannot access medical staff endpoints
        self.assertEqual(coord_client.get("/api/medical/verification/queue").status_code, 403)
        self.assertEqual(coord_client.get("/medical/dashboard").status_code, 302)

        # Medical staff cannot log in as hospital coordinator
        staff_as_coord = self._login(self.app.test_client(), "dr.asha@hospa.demo", "StaffPassword123!", "hospital")
        self.assertEqual(staff_as_coord.status_code, 403)

        # Medical staff logs in with own credentials + selected_role=medical_staff
        staff_client = self.app.test_client()
        staff_login = self._login(staff_client, "dr.asha@hospa.demo", "StaffPassword123!", "medical_staff")
        self.assertEqual(staff_login.status_code, 200)
        self.assertEqual(staff_login.get_json()["redirect_url"], "/medical-staff-dashboard.html")

        # Medical staff cannot access coordinator-only staff management or blood request creation
        self.assertEqual(staff_client.get("/api/hospital/staff").status_code, 403)
        self.assertEqual(staff_client.get("/hospital/dashboard").status_code, 302)

    def test_06_coordinator_edit_deactivate_and_reactivate_staff(self):
        coord_client = self.app.test_client()
        self._login(coord_client, "coord.a@hospa.demo", "CoordPass123!", "hospital")
        create_res = self._create_staff_via_coord(coord_client, email="dr.vikram@hospa.demo", full_name="Dr. Vikram")
        staff_uid = create_res.get_json()["staff"]["user_id"]

        # Edit staff details
        tok = self._get_csrf(coord_client)
        edit_res = coord_client.patch(
            f"/api/hospital/staff/{staff_uid}",
            json={"full_name": "Dr. Vikram Sen", "phone": "+919822223333", "designation": "Senior Hematologist", "department": "Hematology"},
            headers={"X-CSRFToken": tok},
        )
        self.assertEqual(edit_res.status_code, 200)
        self.assertEqual(edit_res.get_json()["staff"]["full_name"], "Dr. Vikram Sen")

        # Deactivate staff
        tok = self._get_csrf(coord_client)
        deact_res = coord_client.post(
            f"/api/hospital/staff/{staff_uid}/status",
            json={"is_active": False},
            headers={"X-CSRFToken": tok},
        )
        self.assertEqual(deact_res.status_code, 200)
        self.assertFalse(deact_res.get_json()["is_active"])

        # Deactivated staff cannot log in
        staff_client = self.app.test_client()
        blocked = self._login(staff_client, "dr.vikram@hospa.demo", "StaffPassword123!", "medical_staff")
        self.assertEqual(blocked.status_code, 403)

        # Reactivate staff
        tok = self._get_csrf(coord_client)
        act_res = coord_client.post(
            f"/api/hospital/staff/{staff_uid}/status",
            json={"is_active": True},
            headers={"X-CSRFToken": tok},
        )
        self.assertEqual(act_res.status_code, 200)
        self.assertTrue(act_res.get_json()["is_active"])

        # Reactivated staff can log in
        ok = self._login(staff_client, "dr.vikram@hospa.demo", "StaffPassword123!", "medical_staff")
        self.assertEqual(ok.status_code, 200)

    def test_07_cross_hospital_staff_and_data_isolation(self):
        coord_a = self.app.test_client()
        self._login(coord_a, "coord.a@hospa.demo", "CoordPass123!", "hospital")
        staff_a_uid = self._create_staff_via_coord(coord_a, email="staff.a@hospa.demo").get_json()["staff"]["user_id"]

        coord_b = self.app.test_client()
        self._login(coord_b, "coord.b@hospb.demo", "CoordPass456!", "hospital")
        staff_b_uid = self._create_staff_via_coord(coord_b, email="staff.b@hospb.demo").get_json()["staff"]["user_id"]

        # Hospital B coordinator cannot see/edit/deactivate Hospital A staff
        list_b = coord_b.get("/api/hospital/staff").get_json()["staff"]
        self.assertTrue(all(s["user_id"] != staff_a_uid for s in list_b))
        tok_b = self._get_csrf(coord_b)
        self.assertEqual(
            coord_b.patch(f"/api/hospital/staff/{staff_a_uid}", json={"full_name": "Hack", "designation": "MO"}, headers={"X-CSRFToken": tok_b}).status_code,
            403,
        )
        self.assertEqual(
            coord_b.post(f"/api/hospital/staff/{staff_a_uid}/status", json={"is_active": False}, headers={"X-CSRFToken": tok_b}).status_code,
            403,
        )

        # Medical staff A can access Donor A ID doc (linked to Hospital A) but NOT Donor B ID doc (linked only to Hospital B)
        staff_a = self.app.test_client()
        self._login(staff_a, "staff.a@hospa.demo", "StaffPassword123!", "medical_staff")
        self.assertEqual(staff_a.get(f"/api/admin/verification/document/{self.donor_a_id}").status_code, 200)
        self.assertEqual(staff_a.get(f"/api/admin/verification/document/{self.donor_b_id}").status_code, 403)

        # Hospital A Level 3 queue excludes Donor B (whose clinical decision belongs to Hospital B)
        queue_a = staff_a.get("/api/medical/verification/queue").get_json()["queue"]
        self.assertTrue(any(q["donor_id"] == self.donor_a_id for q in queue_a))
        self.assertFalse(any(q["donor_id"] == self.donor_b_id for q in queue_a))

        # Medical staff A cannot overwrite Donor B's Level 3 decision or confirm Hospital B's donation
        tok_sa = self._get_csrf(staff_a)
        rev_b = staff_a.post(
            f"/api/medical/verification/{self.donor_b_id}/review",
            json={"decision": "REJECT", "doctor_name": "Dr. A", "reason": "Cross hospital test"},
            headers={"X-CSRFToken": tok_sa},
        )
        self.assertEqual(rev_b.status_code, 403)

        conf_b = staff_a.post(
            "/api/medical/donations/confirm",
            json={"donor_id": self.donor_b_id, "request_id": self.req_b_id, "doctor_name": "Dr. A", "donation_date": "2026-12-08", "units_donated": 1},
            headers={"X-CSRFToken": tok_sa},
        )
        self.assertEqual(conf_b.status_code, 403)


if __name__ == "__main__":
    unittest.main()
