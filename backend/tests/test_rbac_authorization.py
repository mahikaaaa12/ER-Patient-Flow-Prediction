"""Comprehensive tests for RBAC roles, permissions, facility isolation, assignment ownership, audit logs, and chatbot restrictions."""

from __future__ import annotations

import importlib
import os
import secrets
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import httpx
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
CHATBOT_DIR = ROOT_DIR / "chatbot"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.auth.rbac import DEFAULT_FACILITY_ID, Role
from backend.auth.security import create_access_token
from backend.auth.service import auth_service
from backend.main import app
from backend.services.action_queue_service import EDActionQueueService
from backend.services.artifact_loader import artifact_loader

orchestrator_router = importlib.import_module("backend.routers.orchestrator_router")


class RBACAuthorizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        artifact_loader.load_all()

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="erflow_rbac_"))
        self.db_url = f"sqlite:///{(self.temp_dir / 'rbac_test.db').resolve().as_posix()}"
        self.prev_jwt = os.environ.get("AUTH_JWT_SECRET")
        self.prev_internal = os.environ.get("BACKEND_INTERNAL_AUTH_TOKEN")
        self.prev_reg = os.environ.get("AUTH_REGISTRATION_ENABLED")
        self.prev_pub_viewer = os.environ.get("AUTH_PUBLIC_VIEWER_SIGNUP_ENABLED")

        os.environ["AUTH_JWT_SECRET"] = secrets.token_urlsafe(48)
        os.environ["BACKEND_INTERNAL_AUTH_TOKEN"] = secrets.token_urlsafe(32)
        os.environ["AUTH_REGISTRATION_ENABLED"] = "true"
        os.environ["AUTH_PUBLIC_VIEWER_SIGNUP_ENABLED"] = "true"

        self.prev_auth_db_url = auth_service._db_config.database_url
        auth_service.reconfigure_database(self.db_url)

        self.aq_service = EDActionQueueService(database_url=self.db_url, auto_create_tables=False)
        self.orig_aq_service = orchestrator_router.action_queue_service
        orchestrator_router.action_queue_service = self.aq_service

        # Create two distinct facilities in addition to default-ed
        self.fac_north = auth_service.create_facility(
            facility_id="fac-north", code="NORTH-ED", name="North Campus ED", total_beds=40.0
        )
        self.fac_south = auth_service.create_facility(
            facility_id="fac-south", code="SOUTH-ED", name="South Campus ED", total_beds=30.0
        )

        self.state_payload = {
            "hour_of_day": 15,
            "day_of_week": 2,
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
        orchestrator_router.action_queue_service = self.orig_aq_service
        try:
            self.aq_service._engine.dispose()
        except Exception:
            pass
        try:
            auth_service._engine.dispose()
        except Exception:
            pass
        if getattr(self, "prev_auth_db_url", None):
            try:
                auth_service.reconfigure_database(self.prev_auth_db_url)
            except Exception:
                pass
        for key, prev in [
            ("AUTH_JWT_SECRET", self.prev_jwt),
            ("BACKEND_INTERNAL_AUTH_TOKEN", self.prev_internal),
            ("AUTH_REGISTRATION_ENABLED", self.prev_reg),
            ("AUTH_PUBLIC_VIEWER_SIGNUP_ENABLED", self.prev_pub_viewer),
        ]:
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_client_for_role(self, role: str, *, email: str, full_name: str, facility_ids: list[str]):
        pw = f"Zx!{secrets.token_hex(8)}#9"
        user = auth_service.create_user(
            full_name=full_name,
            email=email,
            password=pw,
            role=role,
            facility_ids=facility_ids,
            allow_disabled_registration_override=True,
        )
        tok = create_access_token(
            user_id=user.id,
            email=user.email,
            role=user.role,
            full_name=user.full_name,
            permissions=user.permissions,
            facility_ids=[f.id for f in user.facilities],
        )["token"]
        tc = TestClient(app)
        tc.headers.update({"Authorization": f"Bearer {tok}"})
        return user, tok, tc

    def test_alembic_0003_rbac_migration_cycle(self):
        mig_db = f"sqlite:///{(self.temp_dir / 'alembic_rbac.db').resolve().as_posix()}"
        alembic_cfg = AlembicConfig(str(ROOT_DIR / "backend" / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(ROOT_DIR / "backend" / "migrations"))
        prev_db_url = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = mig_db
        try:
            alembic_command.upgrade(alembic_cfg, "head")
            alembic_command.downgrade(alembic_cfg, "0002_auth_tables")
            alembic_command.upgrade(alembic_cfg, "head")
        finally:
            if prev_db_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = prev_db_url

    def test_public_registration_defaults_to_least_privilege_viewer_and_blocks_self_role_change(self):
        tc = TestClient(app)
        reg = tc.post(
            "/api/auth/register",
            json={
                "full_name": "New Applicant",
                "email": "applicant@hospital.org",
                "password": "Pegasus!9941#Strong",
                "hospital_id": "fac-north",
            },
        )
        self.assertEqual(reg.status_code, 201, reg.text)
        body = reg.json()
        self.assertTrue(body["authenticated"])
        self.assertEqual(body["user"]["account_status"], "ACTIVE")
        self.assertEqual(body["user"]["role"], Role.VIEWER.value)
        self.assertEqual([f["id"] for f in body["user"]["facilities"]], ["fac-north"])
        self.assertNotIn("users:manage", body["user"]["permissions"])
        self.assertNotIn("roles:assign", body["user"]["permissions"])

        # Cannot self-assign roles via admin endpoint
        _, _, viewer_client = self._create_client_for_role(
            "VIEWER", email="self.role@hospital.org", full_name="Self Role Viewer", facility_ids=["fac-north"]
        )
        self_elevate = viewer_client.patch(
            "/api/admin/users/applicant/role",
            json={"role": "ADMINISTRATOR"},
        )
        self.assertEqual(self_elevate.status_code, 403)

    def test_role_matrix_allowed_and_denied_actions_across_all_five_roles(self):
        _, _, admin_c = self._create_client_for_role(
            "ADMINISTRATOR", email="sysadmin@hosp.org", full_name="Sys Admin", facility_ids=["fac-north", "fac-south"]
        )
        _, _, hosp_admin_c = self._create_client_for_role(
            "HOSPITAL_ADMINISTRATOR", email="hospadmin@hosp.org", full_name="Hosp Admin", facility_ids=["fac-north"]
        )
        _, _, nurse_c = self._create_client_for_role(
            "CHARGE_NURSE", email="nurse@hosp.org", full_name="Charge Nurse", facility_ids=["fac-north"]
        )
        _, _, analyst_c = self._create_client_for_role(
            "ANALYST", email="analyst@hosp.org", full_name="Data Analyst", facility_ids=["fac-north"]
        )
        _, _, viewer_c = self._create_client_for_role(
            "VIEWER", email="viewer@hosp.org", full_name="Read Viewer", facility_ids=["fac-north"]
        )

        # Unauthenticated baseline
        self.assertEqual(TestClient(app).get("/api/facilities").status_code, 401)
        self.assertEqual(TestClient(app).get("/api/admin/settings").status_code, 401)

        # 1. ADMINISTRATOR capabilities
        self.assertEqual(admin_c.get("/api/admin/users").status_code, 200)
        self.assertEqual(admin_c.get("/api/admin/monitoring").status_code, 200)
        self.assertEqual(admin_c.patch("/api/admin/settings", json={"settings": {"alert_banner": True}}).status_code, 200)

        # 2. HOSPITAL_ADMINISTRATOR: dashboards, recommendations, action view, authorized facility config & hospital-scoped users; NO global settings or monitoring
        self.assertEqual(hosp_admin_c.post("/api/dashboard/overview", json=self.state_payload).status_code, 200)
        self.assertEqual(hosp_admin_c.post("/api/orchestrator/analyze", json=self.state_payload).status_code, 200)
        self.assertEqual(hosp_admin_c.get("/api/orchestrator/action-queue", headers={"X-Facility-ID": "fac-north"}).status_code, 200)
        self.assertEqual(hosp_admin_c.patch("/api/facilities/fac-north/config", json={"total_beds": 45.0}).status_code, 200)
        self.assertEqual(hosp_admin_c.get("/api/admin/users").status_code, 200)
        self.assertEqual(hosp_admin_c.patch("/api/admin/settings", json={"settings": {"x": 1}}).status_code, 403)
        self.assertEqual(hosp_admin_c.get("/api/monitoring").status_code, 403)
        self.assertEqual(hosp_admin_c.post("/api/orchestrator/action-queue/items", json={"category": "BED", "title": "T", "recommendation": "R", "facility_id": "fac-north"}).status_code, 403)

        # 3. CHARGE_NURSE: surge view/ack, action queue create/ack/manage; NO facility config, NO admin, NO model monitoring
        self.assertEqual(nurse_c.post("/api/surge/detect", json=self.state_payload).status_code, 200)
        self.assertEqual(nurse_c.post("/api/surge/acknowledge", json={"facility_id": "fac-north", "notes": "Surge huddles triggered"}).status_code, 200)
        self.assertEqual(nurse_c.patch("/api/facilities/fac-north/config", json={"total_beds": 99.0}).status_code, 403)
        self.assertEqual(nurse_c.get("/api/monitoring").status_code, 403)
        self.assertEqual(nurse_c.get("/api/admin/monitoring").status_code, 403)

        # 4. ANALYST: analytical predictions, monitoring, action view; NO admin monitoring, NO facility config, NO action ack/mutate, NO surge ack
        self.assertEqual(analyst_c.get("/api/monitoring").status_code, 200)
        self.assertEqual(analyst_c.post("/api/predict/waiting-time", json=self.state_payload).status_code, 200)
        self.assertEqual(analyst_c.get("/api/orchestrator/action-queue", headers={"X-Facility-ID": "fac-north"}).status_code, 200)
        self.assertEqual(analyst_c.get("/api/admin/monitoring").status_code, 403)
        self.assertEqual(analyst_c.post("/api/surge/acknowledge", json={"facility_id": "fac-north"}).status_code, 403)
        self.assertEqual(analyst_c.patch("/api/facilities/fac-north/config", json={"total_beds": 99.0}).status_code, 403)
        self.assertEqual(analyst_c.post("/api/orchestrator/action-queue/items", json={"category": "BED", "title": "T", "recommendation": "R", "facility_id": "fac-north"}).status_code, 403)

        # 5. VIEWER: read-only authorized dashboard/predictions; DENIED monitoring, action queue, surge detect/ack, and admin
        self.assertEqual(viewer_c.post("/api/dashboard/overview", json=self.state_payload).status_code, 200)
        self.assertEqual(viewer_c.post("/api/predict/waiting-time", json=self.state_payload).status_code, 200)
        self.assertEqual(viewer_c.get("/api/facilities").status_code, 200)
        self.assertEqual(viewer_c.get("/api/orchestrator/action-queue", headers={"X-Facility-ID": "fac-north"}).status_code, 403)
        self.assertEqual(viewer_c.get("/api/monitoring").status_code, 403)
        self.assertEqual(viewer_c.post("/api/surge/detect", json=self.state_payload).status_code, 403)
        self.assertEqual(viewer_c.post("/api/ai-assistant/query", json={"question": "Wait time?", "hospital_state": self.state_payload}).status_code, 200)

    def test_facility_isolation_enforced_across_ml_config_and_action_queue(self):
        _, _, hosp_north = self._create_client_for_role(
            "HOSPITAL_ADMINISTRATOR", email="hnorth@hosp.org", full_name="North Hosp Admin", facility_ids=["fac-north"]
        )
        _, _, nurse_south = self._create_client_for_role(
            "CHARGE_NURSE", email="nsouth@hosp.org", full_name="South Nurse", facility_ids=["fac-south"]
        )

        # North hospital admin CANNOT read or configure South facility
        self.assertEqual(hosp_north.get("/api/facilities/fac-south").status_code, 403)
        self.assertEqual(hosp_north.patch("/api/facilities/fac-south/config", json={"total_beds": 12.0}).status_code, 403)

        # North admin CANNOT inspect South predictions via body or header
        south_state = dict(self.state_payload, facility_id="fac-south")
        self.assertEqual(hosp_north.post("/api/dashboard/overview", json=south_state).status_code, 403)
        self.assertEqual(hosp_north.post("/api/predict/waiting-time", json=self.state_payload, headers={"X-Facility-ID": "fac-south"}).status_code, 403)

        # South nurse creates action item in fac-south
        south_act = nurse_south.post(
            "/api/orchestrator/action-queue/items",
            json={
                "id": "act-south-001",
                "category": "SURGE",
                "title": "South Surge Activation",
                "recommendation": "Open bay 4",
                "facility_id": "fac-south",
            },
        )
        self.assertEqual(south_act.status_code, 201, south_act.text)

        # North admin listing action queue does NOT see South item and gets 403 if fetching by ID directly
        north_q = hosp_north.get("/api/orchestrator/action-queue").json()
        self.assertNotIn("act-south-001", [a["id"] for a in north_q["actions"]])
        self.assertEqual(hosp_north.get("/api/orchestrator/action-queue/act-south-001").status_code, 403)

    def test_cross_user_action_ownership_and_trusted_server_identity_derivation(self):
        nurse_a, _, nurse_a_c = self._create_client_for_role(
            "CHARGE_NURSE", email="nurse.a@hosp.org", full_name="Nurse Alice", facility_ids=["fac-north"]
        )
        nurse_b, _, nurse_b_c = self._create_client_for_role(
            "CHARGE_NURSE", email="nurse.b@hosp.org", full_name="Nurse Bob", facility_ids=["fac-north"]
        )

        # Alice creates an item assigned specifically to Nurse Alice and attempts to spoof actor fields
        created = nurse_a_c.post(
            "/api/orchestrator/action-queue/items",
            json={
                "id": "act-alice-owned",
                "category": "STAFFING",
                "title": "Rebalance Triage Nurses",
                "recommendation": "Assign float nurse",
                "facility_id": "fac-north",
                "assigned_to": nurse_a.full_name,
                "assigned_user_id": nurse_a.id,
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        c_body = created.json()
        self.assertEqual(c_body["created_by"], "Nurse Alice")
        self.assertEqual(c_body["created_by_user_id"], nurse_a.id)

        # Bob CANNOT acknowledge or modify Alice's explicitly assigned task -> 403 ACTION_ASSIGNMENT_FORBIDDEN
        bob_attempt = nurse_b_c.patch(
            "/api/orchestrator/action-queue/act-alice-owned/status",
            json={"status": "ACKNOWLEDGED", "notes": "Unauthorized hijack"},
        )
        self.assertEqual(bob_attempt.status_code, 403)
        self.assertEqual(bob_attempt.json()["error"]["code"], "ACTION_ASSIGNMENT_FORBIDDEN")

        # Alice acknowledges and completes while passing SPOOFED acknowledged_by / resolved_by -> server overrides!
        ack = nurse_a_c.patch(
            "/api/orchestrator/action-queue/act-alice-owned/status",
            json={
                "status": "ACKNOWLEDGED",
                "acknowledged_by": "Fake_Medical_Director",
                "notes": "Confirmed staffing shift",
            },
        )
        self.assertEqual(ack.status_code, 200, ack.text)
        self.assertEqual(ack.json()["acknowledged_by"], "Nurse Alice")
        self.assertEqual(ack.json()["updated_by"], "Nurse Alice")

        resolved = nurse_a_c.patch(
            "/api/orchestrator/action-queue/act-alice-owned/status",
            json={
                "status": "COMPLETED",
                "resolved_by": "Spoofed_CEO",
                "resolution_notes": "Completed coverage",
            },
        )
        self.assertEqual(resolved.status_code, 200, resolved.text)
        self.assertEqual(resolved.json()["resolved_by"], "Nurse Alice")
        self.assertEqual(resolved.json()["updated_by"], "Nurse Alice")

    def test_role_assignment_facility_grant_and_audit_trail(self):
        _, _, admin_c = self._create_client_for_role(
            "ADMINISTRATOR", email="adm2@hosp.org", full_name="Root Admin", facility_ids=["fac-north", "fac-south"]
        )
        viewer_u, _, viewer_c = self._create_client_for_role(
            "VIEWER", email="promo@hosp.org", full_name="Promo Candidate", facility_ids=[]
        )

        # Initially viewer has no fac-south access
        self.assertEqual(viewer_c.get("/api/facilities/fac-south").status_code, 403)

        # Admin assigns ANALYST (normalized DATA_ANALYST) role + fac-south facility grant
        self.assertEqual(
            admin_c.patch(f"/api/admin/users/{viewer_u.id}/role", json={"role": "ANALYST"}).status_code,
            200,
        )
        self.assertEqual(
            admin_c.put(
                f"/api/admin/users/{viewer_u.id}/facilities",
                json={"facility_ids": ["fac-south"], "primary_facility_id": "fac-south"},
            ).status_code,
            200,
        )

        # Existing token/introspection now sees ANALYST + fac-south immediately!
        self.assertEqual(viewer_c.get("/api/monitoring").status_code, 200)
        self.assertEqual(viewer_c.get("/api/facilities/fac-south").status_code, 200)

        # Audit log captures ROLE_ASSIGNED, FACILITY_ACCESS_UPDATED, and earlier ACCESS_DENIED
        audit_resp = admin_c.get("/api/admin/audit-events")
        self.assertEqual(audit_resp.status_code, 200)
        events = [e["event_type"] for e in audit_resp.json()]
        self.assertIn("ROLE_ASSIGNED", events)
        self.assertIn("FACILITY_ACCESS_UPDATED", events)
        self.assertIn("ACCESS_DENIED", events)

    def test_chatbot_rbac_facility_isolation_and_session_ownership(self):
        if str(CHATBOT_DIR) not in sys.path:
            sys.path.insert(0, str(CHATBOT_DIR))

        from app.ml_service.backend_client import backend_client
        from main import app as chatbot_app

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
            role_tokens = {}
            role_users = {}
            for role in Role:
                email = f"cb.{role.value.lower()}@hosp.org"
                role_user, token, _ = self._create_client_for_role(
                    role.value, email=email, full_name=f"CB {role.value}", facility_ids=["fac-north"]
                )
                role_tokens[role.value] = token
                role_users[role.value] = role_user
                self.assertIn("chatbot:access", role_user.permissions)

            import importlib
            chat_routes = importlib.import_module("app.api.chat_routes")
            from app.chatbot.conversation_manager import conversation_manager
            from app.schemas.chat_schema import ChatResponse
            original_process = chat_routes.chatbot_service.process_message
            original_rag = chat_routes.rag_service
            def fake_process_message(body):
                sid = conversation_manager.get_or_create_session(body.session_id)
                conversation_manager.add_message(sid, "user", body.message)
                conversation_manager.add_message(sid, "bot", "Test assistant response")
                return ChatResponse(response="Test assistant response", intent="test", session_id=sid)
            chat_routes.chatbot_service.process_message = fake_process_message
            chat_routes.rag_service = None

            _, nurse_a_tok, _ = self._create_client_for_role(
                "CHARGE_NURSE", email="cb.nursea@hosp.org", full_name="CB Nurse A", facility_ids=["fac-north"]
            )
            _, nurse_b_tok, _ = self._create_client_for_role(
                "CHARGE_NURSE", email="cb.nurseb@hosp.org", full_name="CB Nurse B", facility_ids=["fac-north"]
            )

            cb = TestClient(chatbot_app)
            self.assertEqual(cb.post("/api/chat", json={"message":"Hello"}).status_code, 401)

            # All seven roles can chat, retrieve general RAG material, and read their own history.
            for role_name, token in role_tokens.items():
                headers = {"Authorization": f"Bearer {token}"}
                chat = cb.post("/api/chat", json={"message":"Hello!", "context":{"facility_id":"fac-north"}}, headers=headers)
                self.assertEqual(chat.status_code, 200, f"{role_name}: {chat.text}")
                sid_for_role = chat.json()["session_id"]
                self.assertEqual(cb.get(f"/api/chat/history/{sid_for_role}", headers=headers).status_code, 200)
                self.assertEqual(cb.post("/api/rag/query", json={"query":"ERFlow operational documentation"}, headers=headers).status_code, 200)

            viewer_headers = {"Authorization": f"Bearer {role_tokens['VIEWER']}"}
            self.assertEqual(TestClient(app).get("/api/admin/settings", headers=viewer_headers).status_code, 403)
            expired = create_access_token(
                user_id=role_users["VIEWER"].id,
                email=role_users["VIEWER"].email,
                role=role_users["VIEWER"].role,
                full_name=role_users["VIEWER"].full_name,
                permissions=role_users["VIEWER"].permissions,
                facility_ids=["fac-north"], ttl_seconds=-10,
            )["token"]
            self.assertEqual(cb.post("/api/chat", json={"message":"Hello"}, headers={"Authorization":f"Bearer {expired}"}).status_code, 401)

            # 2. Nurse A cannot query chatbot with unauthorized fac-south context
            self.assertEqual(
                cb.post(
                    "/api/chat",
                    json={"message": "Wait time?", "context": {"facility_id": "fac-south"}},
                    headers={"Authorization": f"Bearer {nurse_a_tok}"},
                ).status_code,
                403,
            )

            # 3. Nurse A creates authorized session; Nurse B cannot read or delete Nurse A's session!
            chat_ok = cb.post(
                "/api/chat",
                json={"message": "Hello!", "context": {"facility_id": "fac-north"}},
                headers={"Authorization": f"Bearer {nurse_a_tok}"},
            )
            self.assertEqual(chat_ok.status_code, 200, chat_ok.text)
            sid = chat_ok.json()["session_id"]

            self.assertEqual(
                cb.get(f"/api/chat/history/{sid}", headers={"Authorization": f"Bearer {nurse_b_tok}"}).status_code,
                403,
            )
            self.assertEqual(
                cb.delete(f"/api/chat/session/{sid}", headers={"Authorization": f"Bearer {nurse_b_tok}"}).status_code,
                403,
            )
            # Nurse A owns session -> succeeds
            self.assertEqual(
                cb.get(f"/api/chat/history/{sid}", headers={"Authorization": f"Bearer {nurse_a_tok}"}).status_code,
                200,
            )
        finally:
            if "chat_routes" in locals():
                chat_routes.chatbot_service.process_message = original_process
                chat_routes.rag_service = original_rag
            backend_client.set_transport(orig_transport)
            backend_client._explicit_token = orig_tok


if __name__ == "__main__":
    unittest.main()
