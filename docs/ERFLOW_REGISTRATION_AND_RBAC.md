# ERFlow Registration, Service Availability Isolation & Role-Based Access Control (RBAC)

## 1. Registration Workflow

ERFlow's registration flow (`/register` -> `POST /api/auth/register`) collects operator onboarding details cleanly in a responsive two-column form ([src/pages/RegisterPage.jsx](file:///d:/Downloads/erflow_project/src/pages/RegisterPage.jsx)):
- **Left Column**: Full Name (`full_name`), Work Email (`email`), Registered Hospital Directory selector (`availableHospitals`), Hospital Name or Identifier (`hospital_name` / `hospital_id`)
- **Right Column**: Designation (Optional) (`designation`), Password (`password`), Confirm Password (`confirm_password`), and **Select Your Role** (`requested_role`) with contextual role descriptions

Registration decoupling & resilience guarantees:
- **Independent from ML Prediction Engines**: [backend/main.py](file:///d:/Downloads/erflow_project/backend/main.py) keeps the Core FastAPI server, Authentication (`/api/auth/*`), Facility directory, and Action Queue operational even when ML artifact initialization fails (`lifespan` enters degraded mode instead of terminating the API process).
- **Accurate Error Attribution**: [src/services/api.js](file:///d:/Downloads/erflow_project/src/services/api.js) distinguishes `/api/auth/*` network failures (`AUTH_SERVICE_UNREACHABLE`) from ML prediction endpoint unavailability (`SERVICE_UNAVAILABLE`), preventing auth/CORS/connectivity errors on `/register` from falsely displaying `"Prediction services temporarily unavailable."`.
- **Health Probe Failures Stay Unverified**: A failed aggregate health request no longer marks individual ML models offline without model/runtime evidence. Registration uses the direct `/api/auth/config` probe as its auth-service status.
- **Vite Local Port Support**: Backend and Chatbot CORS middleware ([backend/main.py](file:///d:/Downloads/erflow_project/backend/main.py), [chatbot/main.py](file:///d:/Downloads/erflow_project/chatbot/main.py), [docker-compose.yml](file:///d:/Downloads/erflow_project/docker-compose.yml)) permit credentialed requests from `localhost:5173`, `localhost:5174`, `localhost:5175`, and local Vite dev ports `5173–5179`.
- **Service Health Matrix**: `GET /api/health` and [src/dashboard/utils/serviceHealth.js](file:///d:/Downloads/erflow_project/src/dashboard/utils/serviceHealth.js) report independent `AVAILABLE`, `DEGRADED`, `UNAVAILABLE`, or `UNKNOWN` statuses for `main_api`, `auth_service`, `prediction_services`, `ml_models`, `database`, and `chatbot`.

---

## 2. Available Roles

All seven canonical roles defined in [backend/auth/rbac.py](file:///d:/Downloads/erflow_project/backend/auth/rbac.py), [chatbot/app/core/auth.py](file:///d:/Downloads/erflow_project/chatbot/app/core/auth.py), and [src/dashboard/utils/rbac.js](file:///d:/Downloads/erflow_project/src/dashboard/utils/rbac.js):

1. **`SUPER_ADMIN`** — System-wide administration, user management, role management and platform configuration.
2. **`HOSPITAL_ADMIN`** — Hospital-level operational management, user oversight and hospital reporting.
3. **`ER_MANAGER`** — Emergency department operations, patient-flow monitoring, crowd-risk monitoring and action management.
4. **`DOCTOR`** — Read-only access to relevant emergency department operational information and forecasts.
5. **`NURSE`** — Access to relevant patient-flow information, waiting-time monitoring and crowding information.
6. **`DATA_ANALYST`** — Access to operational trends, ML evaluation reports, prediction analytics and model monitoring.
7. **`VIEWER`** — Read-only access to authorized dashboards and operational reports.

---

## 3. Immediate Registration and Role Assignment

`requested_role` is validated against the public operational roles (`ER_MANAGER`, `DOCTOR`, `NURSE`, `DATA_ANALYST`, `VIEWER`) and is assigned immediately as the user's canonical role. `SUPER_ADMIN` and `HOSPITAL_ADMIN` cannot be selected at public signup; they remain available only through secure provisioning and authorized administrative role management.

The backend resolves the supplied hospital name or identifier against the active public hospital directory. Signup fails if it does not match an active facility, and a successful account receives a grant only to that selected facility. Client supplied `role` and `account_status` values do not control authorization. Passwords are validated and Argon2id hashed; the response establishes the authenticated cookie session and the frontend routes to the dashboard.

Login continues to require valid credentials and an `ACTIVE` account. Suspended and disabled accounts remain blocked. Admins retain scoped role changes, facility grants, suspension, reactivation, and audit capabilities. Hospital isolation and route and API permission checks remain enforced server-side.

## 5. Permission Matrix

| Module / Capability | Required Permission | `SUPER_ADMIN` | `HOSPITAL_ADMIN` | `ER_MANAGER` | `DOCTOR` | `NURSE` | `DATA_ANALYST` | `VIEWER` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Overview | `dashboard:view` | Yes | Yes | Yes | Yes | Yes | Yes | Yes |
| Patient Forecast | `forecast:view` | Yes | Yes | Yes | Yes | No | Yes | Yes (RO) |
| Waiting Time | `predictions:read` | Yes | Yes | Yes | Yes | Yes | Yes | Yes (RO) |
| Crowding Risk | `predictions:read` | Yes | Yes | Yes | Yes | Yes | Yes | Yes (RO) |
| Flow Patterns | `flow_patterns:view` | Yes | Yes | Yes | No | Yes | Yes | No |
| Scenario Simulator | `simulator:use` | Yes | Yes | Yes | No | No | Yes | No |
| Surge Detection | `surge:view` | Yes | Yes | Yes | Yes | Yes | Yes | No |
| Surge Acknowledge | `surge:acknowledge` | Yes | Yes | Yes | Yes | Yes | No | No |
| Action Queue View | `action_queue:view` | Yes | Yes | Yes | Yes | Yes | Yes | No |
| Action Queue Create/Manage | `action_queue:manage` | Yes | No | Yes | No | Yes | No | No |
| Operations Reports | `reports:view` | Yes | Yes | Yes | Yes | Yes | Yes | Yes (RO) |
| Model Monitoring | `monitoring:view` | Yes | No | Yes | No | No | Yes | No |
| AI Operations Assistant | `chatbot:access` | Yes | Yes | Yes | Yes | Yes | Yes | Yes |
| User Management | `users:manage` | Yes | Yes (Scoped) | No | No | No | No | No |
| Hospital Configuration | `facilities:configure` | Yes | Yes (Scoped) | No | No | No | No | No |
| System Settings & Global Monitoring | `system_settings:manage` / `monitoring:admin_view` | Yes | No | No | No | No | No | No |

---

## 6. Backend Authorization

Enforced in [backend/auth/dependencies.py](file:///d:/Downloads/erflow_project/backend/auth/dependencies.py), [backend/auth/service.py](file:///d:/Downloads/erflow_project/backend/auth/service.py), and routers:
- Every protected route requires `require_authenticated_user`, `require_permission(...)`, `require_any_permission(...)`, or `require_facility_permission(...)`.
- `verify_access_token` always queries the live database user record (`account_status == "ACTIVE"`, live `assigned_role`, live `permissions`, live `facilities`), ensuring role updates and suspensions take immediate effect without trusting stale client JWT claims.
- `DEMO` mode triggers client-side simulation flags/pipelines where permitted, but backend API and chatbot authentication/authorization still enforce valid sessions, role permissions, and facility grants.

---

## 7. Frontend Route Protection

- [src/components/ProtectedRoute.jsx](file:///d:/Downloads/erflow_project/src/components/ProtectedRoute.jsx) + [src/App.jsx](file:///d:/Downloads/erflow_project/src/App.jsx) guard every dashboard sub-route (`forecast`, `waiting-time`, `crowding-risk`, `flow-patterns`, `surge-detection`, `scenario-simulator`, `monitoring`, `reports`, `ai-assistant`, `users`, `admin`) with backend-synced permissions.
- [src/dashboard/Sidebar.jsx](file:///d:/Downloads/erflow_project/src/dashboard/Sidebar.jsx) hides navigation items the user lacks permissions for, while backend FastAPI dependencies remain the authoritative security enforcement layer.

---

## 8. Hospital-Level Access Isolation

- Authenticated non-Super-Admin requests must resolve to an authorized hospital (`X-Facility-ID` or body `facility_id`) verified via `enforce_facility_access` / `verify_body_facility_access`.
- Requesting predictions, action queues, facility configuration, chatbot context, or user management for an unauthorized hospital returns HTTP `403` (`FACILITY_ACCESS_FORBIDDEN` / `CROSS_HOSPITAL_ACCESS_DENIED`) and appends an `ACCESS_DENIED` entry to `authorization_audit_events`.
- `HOSPITAL_ADMIN` role assignments are restricted to `HOSPITAL_ASSIGNABLE_ROLES` (`ER_MANAGER`, `DOCTOR`, `NURSE`, `DATA_ANALYST`, `VIEWER`) strictly within hospitals granted to that Hospital Admin.

---

## 9. Database Changes

- Alembic revision [0005_requested_and_assigned_roles.py](file:///d:/Downloads/erflow_project/backend/migrations/versions/0005_requested_and_assigned_roles.py) adds role assignment metadata. Forward revision `0006_immediate_operational_signup.py` converts legacy pending accounts safely: operational choices become active with a matching active facility grant, administrative or invalid choices become `VIEWER`, and old rejected accounts become disabled. Startup schema initialization applies the same migration for databases not upgraded through Alembic.
- Revision `0005_requested_and_assigned_roles.py` (revises `0004_enterprise_rbac_users`):
  - Adds `requested_role` (`VARCHAR(64)`, nullable, indexed `ix_users_requested_role`) and `role_assigned_at` (`TIMESTAMPTZ` / `TIMESTAMP`, nullable) to `users`.
  - Backfills `role_assigned_at` from `created_at` for existing `ACTIVE` rows.
- Matching columns and additive local schema guard added in [backend/db/models.py](file:///d:/Downloads/erflow_project/backend/db/models.py) and [backend/db/session.py](file:///d:/Downloads/erflow_project/backend/db/session.py).

---

## 10. Super Admin Bootstrap Instructions

Public registration never activates or assigns `SUPER_ADMIN`. Provision the initial platform Super Admin via environment configuration or the CLI:

```bash
export ERFLOW_BOOTSTRAP_SUPER_ADMIN_EMAIL="superadmin@hospital.org"
export ERFLOW_BOOTSTRAP_SUPER_ADMIN_PASSWORD="<strong-min-12-char-password>"
export ERFLOW_BOOTSTRAP_SUPER_ADMIN_NAME="Enterprise Super Admin"

# Option A: Execute management CLI directly
python -m backend.auth.cli bootstrap-super-admin

# Option B: FastAPI lifespan startup runs idempotent bootstrap automatically when env vars are set
```

Additional operator accounts can also be provisioned explicitly via CLI:
```bash
python -m backend.auth.cli create-user \
  --email "lead@hospital.org" \
  --full-name "Hospital Admin Lead" \
  --role HOSPITAL_ADMIN \
  --facility-id default-ed \
  --password-env ADMIN_TEMP_PASSWORD
```

---

## 11. Validation Results

Validation run on 2026-12-12 for shared Operations Assistant access:

- Focused backend chatbot authorization tests � **2 passed**, covering all seven role permissions, chat/RAG/history endpoints, session ownership, hospital isolation, expired tokens, suspended-account rejection, and denied admin settings access.
- `npm test` � **105 passed**.
- `npm run build` � passed; Vite reports the main JavaScript bundle exceeds 500 kB.
- `npm run lint` � completed with warnings in the existing codebase.
- Full backend and chatbot suites were attempted but did not complete in this run; see the execution report for details.

## 12. Known Limitations

- Hospital selection is validated against the active facility directory, but the application does not independently validate an organization's email domain or identity documents. Operational role selection grants the selected role immediately; administrative roles remain restricted.
- End-to-end browser checks remain separate from the automated backend and frontend coverage. Automated backend and frontend suites passed as reported above.
- Lint completes with warnings, and the production build reports a large main bundle. These do not fail the build but remain cleanup and performance work.
- Registration, login, and health checks require the configured FastAPI service and database to be reachable. Prediction/model outages are reported independently and do not gate account creation.
