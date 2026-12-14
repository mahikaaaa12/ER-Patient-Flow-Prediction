# ERFlow Database Setup & Migration Guide

ERFlow persists operational ED Command Action Queue records, status transitions, immutable audit events, and request idempotency keys in **PostgreSQL** via **SQLAlchemy 2.x** and **Alembic** migrations.

## 1. Normalized Database Schema

| Table | Purpose | Key Columns & Constraints |
|---|---|---|
| `users` | Command staff reference records (ready for authentication integration) | `id` (PK), `username` (UNIQUE), `display_name`, `role`, `is_active`, `created_at` |
| `action_items` | Operational recommendations & lifecycle state | `id` (PK), `category`, `title`, `recommendation`, `priority`, `status`, `due_time`, `assigned_to`, `assigned_user_id` (FK `users.id`), `acknowledged_*`, `resolved_*`, `resolution_notes`, `explanation_detail` (`JSONB`), `version` (optimistic lock), `idempotency_key` (UNIQUE), composite index `(status, priority, created_at)` |
| `action_status_history` | Normalized status transition history (`NEW -> ACKNOWLEDGED -> MONITORING -> COMPLETED`) | `id` (PK), `action_id` (FK `action_items.id ON DELETE CASCADE`), `previous_status`, `new_status`, `changed_by`, `assigned_to`, `response_option`, `notes`, `changed_at` |
| `action_audit_events` | Immutable audit log of creation, escalation, status updates, and resolutions | `id` (PK), `action_id` (FK `action_items.id ON DELETE CASCADE`), `event_type`, `event_timestamp`, `actor`, `previous_priority`, `new_priority`, `previous_status`, `new_status`, `details`, `metadata_json` (`JSONB`) |
| `action_idempotency_records` | Deduplication records preventing duplicate writes on retried `POST`/`PATCH` calls | `id` (PK), `idempotency_key`, `operation`, `action_id` (FK `action_items.id ON DELETE CASCADE`), `request_hash`, unique `(idempotency_key, operation)` |

---

## 2. Environment Configuration

Copy the template environment files and supply your own local or production database credentials (never commit secrets):

- Root / Docker Compose: `.env.example`
- Backend standalone: `backend/.env.example`

Key environment variables (`backend/db/config.py`):

- `DATABASE_URL` — Full SQLAlchemy URL (e.g. `postgresql+psycopg2://<user>:<password>@localhost:5432/erflow`).
- `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` — Discrete PostgreSQL parameters used when `DATABASE_URL` is not explicitly set.
- `ERFLOW_REQUIRE_POSTGRES` — Set `true` in staging/production to fail loudly instead of falling back to local SQLite.
- `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE` — Connection pool tuning parameters (`QueuePool` for PostgreSQL).

---

## 3. Running Schema Migrations (Alembic)

From the project root (`d:\Downloads\erflow_project` or `/app` inside Docker):

```bash
# Apply all pending migrations to the configured database
alembic -c backend/alembic.ini upgrade head

# Check current migration revision
alembic -c backend/alembic.ini current

# Roll back the initial migration if needed
alembic -c backend/alembic.ini downgrade base
```

In Docker (`docker-compose.yml`), the `ml-backend` container waits for `postgres` healthcheck readiness and runs `alembic -c /app/backend/alembic.ini upgrade head` automatically before starting `uvicorn`.

---

## 4. Migrating Legacy JSON Records (`action_queue_store.json`)

The legacy file `backend/data/action_queue_store.json` is **never deleted automatically**. Use the non-destructive migration utility `backend/utils/migrate_action_queue.py`:

```bash
# 1. Dry-run preview (reads JSON and checks DB without writing)
python -m backend.utils.migrate_action_queue --json backend/data/action_queue_store.json --dry-run

# 2. Execute migration and run built-in post-migration verification
python -m backend.utils.migrate_action_queue --json backend/data/action_queue_store.json --verify

# 3. Standalone verification pass against target DATABASE_URL
python -m backend.utils.migrate_action_queue --json backend/data/action_queue_store.json --verify-only
```

- Valid records preserve `id`, UTC timestamps (`created_at`, `acknowledged_at`, `resolved_at`), `status`, `priority`, `notes`, `resolution_notes`, actors, and full `audit_history` + `status_history`.
- Invalid or corrupt JSON entries are skipped individually and listed in `skipped_records` without blocking valid records.
- Re-running the migration is idempotent (`skipped_existing_count` increments without duplicating rows or deleting the source JSON file). Only archive or remove `backend/data/action_queue_store.json` manually after `--verify-only` reports `"verified": true` in your target PostgreSQL environment.

---

## 5. Concurrency, Idempotency & Health Checks

- **Optimistic Locking**: `ActionItem.version` increments on every state change. Callers passing `expected_version` receive HTTP `409 OPTIMISTIC_LOCK_CONFLICT` on stale updates, enforced via atomic conditional SQL updates and row locks (`FOR UPDATE` on PostgreSQL).
- **Idempotency Keys**: Passing `idempotency_key` on `POST /api/orchestrator/action-queue/items` or `PATCH /api/orchestrator/action-queue/{action_id}/status` safely replays identical retries and rejects conflicting payloads with HTTP `409 IDEMPOTENCY_CONFLICT`.
- **Health & Readiness**: `GET /api/health` and `GET /api/ready` verify database connectivity (`database.connected`, `database.dialect`) alongside ML artifact availability, returning sanitized HTTP `503 DATABASE_UNAVAILABLE` if the database is unreachable (credentials are never exposed in responses or logs).
