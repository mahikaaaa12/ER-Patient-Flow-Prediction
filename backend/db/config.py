"""Environment-driven database configuration for ERFlow PostgreSQL persistence."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import quote_plus


@dataclass(frozen=True)
class DatabaseConfig:
    """Resolved SQLAlchemy connection and pool settings without hardcoded production credentials."""

    database_url: str
    pool_size: int = 10
    max_overflow: int = 20
    pool_timeout: int = 30
    pool_recycle: int = 1800
    pool_pre_ping: bool = True
    echo: bool = False
    is_postgres: bool = False


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return int(raw)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def sanitize_database_url(url: str) -> str:
    """Mask password inside database URL before logging or diagnostics."""
    if "://" not in url or "@" not in url:
        return url
    scheme, rest = url.split("://", 1)
    creds, host_part = rest.rsplit("@", 1)
    if ":" in creds:
        user, _ = creds.split(":", 1)
        return f"{scheme}://{user}:***@{host_part}"
    return f"{scheme}://***@{host_part}"


def get_database_config(
    *,
    explicit_url: Optional[str] = None,
    data_dir: Optional[Path] = None,
) -> DatabaseConfig:
    """
    Resolve database connection URL from explicit override or environment variables.

    Supports:
    - `DATABASE_URL` (standard SQLAlchemy URL, e.g. postgresql+psycopg2://...)
    - `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
    - `data_dir` or local SQLite file fallback when developing/testing without PostgreSQL,
      unless `ERFLOW_REQUIRE_POSTGRES=true` is set.
    """
    url = (explicit_url or os.getenv("DATABASE_URL") or "").strip()

    if not url and os.getenv("POSTGRES_HOST"):
        pg_user = os.getenv("POSTGRES_USER", "").strip()
        pg_pass = os.getenv("POSTGRES_PASSWORD", "").strip()
        pg_host = os.getenv("POSTGRES_HOST", "localhost").strip()
        pg_port = os.getenv("POSTGRES_PORT", "5432").strip()
        pg_db = os.getenv("POSTGRES_DB", "erflow").strip()
        if not pg_user or not pg_pass:
            raise ValueError(
                "POSTGRES_USER and POSTGRES_PASSWORD must be configured via environment when using POSTGRES_HOST."
            )
        url = f"postgresql+psycopg2://{quote_plus(pg_user)}:{quote_plus(pg_pass)}@{pg_host}:{pg_port}/{pg_db}"

    if not url:
        if _env_bool("ERFLOW_REQUIRE_POSTGRES", False):
            raise ValueError(
                "DATABASE_URL (or POSTGRES_HOST/USER/PASSWORD/DB) is required when ERFLOW_REQUIRE_POSTGRES=true."
            )
        base_dir = data_dir or (Path(__file__).resolve().parent.parent / "data")
        base_dir.mkdir(parents=True, exist_ok=True)
        sqlite_path = (base_dir / "erflow_action_queue.db").resolve().as_posix()
        url = f"sqlite:///{sqlite_path}"

    # Normalize heroku/render postgres:// prefix to SQLAlchemy psycopg2 dialect
    if url.startswith("postgres://"):
        url = "postgresql+psycopg2://" + url[len("postgres://"):]

    is_pg = url.startswith("postgresql")
    return DatabaseConfig(
        database_url=url,
        pool_size=_env_int("DB_POOL_SIZE", 10),
        max_overflow=_env_int("DB_MAX_OVERFLOW", 20),
        pool_timeout=_env_int("DB_POOL_TIMEOUT", 30),
        pool_recycle=_env_int("DB_POOL_RECYCLE", 1800),
        pool_pre_ping=_env_bool("DB_POOL_PRE_PING", True),
        echo=_env_bool("DB_ECHO", False),
        is_postgres=is_pg,
    )
