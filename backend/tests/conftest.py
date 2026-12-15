"""Shared test helpers and isolated authentication fixtures for backend tests."""

from __future__ import annotations

import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Dict

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Provide per-process CSPRNG secrets for isolated pytest execution only (never static production secrets).
os.environ.setdefault("AUTH_JWT_SECRET", secrets.token_urlsafe(48))
os.environ.setdefault("BACKEND_INTERNAL_AUTH_TOKEN", secrets.token_urlsafe(32))

from backend.auth.rbac import DEFAULT_FACILITY_ID
from backend.auth.security import create_access_token
from backend.auth.service import auth_service
from backend.services.history_provider import history_provider


def make_authenticated_headers(
    *,
    role: str = "ADMINISTRATOR",
    email: str | None = None,
    full_name: str = "Authorized Operator",
    facility_ids: list[str] | None = None,
) -> Dict[str, str]:
    """Ensure a real ACTIVE test user exists in the active test DB and return signed Bearer auth headers."""
    clean_email = email or f"pytest.{role.lower()}.{secrets.token_hex(4)}@erflow.test"
    password = f"Kx9!{secrets.token_hex(8)}#Qp"
    facs = [DEFAULT_FACILITY_ID] if facility_ids is None else facility_ids
    try:
        user = auth_service.create_user(
            full_name=full_name,
            email=clean_email,
            password=password,
            role=role,
            facility_ids=facs,
            allow_disabled_registration_override=True,
        )
    except Exception:
        users = [u for u in auth_service.list_users() if u.email == clean_email.lower()]
        if not users:
            raise
        user = users[0]

    tok = create_access_token(
        user_id=user.id,
        email=user.email,
        role=user.role,
        full_name=user.full_name,
        permissions=user.permissions,
        facility_ids=[f.id for f in user.facilities],
    )
    return {"Authorization": f"Bearer {tok['token']}"}


def attach_test_auth(client: TestClient, *, role: str = "ADMINISTRATOR", email: str | None = None) -> TestClient:
    """Attach valid Bearer auth headers for an existing persistent test user to a TestClient."""
    client.headers.update(make_authenticated_headers(role=role, email=email))
    return client


@pytest.fixture(autouse=True)
def _ensure_inference_executor_ready():
    """
    Re-initialize inference executor if a prior test ran an explicit TestClient lifespan
    context (startup -> shutdown) before non-lifespan TestClient/ASGI calls.
    """
    from backend.services.inference_executor import inference_executor

    if inference_executor.is_shutting_down:
        inference_executor.startup(reload_config=False)
    yield


@pytest.fixture(scope="session", autouse=True)
def isolated_auth_database():
    """Bind auth_service to an isolated temporary SQLite database for backend test runs."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="erflow_test_auth_db_"))
    db_url = f"sqlite:///{(tmp_dir / 'auth_test.db').resolve().as_posix()}"
    auth_service.reconfigure_database(db_url)
    history_provider.reconfigure_database(db_url)
    yield db_url
    try:
        auth_service._engine.dispose()
    except Exception:
        pass
    try:
        if history_provider._engine is not None:
            history_provider._engine.dispose()
    except Exception:
        pass
    shutil.rmtree(tmp_dir, ignore_errors=True)
