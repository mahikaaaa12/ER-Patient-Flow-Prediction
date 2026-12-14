"""Comprehensive authentication, authorization, CSRF, rate-limit, and cross-service security tests."""

from __future__ import annotations

import logging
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
CHATBOT_DIR = ROOT_DIR / "chatbot"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.auth.config import ACCESS_COOKIE_NAME, CSRF_COOKIE_NAME, REFRESH_COOKIE_NAME, AuthConfigurationError, get_auth_config
from backend.auth.rate_limiter import login_rate_limiter
from backend.auth.security import (
    create_access_token,
    hash_password,
    validate_password_strength,
    verify_password,
)
from backend.auth.service import auth_service
from backend.services.artifact_loader import artifact_loader
from backend.main import app


class _LogCaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(self.format(record))


class AuthenticationSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        artifact_loader.load_all()

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="erflow_auth_suite_"))
        self.db_url = f"sqlite:///{(self.temp_dir / 'auth_suite.db').resolve().as_posix()}"
        self.prev_jwt = os.environ.get("AUTH_JWT_SECRET")
        self.prev_internal = os.environ.get("BACKEND_INTERNAL_AUTH_TOKEN")
        self.prev_reg = os.environ.get("AUTH_REGISTRATION_ENABLED")
        self.prev_pub_viewer = os.environ.get("AUTH_PUBLIC_VIEWER_SIGNUP_ENABLED")
        self.prev_rate_max = os.environ.get("AUTH_LOGIN_RATE_LIMIT_MAX_ATTEMPTS")

        os.environ["AUTH_JWT_SECRET"] = secrets.token_urlsafe(48)
        os.environ["BACKEND_INTERNAL_AUTH_TOKEN"] = secrets.token_urlsafe(32)
        os.environ["AUTH_REGISTRATION_ENABLED"] = "true"
        os.environ["AUTH_PUBLIC_VIEWER_SIGNUP_ENABLED"] = "true"
        os.environ["AUTH_LOGIN_RATE_LIMIT_MAX_ATTEMPTS"] = "5"
        login_rate_limiter.reset()

        self.prev_auth_db_url = auth_service._db_config.database_url
        auth_service.reconfigure_database(self.db_url)
        self.client = TestClient(app)

    def tearDown(self):
        for key, prev in [
            ("AUTH_JWT_SECRET", self.prev_jwt),
            ("BACKEND_INTERNAL_AUTH_TOKEN", self.prev_internal),
            ("AUTH_REGISTRATION_ENABLED", self.prev_reg),
            ("AUTH_PUBLIC_VIEWER_SIGNUP_ENABLED", self.prev_pub_viewer),
            ("AUTH_LOGIN_RATE_LIMIT_MAX_ATTEMPTS", self.prev_rate_max),
        ]:
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev
        try:
            auth_service._engine.dispose()
        except Exception:
            pass
        if getattr(self, "prev_auth_db_url", None):
            try:
                auth_service.reconfigure_database(self.prev_auth_db_url)
            except Exception:
                pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_alembic_0002_auth_migration_upgrade_and_downgrade(self):
        mig_db = f"sqlite:///{(self.temp_dir / 'alembic_auth.db').resolve().as_posix()}"
        alembic_cfg = AlembicConfig(str(ROOT_DIR / "backend" / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "backend" / "migrations"))
        prev_db_url = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = mig_db
        try:
            alembic_command.upgrade(alembic_cfg, "head")
            alembic_command.downgrade(alembic_cfg, "0001_action_queue")
            alembic_command.upgrade(alembic_cfg, "head")
        finally:
            if prev_db_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = prev_db_url

    def test_argon2id_password_hashing_and_validation(self):
        raw_pw = "Clinician!Flow#2026"
        hashed = hash_password(raw_pw)
        self.assertTrue(hashed.startswith("$argon2id$"))
        self.assertNotIn(raw_pw, hashed)
        self.assertTrue(verify_password(hashed, raw_pw))
        self.assertFalse(verify_password(hashed, "WrongPassword!123"))

        # Reject weak passwords
        for weak in ["Short1!", "alllowercase123!", "ALLUPPERCASE123!", "NoDigitsPassword!", "NoSpecialChar123"]:
            with self.assertRaises(ValueError):
                validate_password_strength(weak)
        with self.assertRaises(ValueError):
            validate_password_strength("Clinician!12345", email="clinician@hospital.org")

    def test_production_requires_env_jwt_secret(self):
        prev_env = os.environ.get("APP_ENV")
        os.environ["APP_ENV"] = "production"
        os.environ.pop("AUTH_JWT_SECRET", None)
        os.environ.pop("ERFLOW_AUTH_SECRET_KEY", None)
        try:
            with self.assertRaises(AuthConfigurationError):
                get_auth_config()
        finally:
            if prev_env is None:
                os.environ.pop("APP_ENV", None)
            else:
                os.environ["APP_ENV"] = prev_env

    def test_valid_registration_login_me_and_log_sanitization(self):
        capture = _LogCaptureHandler()
        auth_logger = logging.getLogger("erflow.auth_service")
        auth_logger.addHandler(capture)
        pw = "Emergency!Dept#9021"
        try:
            reg = self.client.post(
                "/api/auth/register",
                json={
                    "full_name": "Dr. Maya Lin",
                    "email": "Maya.Lin@hospital.org",
                    "password": pw,
                    "hospital_id": "default-ed",
                    "requested_role": "DOCTOR",
                },
            )
            self.assertEqual(reg.status_code, 201, reg.text)
            body = reg.json()
            self.assertTrue(body["authenticated"])
            self.assertEqual(body["user"]["email"], "maya.lin@hospital.org")
            self.assertEqual(body["user"]["role"], "DOCTOR")
            self.assertEqual(body["user"]["requested_role"], "DOCTOR")
            self.assertEqual(body["user"]["account_status"], "ACTIVE")
            self.assertEqual([f["id"] for f in body["user"]["facilities"]], ["default-ed"])
            self.assertNotIn("hashed_password", reg.text)
            self.assertNotIn(pw, reg.text)
            self.assertIn(ACCESS_COOKIE_NAME, reg.cookies)
            self.assertIn(REFRESH_COOKIE_NAME, reg.cookies)
            self.assertIn(CSRF_COOKIE_NAME, reg.cookies)
            login = reg
            body = reg.json()

            # Authenticated /api/auth/me works via HttpOnly cookie
            me = self.client.get("/api/auth/me")
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["user"]["email"], "maya.lin@hospital.org")
            csrf_token = me.json()["csrf_token"]

            # State-changing ML endpoint protected against CSRF when cookie-authenticated
            csrf_fail = self.client.post("/api/predict/waiting-time", json={"arrival_rate": 20.0})
            self.assertEqual(csrf_fail.status_code, 403)
            self.assertEqual(csrf_fail.json()["error"]["code"], "CSRF_VALIDATION_FAILED")

            # Passing matching X-CSRF-Token succeeds
            csrf_ok = self.client.post(
                "/api/predict/waiting-time",
                json={"arrival_rate": 20.0, "available_beds": 10, "available_doctors": 5, "available_nurses": 8, "patients_waiting": 12, "occupancy_percent": 75.0, "severity_level": 3.0, "hour_of_day": 14, "day_of_week": 2, "month": 7},
                headers={"X-CSRF-Token": csrf_token},
            )
            self.assertEqual(csrf_ok.status_code, 200, csrf_ok.text)

            # Verify sensitive password/secrets never appeared in auth logs
            combined_logs = "\n".join(capture.records)
            self.assertNotIn(pw, combined_logs)
            self.assertNotIn(os.environ["AUTH_JWT_SECRET"], combined_logs)
        finally:
            auth_logger.removeHandler(capture)

    def test_registration_disabled_and_invalid_login_generic_and_rate_limit(self):
        user_pw = "Kestrel!9982#Alpha"
        auth_service.create_user(
            full_name="Triage Lead",
            email="lead@hospital.org",
            password=user_pw,
            role="CLINICIAN",
            allow_disabled_registration_override=True,
        )

        # Disabled registration rejects new public signups cleanly
        os.environ["AUTH_REGISTRATION_ENABLED"] = "false"
        reg_disabled = self.client.post(
            "/api/auth/register",
            json={"full_name": "Blocked User", "email": "new@hospital.org", "password": "Valid!Password#12"},
        )
        self.assertEqual(reg_disabled.status_code, 403)
        self.assertEqual(reg_disabled.json()["error"]["code"], "REGISTRATION_DISABLED")

        # Unknown email vs wrong password return identical generic error message
        bad_unknown = self.client.post(
            "/api/auth/login",
            json={"email": "nonexistent@hospital.org", "password": "Some!Password#12"},
        )
        bad_wrong_pw = self.client.post(
            "/api/auth/login",
            json={"email": "lead@hospital.org", "password": "Wrong!Password#12"},
        )
        self.assertEqual(bad_unknown.status_code, 401)
        self.assertEqual(bad_wrong_pw.status_code, 401)
        self.assertEqual(bad_unknown.json()["error"]["message"], bad_wrong_pw.json()["error"]["message"])

        # Rate limit blocks brute-force after 5 failed attempts (2 above + 3 more -> 429 on 6th)
        for _ in range(3):
            r = self.client.post(
                "/api/auth/login",
                json={"email": "lead@hospital.org", "password": "Wrong!Password#12"},
            )
            self.assertEqual(r.status_code, 401)

        blocked = self.client.post(
            "/api/auth/login",
            json={"email": "lead@hospital.org", "password": user_pw},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)

    def test_missing_expired_and_invalid_tokens_rejected_on_protected_endpoints(self):
        unauth_client = TestClient(app)
        protected_routes = [
            ("GET", "/api/auth/me"),
            ("GET", "/api/monitoring"),
            ("POST", "/api/predict/supervised"),
            ("POST", "/api/predict/waiting-time"),
            ("POST", "/api/patterns/flow"),
            ("POST", "/api/surge/detect"),
            ("POST", "/api/forecast/arrivals"),
            ("GET", "/api/dashboard/overview"),
            ("GET", "/api/orchestrator/analyze"),
            ("GET", "/api/orchestrator/action-queue"),
            ("GET", "/api/admin/users"),
        ]
        for method, path in protected_routes:
            resp = unauth_client.request(method, path)
            self.assertEqual(resp.status_code, 401, f"Expected 401 on {method} {path}, got {resp.status_code}")

        # Public endpoints remain accessible without credentials (no sensitive data)
        self.assertEqual(unauth_client.get("/api/health").status_code, 200)
        self.assertEqual(unauth_client.get("/api/auth/config").status_code, 200)

        # Invalid token -> 401
        inv = unauth_client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.valid.jwt"})
        self.assertEqual(inv.status_code, 401)

        # Expired token -> 401 TOKEN_EXPIRED
        u = auth_service.create_user(
            full_name="Expired Tester",
            email="expired@hospital.org",
            password="Valid!Password#2026",
            allow_disabled_registration_override=True,
        )
        expired_tok = create_access_token(
            user_id=u.id,
            email=u.email,
            role=u.role,
            full_name=u.full_name,
            ttl_seconds=-10,
        )["token"]
        exp_resp = unauth_client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_tok}"})
        self.assertEqual(exp_resp.status_code, 401)
        self.assertEqual(exp_resp.json()["error"]["code"], "TOKEN_EXPIRED")

    def test_logout_revokes_access_and_refresh_tokens_and_refresh_rotation_detects_replay(self):
        pw = "Falcon!7741#Delta"
        user = auth_service.create_user(
            full_name="Session Tester",
            email="session@hospital.org",
            password=pw,
            allow_disabled_registration_override=True,
        )
        login_resp = self.client.post("/api/auth/login", json={"email": user.email, "password": pw})
        self.assertEqual(login_resp.status_code, 200)
        csrf_1 = login_resp.json()["csrf_token"]
        old_refresh = self.client.cookies.get(REFRESH_COOKIE_NAME)

        # Valid refresh rotates refresh token and issues new CSRF
        ref_resp = self.client.post("/api/auth/refresh", headers={"X-CSRF-Token": csrf_1})
        self.assertEqual(ref_resp.status_code, 200)
        csrf_2 = ref_resp.json()["csrf_token"]

        # Replaying old rotated refresh token is rejected and revokes token family
        replay_client = TestClient(app)
        replay_client.cookies.set(REFRESH_COOKIE_NAME, old_refresh)
        replay_client.cookies.set(CSRF_COOKIE_NAME, csrf_2)
        replay_resp = replay_client.post("/api/auth/refresh", headers={"X-CSRF-Token": csrf_2})
        self.assertEqual(replay_resp.status_code, 401)

        # Family revoked -> current refresh also fails
        self.assertEqual(self.client.post("/api/auth/refresh", headers={"X-CSRF-Token": csrf_2}).status_code, 401)

        # Re-login and test logout immediately blacklists the active access token
        login2 = self.client.post("/api/auth/login", json={"email": user.email, "password": pw})
        self.assertEqual(login2.status_code, 200)
        access_tok = self.client.cookies.get(ACCESS_COOKIE_NAME)
        csrf_3 = login2.json()["csrf_token"]

        out = self.client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_3})
        self.assertEqual(out.status_code, 200)

        # Reusing captured access token after logout MUST fail with 401
        stale_client = TestClient(app)
        reused = stale_client.get("/api/auth/me", headers={"Authorization": f"Bearer {access_tok}"})
        self.assertEqual(reused.status_code, 401)

    def test_disabled_account_and_admin_rbac_enforcement(self):
        pw = "Orchid!4421#Bravo"
        clinician = auth_service.create_user(
            full_name="Clinic Staff",
            email="staff@hospital.org",
            password=pw,
            role="CLINICIAN",
            allow_disabled_registration_override=True,
        )
        admin = auth_service.create_user(
            full_name="System Admin",
            email="admin@hospital.org",
            password="Granite!8831#Omega",
            role="ADMIN",
            allow_disabled_registration_override=True,
        )

        # Non-admin blocked from /api/admin/users
        staff_login = self.client.post("/api/auth/login", json={"email": clinician.email, "password": pw})
        self.assertEqual(staff_login.status_code, 200)
        staff_access = self.client.cookies.get(ACCESS_COOKIE_NAME)
        self.assertEqual(
            self.client.get("/api/admin/users", headers={"Authorization": f"Bearer {staff_access}"}).status_code,
            403,
        )

        # Admin authenticates and deactivates clinician account
        admin_client = TestClient(app)
        adm_login = admin_client.post(
            "/api/auth/login", json={"email": admin.email, "password": "Granite!8831#Omega"}
        )
        self.assertEqual(adm_login.status_code, 200)
        adm_csrf = adm_login.json()["csrf_token"]

        deact = admin_client.post(
            f"/api/admin/users/{clinician.id}/deactivate",
            headers={"X-CSRF-Token": adm_csrf},
        )
        self.assertEqual(deact.status_code, 200)
        self.assertEqual(deact.json()["account_status"], "DISABLED")

        # Existing access token of disabled account is immediately rejected with 403
        blocked_me = TestClient(app).get("/api/auth/me", headers={"Authorization": f"Bearer {staff_access}"})
        self.assertEqual(blocked_me.status_code, 403)

        # New login attempt with disabled account also fails with 403 ACCOUNT_DISABLED
        login_disabled = TestClient(app).post("/api/auth/login", json={"email": clinician.email, "password": pw})
        self.assertEqual(login_disabled.status_code, 403)
        self.assertEqual(login_disabled.json()["error"]["code"], "ACCOUNT_DISABLED")

    def test_cross_service_chatbot_to_backend_authentication(self):
        import httpx

        if str(CHATBOT_DIR) not in sys.path:
            sys.path.insert(0, str(CHATBOT_DIR))

        from app.ml_service.backend_client import backend_client
        from main import app as chatbot_app

        # Build synchronous ASGI transport to backend_app
        backend_tc = TestClient(app)

        def _handler(request: httpx.Request) -> httpx.Response:
            return backend_tc.request(
                method=request.method,
                url=str(request.url),
                headers=dict(request.headers),
                content=request.content,
            )

        orig_transport = backend_client._transport
        orig_tok = backend_client._explicit_token
        backend_client.set_transport(httpx.MockTransport(_handler))
        backend_client._explicit_token = os.environ["BACKEND_INTERNAL_AUTH_TOKEN"]

        try:
            cb_client = TestClient(chatbot_app)

            # 1. Unauthenticated chatbot access -> 401
            self.assertEqual(cb_client.post("/api/chat", json={"message": "What is wait time?"}).status_code, 401)
            self.assertEqual(cb_client.post("/api/rag/query", json={"query": "ESI level 1"}).status_code, 401)

            # 2. Invalid internal service token direct to backend -> 403
            bad_svc = TestClient(app).post(
                "/api/internal/auth/introspect",
                json={"token": "x"},
                headers={"X-Internal-Service-Token": "wrong-service-token"},
            )
            self.assertEqual(bad_svc.status_code, 403)

            # 3. Authenticated user accesses chatbot -> chatbot verifies JWT + backend introspection + forwards internal token
            pw = "Zephyr!9988#Clinic"
            u = auth_service.create_user(
                full_name="Cross Service User",
                email="cross@hospital.org",
                password=pw,
                role="CHARGE_NURSE",
                facility_ids=["default-ed"],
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

            cb_ok = cb_client.post(
                "/api/chat",
                json={"message": "What is the current waiting time?"},
                headers={"Authorization": f"Bearer {tok}"},
            )
            self.assertEqual(cb_ok.status_code, 200, cb_ok.text)

            # 4. Deactivate user -> chatbot MUST reject token on next call via backend introspection!
            auth_service.set_account_status(u.id, "DISABLED")
            cb_revoked = cb_client.post(
                "/api/chat",
                json={"message": "Status check"},
                headers={"Authorization": f"Bearer {tok}"},
            )
            self.assertEqual(cb_revoked.status_code, 401)

            # Suspended accounts are rejected through the same authoritative introspection path.
            auth_service.set_account_status(u.id, "ACTIVE")
            auth_service.set_account_status(u.id, "SUSPENDED")
            cb_suspended = cb_client.post(
                "/api/chat",
                json={"message": "Suspension check"},
                headers={"Authorization": f"Bearer {tok}"},
            )
            self.assertEqual(cb_suspended.status_code, 401)
        finally:
            backend_client.set_transport(orig_transport)
            backend_client._explicit_token = orig_tok


if __name__ == "__main__":
    unittest.main()
