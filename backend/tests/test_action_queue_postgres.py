"""Tests for PostgreSQL/SQLAlchemy action queue persistence, migrations, locking, idempotency, and error handling."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from backend.db.config import get_database_config, sanitize_database_url
from backend.db.models import ActionItemORM
from backend.db.session import (
    DatabaseUnavailableError,
    IdempotencyConflictError,
    OptimisticLockError,
    build_engine,
    create_session_factory,
    session_scope,
)
from backend.auth.service import auth_service
from backend.tests.conftest import attach_test_auth
from backend.main import app
from backend.schemas.action_queue import ActionStatus, CreateActionRequest
from backend.services.action_queue_service import EDActionQueueService
from backend.utils.migrate_action_queue import (
    DEFAULT_JSON_PATH,
    migrate_json_to_database,
    verify_json_migration,
)

orchestrator_router = importlib.import_module("backend.routers.orchestrator_router")


class ActionQueueDatabasePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="erflow_pg_aq_"))
        self.db_path = (self.temp_dir / "action_queue_test.db").resolve()
        self.db_url = f"sqlite:///{self.db_path.as_posix()}"
        self.prev_auth_db_url = auth_service._db_config.database_url
        auth_service.reconfigure_database(f"sqlite:///{(self.temp_dir / 'auth_aq.db').resolve().as_posix()}")
        self.service = EDActionQueueService(database_url=self.db_url)
        self.orig_router_service = orchestrator_router.action_queue_service
        orchestrator_router.action_queue_service = self.service
        self.client = attach_test_auth(TestClient(app))

    def tearDown(self):
        orchestrator_router.action_queue_service = self.orig_router_service
        try:
            self.service._engine.dispose()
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
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_alembic_upgrade_and_downgrade_lifecycle(self):
        alembic_db = (self.temp_dir / "alembic_cycle.db").resolve()
        alembic_url = f"sqlite:///{alembic_db.as_posix()}"
        repo_root = Path(__file__).resolve().parents[2]
        alembic_cfg = AlembicConfig(str(repo_root / "backend" / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(repo_root / "backend" / "migrations"))

        prev_url = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = alembic_url
        try:
            alembic_command.upgrade(alembic_cfg, "head")
            engine = build_engine(get_database_config(explicit_url=alembic_url))
            tables = set(inspect(engine).get_table_names())
            self.assertTrue(
                {
                    "users",
                    "action_items",
                    "action_status_history",
                    "action_audit_events",
                    "action_idempotency_records",
                }.issubset(tables)
            )
            engine.dispose()

            alembic_command.downgrade(alembic_cfg, "base")
            engine_after = build_engine(get_database_config(explicit_url=alembic_url))
            tables_after = set(inspect(engine_after).get_table_names())
            self.assertNotIn("action_items", tables_after)
            self.assertNotIn("action_status_history", tables_after)
            engine_after.dispose()
        finally:
            if prev_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = prev_url

    def test_api_crud_lifecycle_filtering_pagination_and_restart_durability(self):
        items_payload = [
            {
                "id": "act-p1",
                "category": "CAPACITY",
                "title": "Open Overflow Pod B",
                "recommendation": "Activate 6 overflow bay beds",
                "priority": "HIGH",
                "due_time": "IMMEDIATE",
                "assigned_to": "charge_nurse_a",
                "source_prediction": "Occupancy 94%",
            },
            {
                "id": "act-p2",
                "category": "STAFFING",
                "title": "Reassign Float RN",
                "recommendation": "Move 1 float nurse to triage",
                "priority": "MEDIUM",
                "due_time": "30 MIN",
                "assigned_to": "nurse_manager_b",
                "source_prediction": "Waiting time +12 min",
            },
            {
                "id": "act-p3",
                "category": "DIVERSION",
                "title": "Notify EMS Dispatch",
                "recommendation": "Prepare BLS diversion protocol",
                "priority": "HIGH",
                "due_time": "15 MIN",
                "assigned_to": "charge_nurse_a",
                "source_prediction": "Hybrid surge threshold exceeded",
            },
        ]
        for payload in items_payload:
            resp = self.client.post("/api/orchestrator/action-queue/items", json=payload)
            self.assertEqual(resp.status_code, 201, resp.text)
            self.assertEqual(resp.json()["version"], 1)

        # Filtering + Pagination checks
        page1 = self.client.get(
            "/api/orchestrator/action-queue",
            params={"priority": "HIGH", "assigned_to": "charge_nurse_a", "page": 1, "page_size": 1},
        )
        self.assertEqual(page1.status_code, 200)
        body1 = page1.json()
        self.assertEqual(body1["total_filtered"], 2)
        self.assertEqual(body1["total_pages"], 2)
        self.assertTrue(body1["has_next"])
        self.assertEqual(len(body1["actions"]), 1)

        page2 = self.client.get(
            "/api/orchestrator/action-queue",
            params={"priority": "HIGH", "assigned_to": "charge_nurse_a", "page": 2, "page_size": 1},
        )
        self.assertEqual(page2.status_code, 200)
        body2 = page2.json()
        self.assertFalse(body2["has_next"])
        self.assertNotEqual(body1["actions"][0]["id"], body2["actions"][0]["id"])

        # Lifecycle updates: ACK -> MONITORING -> COMPLETED
        ack = self.client.patch(
            "/api/orchestrator/action-queue/act-p1/status",
            json={
                "status": "ACKNOWLEDGED",
                "acknowledged_by": "dr_mehta",
                "response_option": "Activated Overflow Pod",
                "notes": "Beds prepped",
                "expected_version": 1,
            },
        )
        self.assertEqual(ack.status_code, 200, ack.text)
        self.assertEqual(ack.json()["version"], 2)
        self.assertEqual(ack.json()["status"], "ACKNOWLEDGED")

        mon = self.client.patch(
            "/api/orchestrator/action-queue/act-p1/status",
            json={"status": "MONITORING", "expected_version": 2},
        )
        self.assertEqual(mon.status_code, 200)
        self.assertEqual(mon.json()["version"], 3)

        done = self.client.patch(
            "/api/orchestrator/action-queue/act-p1/status",
            json={
                "status": "COMPLETED",
                "resolved_by": "dr_mehta",
                "resolution_notes": "Overflow stabilized occupancy below 80%",
                "expected_version": 3,
            },
        )
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()["version"], 4)
        self.assertEqual(done.json()["resolution_notes"], "Overflow stabilized occupancy below 80%")

        # Simulate backend restart with fresh service instance pointed at same DB
        restarted_service = EDActionQueueService(database_url=self.db_url, auto_create_tables=False)
        persisted = restarted_service.get_action_by_id("act-p1")
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.status, ActionStatus.COMPLETED)
        self.assertEqual(persisted.version, 4)
        self.assertEqual(len(persisted.status_history), 4)
        self.assertEqual([s["new_status"] for s in persisted.status_history], ["NEW", "ACKNOWLEDGED", "MONITORING", "COMPLETED"])
        restarted_service._engine.dispose()

    def test_optimistic_locking_rejects_stale_version_and_concurrent_race(self):
        self.service.create_action(
            CreateActionRequest(
                id="act-race",
                category="SURGE",
                title="Activate Surge Staffing",
                recommendation="Call back 2 physicians",
                priority="HIGH",
                due_time="IMMEDIATE",
                source_prediction="Surge alert",
            )
        )

        # Stale version via HTTP API -> 409 OPTIMISTIC_LOCK_CONFLICT
        self.client.patch(
            "/api/orchestrator/action-queue/act-race/status",
            json={"status": "ACKNOWLEDGED", "expected_version": 1},
        )
        stale_resp = self.client.patch(
            "/api/orchestrator/action-queue/act-race/status",
            json={"status": "COMPLETED", "expected_version": 1},
        )
        self.assertEqual(stale_resp.status_code, 409)
        self.assertEqual(stale_resp.json()["error"]["code"], "OPTIMISTIC_LOCK_CONFLICT")

        # Parallel race on expected_version=2: at most one succeeds, others raise OptimisticLockError
        def attempt_update(actor_idx: int):
            return self.service.update_action_status(
                "act-race",
                ActionStatus.MONITORING,
                acknowledged_by=f"actor_{actor_idx}",
                expected_version=2,
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(attempt_update, idx) for idx in range(4)]

        successes = 0
        conflicts = 0
        for fut in futures:
            try:
                fut.result()
                successes += 1
            except OptimisticLockError:
                conflicts += 1

        self.assertEqual(successes, 1)
        self.assertEqual(conflicts, 3)

    def test_idempotency_create_and_update(self):
        req_payload = {
            "id": "act-idem",
            "category": "TRIAGE",
            "title": "Fast-track Low Acuity",
            "recommendation": "Assign PA to fast-track bay",
            "priority": "MEDIUM",
            "due_time": "45 MIN",
            "source_prediction": "Queue length 18",
            "idempotency_key": "create-idem-001",
        }
        first = self.client.post("/api/orchestrator/action-queue/items", json=req_payload)
        self.assertEqual(first.status_code, 201)

        replay = self.client.post("/api/orchestrator/action-queue/items", json=req_payload)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["id"], "act-idem")

        conflicting_create = dict(req_payload)
        conflicting_create["title"] = "Completely Different Action"
        conflict_resp = self.client.post("/api/orchestrator/action-queue/items", json=conflicting_create)
        self.assertEqual(conflict_resp.status_code, 409)
        self.assertEqual(conflict_resp.json()["error"]["code"], "IDEMPOTENCY_CONFLICT")

        # Update idempotency
        patch_payload = {
            "status": "ACKNOWLEDGED",
            "acknowledged_by": "nurse_lead",
            "idempotency_key": "ack-idem-001",
        }
        u1 = self.client.patch("/api/orchestrator/action-queue/act-idem/status", json=patch_payload)
        self.assertEqual(u1.status_code, 200)
        u2 = self.client.patch("/api/orchestrator/action-queue/act-idem/status", json=patch_payload)
        self.assertEqual(u2.status_code, 200)
        self.assertEqual(u2.json()["version"], u1.json()["version"])

        conflict_patch = dict(patch_payload)
        conflict_patch["status"] = "COMPLETED"
        u_conflict = self.client.patch("/api/orchestrator/action-queue/act-idem/status", json=conflict_patch)
        self.assertEqual(u_conflict.status_code, 409)

    def test_database_unavailable_returns_sanitized_503(self):
        secret_url = "postgresql+psycopg2://erflow_admin:SuperSecretPass999@db.internal:5432/erflow"
        self.assertNotIn("SuperSecretPass999", sanitize_database_url(secret_url))

        def broken_queue(*args, **kwargs):
            raise DatabaseUnavailableError(
                "Connection failed to postgresql+psycopg2://erflow_admin:SuperSecretPass999@db.internal:5432/erflow"
            )

        orig_method = self.service.get_action_queue
        self.service.get_action_queue = broken_queue
        try:
            resp = self.client.get("/api/orchestrator/action-queue")
            self.assertEqual(resp.status_code, 503)
            body = resp.json()
            self.assertEqual(body["error"]["code"], "DATABASE_UNAVAILABLE")
            self.assertNotIn("SuperSecretPass999", json.dumps(body))
        finally:
            self.service.get_action_queue = orig_method

    def test_transaction_rollback_preserves_prior_state(self):
        self.service.create_action(
            CreateActionRequest(
                id="act-tx-safe",
                category="CAPACITY",
                title="Initial Safe Row",
                recommendation="Keep intact on rollback",
                priority="LOW",
                due_time="60 MIN",
                source_prediction="Baseline",
            )
        )
        session_factory = create_session_factory(self.service._engine)
        with self.assertRaises(RuntimeError):
            with session_scope(session_factory) as session:
                row = session.get(ActionItemORM, "act-tx-safe")
                row.title = "Corrupted Partial Update"
                raise RuntimeError("Simulated mid-transaction crash")

        verified = self.service.get_action_by_id("act-tx-safe")
        self.assertIsNotNone(verified)
        self.assertEqual(verified.title, "Initial Safe Row")

    def test_json_migration_preserves_source_handles_invalid_records_and_verifies(self):
        target_db = f"sqlite:///{(self.temp_dir / 'migrated.db').resolve().as_posix()}"

        # 1. Verify bundled action_queue_store.json remains untouched and migrates cleanly
        orig_bytes = DEFAULT_JSON_PATH.read_bytes()
        orig_hash = hashlib.sha256(orig_bytes).hexdigest()

        dry_report = migrate_json_to_database(json_path=DEFAULT_JSON_PATH, database_url=target_db, dry_run=True, verify=False)
        self.assertGreater(dry_report.migrated_count, 0)

        mig_report = migrate_json_to_database(json_path=DEFAULT_JSON_PATH, database_url=target_db, dry_run=False, verify=True)
        self.assertEqual(mig_report.invalid_count, 0)
        self.assertEqual(mig_report.migrated_count, mig_report.total_records)
        self.assertTrue(mig_report.verification["verified"])

        # Re-run is idempotent
        rerun_report = migrate_json_to_database(json_path=DEFAULT_JSON_PATH, database_url=target_db, dry_run=False, verify=True)
        self.assertEqual(rerun_report.migrated_count, 0)
        self.assertEqual(rerun_report.skipped_existing_count, mig_report.total_records)
        self.assertTrue(rerun_report.verification["verified"])

        # Source file must remain completely untouched
        self.assertEqual(hashlib.sha256(DEFAULT_JSON_PATH.read_bytes()).hexdigest(), orig_hash)

        # 2. Mixed valid + invalid JSON records skips & logs invalid rows without blocking valid ones
        mixed_json = self.temp_dir / "mixed_actions.json"
        mixed_payload = {
            "valid-1": {
                "id": "valid-1",
                "category": "SURGE",
                "title": "Valid Action",
                "recommendation": "Keep beds free",
                "priority": "HIGH",
                "created_at": "2026-10-09T14:00:00Z",
                "due_time": "IMMEDIATE",
                "status": "ACKNOWLEDGED",
                "acknowledged_at": "2026-10-09T14:05:00Z",
                "acknowledged_by": "nurse_one",
                "source_prediction": "High demand",
                "audit_history": [
                    {"timestamp": "2026-10-09T14:00:00Z", "event": "CREATED", "details": "Initial detection"},
                    {"timestamp": "2026-10-09T14:05:00Z", "event": "ACKNOWLEDGED", "actor": "nurse_one"},
                ],
            },
            "bad-record": {
                "id": "bad-record",
                "status": "NOT_A_VALID_STATUS",
            },
        }
        mixed_json.write_text(json.dumps(mixed_payload), encoding="utf-8")

        mixed_db = f"sqlite:///{(self.temp_dir / 'mixed.db').resolve().as_posix()}"
        mixed_report = migrate_json_to_database(json_path=mixed_json, database_url=mixed_db, verify=True)
        self.assertEqual(mixed_report.migrated_count, 1)
        self.assertEqual(mixed_report.invalid_count, 1)
        self.assertEqual(mixed_report.skipped_records[0]["id"], "bad-record")
        self.assertTrue(mixed_report.verification["verified"])

        ver_only = verify_json_migration(json_path=mixed_json, database_url=mixed_db)
        self.assertTrue(ver_only["verified"])
        self.assertEqual(ver_only["verified_records"], 1)
        self.assertEqual(len(ver_only["skipped_invalid_json_records"]), 1)


if __name__ == "__main__":
    unittest.main()
