# ERFlow Authentication & Security Architecture

ERFlow enforces backend-verified authentication across both the Main ML Backend (`backend/`) and the Chatbot & RAG Microservice (`chatbot/`), paired with HttpOnly cookie + CSRF session handling in the React UI (`src/`).

## 1. User Account Model & Password Security

- **ORM Model (`backend/db/models.py` -> `users`, `refresh_tokens`, `revoked_access_tokens`)** (migration `0002_auth_tables`):
  - Unique `id`, `email` (lowercased, unique), `full_name`, `role` (`USER`, `CLINICIAN`, `ADMIN`), `account_status` (`ACTIVE` | `DISABLED`), `hashed_password`, `created_at`, `updated_at`, `last_login_at`.
  - **Argon2id Hashing (`backend/auth/security.py`)**: All passwords are hashed with `argon2-cffi` (`Type.ID`, `memory_cost=65536`, `time_cost=2`, `parallelism=2`). Unknown-email logins still execute a constant-work Argon2id verification against a runtime dummy hash to reduce timing differences.
  - **Password Complexity Policy**: Minimum 12 characters, upper/lowercase letters, digit, special character, no leading/trailing whitespace, and rejection of password substrings matching email/name identifiers.
- **No Default Admin Credentials or Hardcoded Secrets**:
  - No default administrator accounts or default passwords are seeded.
  - Use the CLI to provision privileged accounts safely from environment variables or interactive prompts:

```bash
python -m backend.auth.cli create-user \
  --email lead.admin@hospital.org \
  --full-name "ED Operations Lead" \
  --role ADMIN
```

---

## 2. Browser Session Model (HttpOnly Cookies + Double-Submit CSRF)

- `POST /api/auth/login` (and `POST /api/auth/register` when enabled) issues:
  - `erflow_access_token` (`HttpOnly=True`, `SameSite=Lax|None`, `Secure` in production, `Path=/`, short TTL default 900s).
  - `erflow_refresh_token` (`HttpOnly=True`, `Path=/api/auth`, hashed SHA-256 digest stored in `refresh_tokens` with rotation family tracking & replay detection).
  - `erflow_csrf_token` (`HttpOnly=False`, paired with `X-CSRF-Token` request header verified via `hmac.compare_digest` on `POST`, `PUT`, `PATCH`, and `DELETE`).
- Tokens are never stored in `localStorage` or `sessionStorage`.
- `POST /api/auth/logout` revokes the refresh token family, records the access token `jti` in `revoked_access_tokens`, and clears all session cookies.

---

## 3. Protected Endpoints & Service-to-Service Authentication

- **Public Endpoints**: `GET /api/health`, `GET /api/ready`, `GET /api/auth/config`, `POST /api/auth/login`, `POST /api/auth/register` (when enabled), `POST /api/auth/refresh`, `POST /api/auth/logout`.
- **Main ML Backend Protected Endpoints**:
  - `GET /api/auth/me`, `POST /api/auth/deactivate`, `GET /api/monitoring` require a valid user session (`require_authenticated_user`).
  - `GET/POST/PATCH /api/admin/users/*` strictly require `role == "ADMIN"` (`require_admin_user`).
  - All ML inference, overview, and ED Command Action Queue routes (`backend/routers/*`) require either an authenticated user or a trusted Chatbot service request (`require_user_or_internal_service`).
- **Chatbot Microservice & Cross-Service Trust**:
  - `/api/chat`, `/api/chat/message`, `/api/rag/query`, `/api/chat/history/{session_id}`, and `/api/chat/session/{session_id}` enforce `require_chatbot_user` (JWT signature/expiry verification + `/api/internal/auth/introspect` active-status check when `BACKEND_INTERNAL_AUTH_TOKEN` is configured).
  - When `chatbot` calls `ml-backend`, `BackendAPIClient` sends server-side `X-Internal-Service-Token` alongside the verified user context (`Authorization: Bearer ...` and `X-Forwarded-User-Id`). Neither `BACKEND_INTERNAL_AUTH_TOKEN` nor `AUTH_JWT_SECRET` is ever sent to the React frontend.

---

## 4. Required Environment Variables

| Variable | Service(s) | Purpose |
|---|---|---|
| `AUTH_JWT_SECRET` | `ml-backend`, `chatbot` | Cryptographic signing secret (>= 32 chars in staging/production; required via env) |
| `BACKEND_INTERNAL_AUTH_TOKEN` | `ml-backend`, `chatbot` | Shared server-to-server token authenticating chatbot -> backend requests |
| `AUTH_REGISTRATION_ENABLED` | `ml-backend` | Enable (`true`) or disable (`false`) public `/api/auth/register` |
| `AUTH_COOKIE_SECURE` | `ml-backend` | Set `Secure` flag on auth cookies (`true` in HTTPS/production) |
| `AUTH_COOKIE_SAMESITE` | `ml-backend` | Cookie `SameSite` policy (`lax`, `strict`, or `none`) |
| `AUTH_ACCESS_TOKEN_TTL_SECONDS` | `ml-backend` | Access token lifetime (default `900` seconds) |
| `AUTH_REFRESH_TOKEN_TTL_SECONDS` | `ml-backend` | Refresh token lifetime (default `604800` seconds) |
| `AUTH_LOGIN_RATE_LIMIT_MAX_ATTEMPTS` | `ml-backend` | Max failed login attempts per sliding window before HTTP `429` |
| `AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS` | `ml-backend` | Sliding window duration in seconds (default `60`) |
| `AUTH_STRICT_INTROSPECTION` | `chatbot` | Fail closed with HTTP `503` if backend `/api/internal/auth/introspect` is unreachable |
