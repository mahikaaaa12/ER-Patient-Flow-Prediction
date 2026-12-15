import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Dict

import httpx
import pytest
from fastapi.testclient import TestClient

_CHATBOT_DIR = Path(__file__).resolve().parent.parent
_ROOT_DIR = _CHATBOT_DIR.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

# Per-process CSPRNG secrets for isolated chatbot pytest session only (never static production secrets).
os.environ.setdefault("AUTH_JWT_SECRET", secrets.token_urlsafe(48))
os.environ.setdefault("BACKEND_INTERNAL_AUTH_TOKEN", secrets.token_urlsafe(32))

from backend.auth.security import create_access_token
from backend.auth.service import auth_service
from backend.main import app as backend_app
from backend.services.artifact_loader import artifact_loader
from backend.services.history_provider import history_provider
from app.ml_service.backend_client import backend_client
from app.ml_service.model_adapters import load_real_models


def make_asgi_sync_transport(asgi_app) -> httpx.MockTransport:
    """Wrap FastAPI/Starlette app in a synchronous httpx.MockTransport backed by TestClient."""
    tc = TestClient(asgi_app)

    def _handler(request: httpx.Request) -> httpx.Response:
        return tc.request(
            method=request.method,
            url=str(request.url),
            headers=dict(request.headers),
            content=request.content,
        )

    return httpx.MockTransport(_handler)


def make_chatbot_auth_headers(role: str = "ADMINISTRATOR") -> Dict[str, str]:
    """Create an active user in the isolated test DB and return valid Bearer auth headers."""
    email = f"chatbot.test.{secrets.token_hex(4)}@erflow.test"
    pw = f"Kx!{secrets.token_urlsafe(10)}#9"
    user = auth_service.create_user(
        full_name="Chatbot Test Operator",
        email=email,
        password=pw,
        role=role,
        facility_ids=["default-ed"],
        allow_disabled_registration_override=True,
    )
    tok = create_access_token(
        user_id=user.id,
        email=user.email,
        role=user.role,
        full_name=user.full_name,
        permissions=user.permissions,
        facility_ids=[f.id for f in user.facilities],
    )
    return {"Authorization": f"Bearer {tok['token']}"}


def attach_chatbot_auth(client: TestClient, role: str = "ADMINISTRATOR") -> TestClient:
    client.headers.update(make_chatbot_auth_headers(role=role))
    return client


@pytest.fixture(autouse=True)
def _ensure_backend_executor_ready():
    """
    Ensure backend inference_executor is active before each test if an earlier test
    exited a FastAPI `with TestClient(backend_app):` lifespan block.
    """
    from backend.services.inference_executor import inference_executor

    if inference_executor.is_shutting_down:
        inference_executor.startup(reload_config=False)
    yield


@pytest.fixture(scope="session", autouse=True)
def initialize_real_ml_models():
    """
    Boot authoritative backend ML artifacts + isolated auth DB once per test session
    and wire the Chatbot BackendAPIClient to backend_app via synchronous ASGI test transport.
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="erflow_cb_auth_db_"))
    db_url = f"sqlite:///{(tmp_dir / 'cb_auth_test.db').resolve().as_posix()}"
    auth_service.reconfigure_database(db_url)
    history_provider.reconfigure_database(db_url)

    if not artifact_loader.is_loaded:
        artifact_loader.load_all()
    backend_client.set_transport(make_asgi_sync_transport(backend_app))
    backend_client._explicit_token = os.environ["BACKEND_INTERNAL_AUTH_TOKEN"]
    load_real_models(backend_client)
    yield
    backend_client.set_transport(None)
    backend_client._explicit_token = None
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
