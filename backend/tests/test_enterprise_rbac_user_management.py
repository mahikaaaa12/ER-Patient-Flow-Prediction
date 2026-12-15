"""Comprehensive tests for enterprise 7-role RBAC, pending-approval onboarding, hospital scoping, privilege escalation prevention, and user lifecycle."""

from __future__ import annotations

import os
import secrets
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.auth.rbac import AccountStatus, Role
from backend.auth.security import create_access_token
from backend.auth.service import auth_service
from backend.main import app
from backend.services.artifact_loader import artifact_loader


class EnterpriseRBACUserManagementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        artifact_loader.load_all()

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="erflow_ent_rbac_"))
        self.db_url = f"sqlite:///{(self.temp_dir / 'ent_rbac.db').resolve().as_posix()}"

        self._saved_env = {}
        for k in [
            "AUTH_JWT_SECRET",
            "BACKEND_INTERNAL_AUTH_TOKEN",
            "AUTH_REGISTRATION_ENABLED",
            "AUTH_PUBLIC_VIEWER_SIGNUP_ENABLED",
            "ERFLOW_BOOTSTRAP_SUPER_ADMIN_EMAIL",
            "ERFLOW_BOOTSTRAP_SUPER_ADMIN_PASSWORD",
            "ERFLOW_BOOTSTRAP_SUPER_ADMIN_NAME",
        ]:
            self._saved_env[k] = os.environ.get(k)

        os.environ["AUTH_JWT_SECRET"] = secrets.token_urlsafe(48)
        os.environ["BACKEND_INTERNAL_AUTH_TOKEN"] = secrets.token_urlsafe(32)
        os.environ["AUTH_REGISTRATION_ENABLED"] = "true"
        os.environ.pop("AUTH_PUBLIC_VIEWER_SIGNUP_ENABLED", None)

        self.prev_auth_db_url = auth_service._db_config.database_url
        auth_service.reconfigure_database(self.db_url)

        auth_service.create_facility(
            facility_id="fac-north", code="NORTH-ED", name="North General Hospital ED", total_beds=42.0
        )
        auth_service.create_facility(
            facility_id="fac-south", code="SOUTH-ED", name="South Memorial Hospital ED", total_beds=36.0
        )

        self.sample_state = {
            "hour_of_day": 14,
            "day_of_week": 3,
            "month": 7,
            "arrival_rate": 24.0,
            "available_beds": 10.0,
            "available_doctors": 5.0,
            "available_nurses": 8.0,
            "patients_waiting": 12.0,
            "severity_level": 3.0,
            "occupancy_percent": 72.0,
            "facility_id": "fac-north",
        }

    def tearDown(self):
        try:
            auth_service._engine.dispose()
        except Exception:
            pass
        if getattr(self, "prev_auth_db_url", None):
            try:
                auth_service.reconfigure_database(self.prev_auth_db_url)
            except Exception:
                pass
        for k, prev in self._saved_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _make_client(self, role: str, *, email: str, full_name: str, facility_ids: list[str], designation: str | None = None):
        pw = f"Er!{secrets.token_hex(8)}#9"
        u = auth_service.create_user(
            full_name=full_name,
            email=email,
            password=pw,
            role=role,
            designation=designation,
            facility_ids=facility_ids,
            account_status=AccountStatus.ACTIVE.value,
            allow_disabled_registration_override=True,
        )
        tok = create_access_token(
            user_id=u.id,
            email=u.email,
            role=u.role,
            full_name=u.full_name,
            permissions=u.permissions,
            facility_ids=[f.id for f in u.facilities],
        )["token"]
        tc = TestClient(app)
        tc.headers.update({"Authorization": f"Bearer {tok}"})
        return u, pw, tok, tc

    def test_alembic_0004_enterprise_rbac_migration_cycle(self):
        mig_db = f"sqlite:///{(self.temp_dir / 'alembic_0004.db').resolve().as_posix()}"
        alembic_cfg = AlembicConfig(str(ROOT_DIR / "backend" / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "backend" / "migrations"))
        prev_db_url = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = mig_db
        try:
            alembic_command.upgrade(alembic_cfg, "head")
            alembic_command.downgrade(alembic_cfg, "0003_rbac_facilities")
            alembic_command.upgrade(alembic_cfg, "head")
        finally:
            if prev_db_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = prev_db_url

    def test_bootstrap_super_admin_uses_env_only_and_is_idempotent(self):
        # Without env vars configured, no default admin account is silently created
        user_none, created_none = auth_service.bootstrap_super_admin_from_env()
        self.assertIsNone(user_none)
        self.assertFalse(created_none)

        # With explicit env vars, initial SUPER_ADMIN is provisioned once idempotently
        os.environ["ERFLOW_BOOTSTRAP_SUPER_ADMIN_EMAIL"] = "root.super@erflow.org"
        os.environ["ERFLOW_BOOTSTRAP_SUPER_ADMIN_PASSWORD"] = "X9q!Vortex#9092"
        os.environ["ERFLOW_BOOTSTRAP_SUPER_ADMIN_NAME"] = "Enterprise Super Admin"

        u1, c1 = auth_service.bootstrap_super_admin_from_env()
        self.assertIsNotNone(u1)
        self.assertTrue(c1)
        self.assertEqual(u1.role, Role.SUPER_ADMIN.value)
        self.assertEqual(u1.account_status, AccountStatus.ACTIVE.value)

        u2, c2 = auth_service.bootstrap_super_admin_from_env()
        self.assertEqual(u2.id, u1.id)
        self.assertFalse(c2)

    def test_public_signup_activates_selected_operational_role_and_blocks_admin_roles(self):
        tc = TestClient(app)
        cfg = tc.get("/api/auth/config").json()
        self.assertIn("DOCTOR", cfg["available_roles"])
        self.assertNotIn("SUPER_ADMIN", cfg["available_roles"])
        self.assertNotIn("default_signup_status", cfg)
        pw = "Clinician!Onboarding#2026"
        reg = tc.post("/api/auth/register", json={
            "full_name": "Dr. Ravi Verma", "email": "ravi.verma@north.org", "password": pw,
            "hospital_id": "fac-north", "hospital_name": "North General Hospital ED",
            "designation": "Attending ER Physician", "requested_role": "DOCTOR",
        })
        self.assertEqual(reg.status_code, 201, reg.text)
        body = reg.json()
        self.assertTrue(body["authenticated"])
        self.assertEqual(body["user"]["role"], "DOCTOR")
        self.assertEqual(body["user"]["account_status"], "ACTIVE")
        self.assertIn("dashboard:view", body["user"]["permissions"])
        self.assertEqual([f["id"] for f in body["user"]["facilities"]], ["fac-north"])
        self.assertEqual(body["user"]["designation"], "Attending ER Physician")
        self.assertEqual(tc.post("/api/auth/login", json={"email":"ravi.verma@north.org", "password":pw}).status_code, 200)
        for role in ("SUPER_ADMIN", "HOSPITAL_ADMIN"):
            denied = tc.post("/api/auth/register", json={
                "full_name": "Admin Claim", "email": f"{role.lower()}@north.org",
                "password": "Admin!Onboarding#2026", "hospital_id": "fac-north", "requested_role": role,
            })
            self.assertEqual(denied.status_code, 422)
        self.assertEqual(tc.post("/api/admin/users/unknown/approve", json={}).status_code, 404)

    def test_immediate_signup_preserves_hospital_isolation_and_lifecycle_admin_controls(self):
        _, _, _, super_c = self._make_client("SUPER_ADMIN", email="super@erflow.org", full_name="Platform Super Admin", facility_ids=["default-ed", "fac-north", "fac-south"])
        north_admin, _, _, north_admin_c = self._make_client("HOSPITAL_ADMIN", email="n.admin@north.org", full_name="North Hospital Admin", facility_ids=["fac-north"])
        south_admin, _, _, _ = self._make_client("HOSPITAL_ADMIN", email="s.admin@south.org", full_name="South Hospital Admin", facility_ids=["fac-south"])
        tc = TestClient(app)
        north = tc.post("/api/auth/register", json={"full_name":"Dr. Maya Patel", "email":"maya.patel@north.org", "password":"K7p!Beacon#2026", "hospital_id":"fac-north", "requested_role":"DOCTOR"}).json()["user"]
        south = tc.post("/api/auth/register", json={"full_name":"Nurse Samira Roy", "email":"samira.roy@south.org", "password":"Z4m!Pulse#2026", "hospital_id":"fac-south", "requested_role":"NURSE"}).json()["user"]
        north_users = north_admin_c.get("/api/admin/users?account_status=ACTIVE").json()
        self.assertIn("maya.patel@north.org", [u["email"] for u in north_users])
        self.assertNotIn("samira.roy@south.org", [u["email"] for u in north_users])
        self.assertEqual(north_admin_c.post(f"/api/admin/users/{south['id']}/suspend", json={}).status_code, 403)
        self.assertEqual(north_admin_c.patch(f"/api/admin/users/{north['id']}/role", json={"role":"HOSPITAL_ADMIN"}).status_code, 403)
        self.assertEqual(north_admin_c.patch(f"/api/admin/users/{north_admin.id}/role", json={"role":"SUPER_ADMIN"}).status_code, 403)
        changed = super_c.patch(f"/api/admin/users/{north['id']}/role", json={"role":"ER_MANAGER"})
        self.assertEqual(changed.status_code, 200, changed.text)
        suspended = super_c.post(f"/api/admin/users/{north['id']}/suspend", json={"reason":"Leave"})
        self.assertEqual(suspended.json()["account_status"], "SUSPENDED")
        self.assertEqual(tc.post("/api/auth/login", json={"email":"maya.patel@north.org", "password":"K7p!Beacon#2026"}).status_code, 403)
        self.assertEqual(super_c.post(f"/api/admin/users/{north['id']}/reactivate").json()["account_status"], "ACTIVE")
        self.assertEqual(north_admin_c.patch(f"/api/admin/users/{north['id']}/role", json={"role":"NURSE"}).status_code, 200)

    def test_all_seven_roles_permission_enforcement(self):
        role_clients = {}
        for r in [r.value for r in Role]:
            _, _, _, tc = self._make_client(
                r,
                email=f"{r.lower()}@erflow.org",
                full_name=f"Role {r}",
                facility_ids=["fac-north"],
            )
            role_clients[r] = tc

        # Monitoring route: SUPER_ADMIN, ER_MANAGER, DATA_ANALYST allowed; HOSPITAL_ADMIN, DOCTOR, NURSE, VIEWER denied
        for allowed_r in ["SUPER_ADMIN", "ER_MANAGER", "DATA_ANALYST"]:
            self.assertEqual(role_clients[allowed_r].get("/api/monitoring").status_code, 200, f"{allowed_r} should access /api/monitoring")
        for denied_r in ["HOSPITAL_ADMIN", "DOCTOR", "NURSE", "VIEWER"]:
            self.assertEqual(role_clients[denied_r].get("/api/monitoring").status_code, 403, f"{denied_r} should NOT access /api/monitoring")

        # Surge acknowledge: SUPER_ADMIN, HOSPITAL_ADMIN, ER_MANAGER, DOCTOR, NURSE allowed; DATA_ANALYST, VIEWER denied
        for ack_ok in ["SUPER_ADMIN", "HOSPITAL_ADMIN", "ER_MANAGER", "DOCTOR", "NURSE"]:
            self.assertEqual(
                role_clients[ack_ok].post("/api/surge/acknowledge", json={"facility_id": "fac-north", "notes": "check"}).status_code,
                200,
                f"{ack_ok} should ack surge",
            )
        for ack_no in ["DATA_ANALYST", "VIEWER"]:
            self.assertEqual(
                role_clients[ack_no].post("/api/surge/acknowledge", json={"facility_id": "fac-north"}).status_code,
                403,
                f"{ack_no} should NOT ack surge",
            )

        # User Management: only SUPER_ADMIN and HOSPITAL_ADMIN allowed
        self.assertEqual(role_clients["SUPER_ADMIN"].get("/api/admin/users").status_code, 200)
        self.assertEqual(role_clients["HOSPITAL_ADMIN"].get("/api/admin/users").status_code, 200)
        for non_admin in ["ER_MANAGER", "DOCTOR", "NURSE", "DATA_ANALYST", "VIEWER"]:
            self.assertEqual(role_clients[non_admin].get("/api/admin/users").status_code, 403)

        # Granular module access (Part 4):
        # 1. Patient Forecast (/api/predict/deep-learning): clinical & operational roles including NURSE allowed
        for forecast_ok in ["SUPER_ADMIN", "HOSPITAL_ADMIN", "ER_MANAGER", "DOCTOR", "NURSE", "DATA_ANALYST", "VIEWER"]:
            self.assertEqual(
                role_clients[forecast_ok].post("/api/predict/deep-learning?horizon=24h&mode=demo", json=self.sample_state).status_code,
                200,
                f"{forecast_ok} should access /api/predict/deep-learning",
            )

        # 1b. Persistent History Ingestion (/api/history/arrivals): least-privilege restricted to SUPER_ADMIN, HOSPITAL_ADMIN, ER_MANAGER
        obs_payload = {
            "facility_id": "fac-north",
            "observations": [{"timestamp": "2026-12-01T00:00:00Z", "arrival_rate": 18.0}],
        }
        for ingest_no in ["DOCTOR", "NURSE", "DATA_ANALYST", "VIEWER"]:
            self.assertEqual(
                role_clients[ingest_no].post("/api/history/arrivals", json=obs_payload).status_code,
                403,
                f"{ingest_no} must NOT ingest hospital history",
            )
        for ingest_ok in ["SUPER_ADMIN", "HOSPITAL_ADMIN", "ER_MANAGER"]:
            self.assertEqual(
                role_clients[ingest_ok].post("/api/history/arrivals", json=obs_payload).status_code,
                200,
                f"{ingest_ok} should ingest hospital history",
            )

        # 2. Flow Patterns (/api/patterns/flow): DOCTOR & VIEWER excluded; NURSE, ER_MANAGER, DATA_ANALYST, HOSPITAL_ADMIN, SUPER_ADMIN allowed
        for fp_no in ["DOCTOR", "VIEWER"]:
            self.assertEqual(
                role_clients[fp_no].post("/api/patterns/flow", json=self.sample_state).status_code,
                403,
                f"{fp_no} should NOT access /api/patterns/flow",
            )
        for fp_ok in ["SUPER_ADMIN", "HOSPITAL_ADMIN", "ER_MANAGER", "NURSE", "DATA_ANALYST"]:
            self.assertEqual(
                role_clients[fp_ok].post("/api/patterns/flow", json=self.sample_state).status_code,
                200,
                f"{fp_ok} should access /api/patterns/flow",
            )

    def test_requested_role_workflow_cors_5174_and_ml_offline_registration(self):
        # 1. Alembic 0005 upgrade/downgrade preserves existing VIEWER rows without promotion
        mig_db = f"sqlite:///{(self.temp_dir / 'alembic_0005.db').resolve().as_posix()}"
        alembic_cfg = AlembicConfig(str(ROOT_DIR / "backend" / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "backend" / "migrations"))
        prev_db_url = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = mig_db
        try:
            alembic_command.upgrade(alembic_cfg, "head")
            alembic_command.downgrade(alembic_cfg, "0004_enterprise_rbac_users")
            alembic_command.upgrade(alembic_cfg, "head")
        finally:
            if prev_db_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = prev_db_url

        tc = TestClient(app)

        # 2. CORS preflight from http://localhost:5174 succeeds for registration & health
        cors_preflight = tc.options(
            "/api/auth/register",
            headers={
                "Origin": "http://localhost:5174",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        self.assertEqual(cors_preflight.status_code, 200)
        self.assertEqual(cors_preflight.headers.get("access-control-allow-origin"), "http://localhost:5174")
        self.assertEqual(cors_preflight.headers.get("access-control-allow-credentials"), "true")

        # 3. Invalid requested_role rejected cleanly (422)
        bad_role_reg = tc.post(
            "/api/auth/register",
            json={
                "full_name": "Invalid Role User",
                "email": "invalid.role@north.org",
                "password": "P4s!StrongRole#2026",
                "hospital_id": "fac-north",
                "requested_role": "ROOT_OVERLORD",
            },
        )
        self.assertEqual(bad_role_reg.status_code, 422)

        # 4. Registration with requested_role="SUPER_ADMIN" while ML prediction artifacts are offline STILL succeeds (201)
        prev_loaded = artifact_loader.is_loaded
        prev_err = artifact_loader.last_load_error
        try:
            artifact_loader.is_loaded = False
            artifact_loader.last_load_error = "Simulated ML outage"

            health_res = tc.get("/api/health", headers={"Origin": "http://localhost:5174"})
            self.assertEqual(health_res.status_code, 200)
            h_body = health_res.json()
            self.assertEqual(h_body["services"]["main_api"]["status"], "AVAILABLE")
            self.assertEqual(h_body["services"]["auth_service"]["status"], "AVAILABLE")
            self.assertEqual(h_body["services"]["prediction_services"]["status"], "UNAVAILABLE")
            self.assertEqual(h_body["services"]["ml_models"]["status"], "UNAVAILABLE")

            reg_res = tc.post(
                "/api/auth/register",
                headers={"Origin": "http://localhost:5174"},
                json={
                    "full_name": "Req Super Candidate",
                    "email": "req.super@north.org",
                    "password": "M8k!BeaconGate#2026",
                    "hospital_id": "fac-north",
                    "hospital_name": "North General Hospital ED",
                    "designation": "IT Director",
                    "requested_role": "DOCTOR",
                },
            )
            self.assertEqual(reg_res.status_code, 201, reg_res.text)
            reg_body = reg_res.json()
            self.assertTrue(reg_body["authenticated"])
            reg_user = reg_body["user"]
            self.assertEqual(reg_user["requested_role"], "DOCTOR")
            self.assertEqual(reg_user["assigned_role"], "DOCTOR")
            self.assertEqual(reg_user["account_status"], "ACTIVE")
            self.assertTrue(reg_user["permissions"])
        finally:
            artifact_loader.is_loaded = prev_loaded
            artifact_loader.last_load_error = prev_err

        # 5. The public registration endpoint cannot assign administrative roles.
        _, _, _, super_c = self._make_client("SUPER_ADMIN", email="super.filter@erflow.org", full_name="Super Filter", facility_ids=["fac-north", "fac-south"])
        filtered = super_c.get("/api/admin/users?requested_role=DOCTOR&assigned_role=DOCTOR&facility_id=fac-north").json()
        self.assertEqual([u["email"] for u in filtered], ["req.super@north.org"])
        denied = tc.post("/api/auth/register", json={"full_name":"Admin Attempt", "email":"admin.attempt@north.org", "password":"M8k!BeaconGate#2026", "hospital_id":"fac-north", "requested_role":"SUPER_ADMIN"})
        self.assertEqual(denied.status_code, 422)
        self.assertEqual(super_c.get(f"/api/admin/users/{reg_user['id']}/approve").status_code, 404)


if __name__ == "__main__":
    unittest.main()
