# ERFlow Enterprise RBAC & User Management Implementation

## 1. Overview

ERFlow implements an enterprise, server-enforced Role-Based Access Control (RBAC), hospital-scoped onboarding, and administrative user-governance system across the FastAPI ML backend, Chatbot service, PostgreSQL/SQLite persistence layer, and React dashboard.

Core security guarantees:
- **Immediate operational signup**: Public registration creates an `ACTIVE` account with a selected operational role and a grant to one active facility resolved from the public directory.
- **Restricted admin provisioning**: Public signup rejects `SUPER_ADMIN` and `HOSPITAL_ADMIN`; initial Super Admin provisioning remains a secure bootstrap operation.
- **Environment-only Super Admin bootstrap**: No hardcoded administrator passwords or default credentials exist in source code or migrations. Initial `SUPER_ADMIN` accounts are provisioned via environment variables (`ERFLOW_BOOTSTRAP_SUPER_ADMIN_EMAIL`, `ERFLOW_BOOTSTRAP_SUPER_ADMIN_PASSWORD`, `ERFLOW_BOOTSTRAP_SUPER_ADMIN_NAME`) or the provisioning CLI (`python -m backend.auth.cli bootstrap-super-admin`).
- **Live authoritative verification**: Token verification reads live user role, `account_status`, and authorized facilities from the database (`backend/auth/service.py`), increments `token_version` on revocation/suspension/role demotions, and revokes refresh tokens on disablement or rejection.

---

## 2. Canonical Role Hierarchy & Permissions

Defined authoritatively in [backend/auth/rbac.py](file:///d:/Downloads/erflow_project/backend/auth/rbac.py) and synchronized with [chatbot/app/core/auth.py](file:///d:/Downloads/erflow_project/chatbot/app/core/auth.py) and [src/dashboard/utils/rbac.js](file:///d:/Downloads/erflow_project/src/dashboard/utils/rbac.js):

| Canonical Role | Rank | Legacy Aliases Normalized | Scope & Intended Responsibilities |
| :--- | :--- | :--- | :--- |
| `SUPER_ADMIN` | 70 | `ADMINISTRATOR`, `ADMIN` | Global platform owner; manages all hospitals, `HOSPITAL_ADMIN` accounts, system settings, monitoring, and all lower roles. |
| `HOSPITAL_ADMIN` | 60 | `HOSPITAL_ADMINISTRATOR` | Facility-scoped administrator; manages hospital configuration and hospital-level staff (`ER_MANAGER`, `DOCTOR`, `NURSE`, `DATA_ANALYST`, `VIEWER`) strictly within authorized hospitals. |
| `ER_MANAGER` | 50 | `MANAGER` | Emergency department operations lead; reviews predictions, surges, recommendations, monitoring, and full action-queue workflow + chatbot within assigned hospitals. |
| `DOCTOR` | 40 | `PHYSICIAN` | Attending physician; views predictions, surges, recommendations, action queue (acknowledgement), reports, and chatbot within assigned hospitals. |
| `NURSE` | 40 | `CHARGE_NURSE`, `CLINICIAN` | Charge nurse / clinical staff; views predictions and surges, acknowledges alerts, creates/manages permitted action queue items, and uses chatbot within assigned hospitals. |
| `DATA_ANALYST` | 30 | `ANALYST` | Operational analytics user; views dashboards, predictions, model monitoring (`monitoring:view`), historical reports, read-only action queue, and chatbot within assigned hospitals. |
| `VIEWER` | 10 | `USER` | Read-only consumer; accesses authorized dashboards, predictions, and reports. |

### Role-to-Permission Mapping (`ROLE_PERMISSIONS`)

- **`SUPER_ADMIN`**: All `Permission` enum members (`users:manage`, `roles:assign`, `hospital_admins:assign`, `facilities:read`, `facilities:configure`, `system_settings:manage`, `monitoring:admin_view`, `monitoring:view`, `dashboard:view`, `predictions:read`, `surge:view`, `surge:acknowledge`, `recommendations:review`, `reports:view`, `action_queue:view`, `action_queue:create`, `action_queue:acknowledge`, `action_queue:manage`, `chatbot:access`, `chatbot:use`, `chatbot_session:manage`).
- **`HOSPITAL_ADMIN`**: `users:manage`, `roles:assign`, `dashboard:view`, `facilities:read`, `facilities:configure`, `predictions:read`, `surge:view`, `surge:acknowledge`, `recommendations:review`, `action_queue:view`, `reports:view`, `chatbot:access`, `chatbot:use`, `chatbot_session:manage`.
- **`ER_MANAGER`**: `dashboard:view`, `facilities:read`, `predictions:read`, `surge:view`, `surge:acknowledge`, `recommendations:review`, `monitoring:view`, `action_queue:view`, `action_queue:create`, `action_queue:acknowledge`, `action_queue:manage`, `reports:view`, `chatbot:access`, `chatbot:use`, `chatbot_session:manage`.
- **`DOCTOR`**: `dashboard:view`, `facilities:read`, `predictions:read`, `surge:view`, `surge:acknowledge`, `recommendations:review`, `action_queue:view`, `action_queue:acknowledge`, `reports:view`, `chatbot:access`, `chatbot:use`, `chatbot_session:manage`.
- **`NURSE`**: `dashboard:view`, `facilities:read`, `predictions:read`, `surge:view`, `surge:acknowledge`, `recommendations:review`, `action_queue:view`, `action_queue:create`, `action_queue:acknowledge`, `action_queue:manage`, `reports:view`, `chatbot:access`, `chatbot:use`, `chatbot_session:manage`.
- **`DATA_ANALYST`**: `dashboard:view`, `facilities:read`, `predictions:read`, `surge:view`, `recommendations:review`, `monitoring:view`, `action_queue:view`, `reports:view`, `chatbot:access`, `chatbot:use`, `chatbot_session:manage`.
- **`VIEWER`**: `dashboard:view`, `facilities:read`, `predictions:read`, `reports:view`, `chatbot:access`, and owner-scoped `chatbot_session:manage`.

Accounts whose `account_status != "ACTIVE"` (`SUSPENDED`, `DISABLED`) receive `[]` permissions from `get_permissions_for_role`.

---

## 3. Shared Operations Assistant Access

All seven canonical roles receive `chatbot:access` for the Operations Assistant and `chatbot_session:manage` for owner-scoped conversation history. Chat and RAG routes remain authenticated, requests stay facility-scoped, and administrative actions continue to require their existing permissions.

## 3. Account Lifecycle & Signup

`ACTIVE` users authenticate with valid credentials and receive their role permissions and facility grants. `SUSPENDED` and `DISABLED` users receive no permissions and cannot log in. Public registration accepts `full_name`, `email`, `password`, hospital name or ID, optional `designation`, and `requested_role`; role selection is limited to `ER_MANAGER`, `DOCTOR`, `NURSE`, `DATA_ANALYST`, and `VIEWER`. Registration validates the facility against the active directory, hashes the password, creates the active account, and returns an authenticated session. Admin role and account status fields are not accepted as signup overrides.

A forward migration activates legacy pending operational registrations with their selected operational role and matching facility grant. Invalid or administrative legacy role requests are safely mapped to `VIEWER`. Legacy rejected registrations become `DISABLED`.

## 4. Hierarchical Authority & Hospital Isolation

Enforced server-side in `validate_role_management_authority` ([backend/auth/rbac.py](file:///d:/Downloads/erflow_project/backend/auth/rbac.py)) and [backend/auth/service.py](file:///d:/Downloads/erflow_project/backend/auth/service.py):

- **Self-modification prevention**: Administrators cannot promote, demote, suspend, or alter their own role/status via `/api/admin/users/*` (`SELF_MODIFICATION_FORBIDDEN` -> HTTP 403).
- **`SUPER_ADMIN` authority**: Can assign any role (`Role`), manage all facilities globally, list all users, and create/modify/suspend `HOSPITAL_ADMIN` and `SUPER_ADMIN` accounts.
- **`HOSPITAL_ADMIN` authority**:
  - Assignable roles restricted strictly to `HOSPITAL_ASSIGNABLE_ROLES`: `ER_MANAGER`, `DOCTOR`, `NURSE`, `DATA_ANALYST`, `VIEWER`.
  - Cannot assign `SUPER_ADMIN` or `HOSPITAL_ADMIN`, and cannot suspend or modify users holding `SUPER_ADMIN` or `HOSPITAL_ADMIN` roles (`PRIVILEGE_ESCALATION_DENIED` -> HTTP 403).
  - `/api/admin/users` listings, facility grants, and status mutations are strictly scoped to hospitals assigned to the acting `HOSPITAL_ADMIN` (cross-hospital actions return HTTP 403 `FACILITY_ACCESS_FORBIDDEN`).

---

## 5. Database Schema & Migrations

Alembic migration [0004_enterprise_rbac_users.py](file:///d:/Downloads/erflow_project/backend/migrations/versions/0004_enterprise_rbac_users.py) (`down_revision = "0003_rbac_facilities"`) adds columns on `users`:
- `requested_hospital_name` (`VARCHAR(160)`, nullable)
- `requested_hospital_id` (`VARCHAR(64)`, nullable, indexed via `ix_users_requested_hospital_id`)
- `designation` (`VARCHAR(120)`, nullable)
- Legacy approval provenance columns may remain in existing databases for compatibility; they are not read or written by the current authentication workflow.
- `status_reason` (`VARCHAR(300)`, nullable)
- `token_version` (`INTEGER`, `NOT NULL`, default `1`)

[backend/db/session.py](file:///d:/Downloads/erflow_project/backend/db/session.py) also includes additive startup column inspection (`init_database_schema`) for existing local dev SQLite/Postgres databases.

---

## 6. API Endpoints ([backend/routers/auth_router.py](file:///d:/Downloads/erflow_project/backend/routers/auth_router.py))

| Endpoint | Permission / Access | Purpose |
| :--- | :--- | :--- |
| `GET /api/auth/config` | Public | Exposes `registration_enabled`, public `available_roles`, `password_min_length`, and the active `hospitals` directory. |
| `POST /api/auth/register` | Public (if `AUTH_REGISTRATION_ENABLED=true`) | Creates an active operational-role user, validates one active hospital grant, and issues the authenticated session. |
| `POST /api/auth/login` | Public | Verifies Argon2id password + `ACTIVE` status; issues HttpOnly session cookies + CSRF token. |
| `GET /api/auth/me` | Authenticated | Returns current user profile, canonical role, permissions, and facilities. |
| `GET /api/admin/users` | `users:manage` | Lists and filters users (`search`, `role`, `account_status`, `facility_id`), scoped by hospital for `HOSPITAL_ADMIN`. |
| `POST /api/admin/users/{user_id}/suspend` | `users:manage` | Suspends user account and revokes active tokens. |
| `POST /api/admin/users/{user_id}/reactivate` | `users:manage` | Reactivates `SUSPENDED` / `DISABLED` user account. |
| `PATCH /api/admin/users/{user_id}/role` | `roles:assign` | Updates user role, designation, and hospital assignments within actor hierarchy. |
| `PUT /api/admin/users/{user_id}/facilities` | `roles:assign` | Updates authorized hospitals for the target user within actor scope. |
| `GET /api/admin/audit-events` | `monitoring:admin_view` | Reads immutable authorization/role/status audit event history. |

---

## 7. Frontend Integration

- **Registration & Login** ([src/pages/RegisterPage.jsx](file:///d:/Downloads/erflow_project/src/pages/RegisterPage.jsx), [src/pages/LoginPage.jsx](file:///d:/Downloads/erflow_project/src/pages/LoginPage.jsx)): Collects full name, email, hospital selection/name, optional designation, and password; establishes a session and routes the newly registered user to the dashboard.
- **Header Profile & Role Badge** ([src/dashboard/Header.jsx](file:///d:/Downloads/erflow_project/src/dashboard/Header.jsx)): Displays the user's assigned canonical role badge next to their name (`UserProfileMenu`) with a popover showing authorized hospitals, designation, and granted permissions.
- **Permission-Gated Navigation & Routes** ([src/dashboard/Sidebar.jsx](file:///d:/Downloads/erflow_project/src/dashboard/Sidebar.jsx), [src/App.jsx](file:///d:/Downloads/erflow_project/src/App.jsx)): Exposes **User Management** (`/dashboard/users`) strictly when `users:manage` is granted, and **Facility & Access** (`/dashboard/admin`) strictly when `facilities:configure`, `system_settings:manage`, `monitoring:admin_view`, or `users:manage` is granted.
- **User Management Console** ([src/dashboard/pages/UserManagement.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/UserManagement.jsx)): Supports searching by name/email/designation/hospital, filtering by role and account status, modifying roles/hospitals, suspending, and reactivating accounts while enforcing hierarchy rules cleanly in the UI alongside backend enforcement.

---

## 8. CLI & Environment Provisioning

Environment variables (`backend/auth/config.py`, `backend/auth/service.py`):
- `AUTH_REGISTRATION_ENABLED` (default `true` in dev, `false` in staging/production)
- `ERFLOW_BOOTSTRAP_SUPER_ADMIN_EMAIL`
- `ERFLOW_BOOTSTRAP_SUPER_ADMIN_PASSWORD`
- `ERFLOW_BOOTSTRAP_SUPER_ADMIN_NAME`

CLI utility (`python -m backend.auth.cli`):
- `bootstrap-super-admin`: Idempotently creates or verifies the initial `SUPER_ADMIN` strictly from environment variables (also executed automatically during FastAPI lifespan startup if env vars are configured and no active `SUPER_ADMIN` exists).
- `create-user --email ... --full-name ... --role ... [--designation ...] [--facility-id ...] [--password-env ...]`: Provisions active users in any canonical role without hardcoded defaults.
- `deactivate-user --user-id ...`: Disables an account from the command line.

---

## 9. Verification Results

Validation of the shared Operations Assistant permission was run on 2026-12-12:

- Focused backend chatbot authorization tests: **3 passed**.
- Frontend tests (`npm test`): **105 passed**.
- Production build (`npm run build`): passed; the main bundle exceeds 500 kB.
- Lint (`npm run lint`): completed with existing warnings.
- Full backend and chatbot test suites were attempted but did not complete during this run.
