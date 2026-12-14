# ERFlow Role-Based Access Control (RBAC) & Facility Permission Matrix

ERFlow separates **user identity** (`users`), **role assignments** (`user_role_assignments`), **permission definitions** (`backend/auth/rbac.py`), and **facility access grants** (`facilities`, `user_facility_assignments`), enforced on the backend via reusable FastAPI authorization dependencies (`backend/auth/dependencies.py`) and persisted audit trails (`authorization_audit_events`).

---

## 1. Roles Overview

| Role | Least-Privilege Scope | Self-Registration Default? |
|---|---|---|
| `ADMINISTRATOR` | Full user management, role & facility assignments, platform system settings, administrative monitoring, audit logs, and cross-facility oversight | **No** (provision via `backend.auth.cli` or existing `ADMINISTRATOR`) |
| `HOSPITAL_ADMINISTRATOR` | Operational dashboards, facility configuration within authorized facilities, recommendations review, action queue read view, reports, chatbot | No |
| `CHARGE_NURSE` | Operational dashboards, surge alerts & alert acknowledgement, recommendations review, action queue creation/acknowledgement/management within authorized facilities & permitted assignments, chatbot | No |
| `ANALYST` | Analytical dashboards, aggregated predictions, historical reports, model monitoring (`GET /api/monitoring`), action queue read view, chatbot | No |
| `VIEWER` | Read-only access to explicitly authorized facility dashboards, predictions, and operational reports | **Yes** (starts with `VIEWER` and zero facility grants until assigned) |

---

## 2. Role-to-Permission Matrix

| Permission | `ADMINISTRATOR` | `HOSPITAL_ADMINISTRATOR` | `CHARGE_NURSE` | `ANALYST` | `VIEWER` |
|---|:---:|:---:|:---:|:---:|:---:|
| `users:manage` (`GET/POST/PATCH /api/admin/users/*`) | Yes | — | — | — | — |
| `roles:assign` (`PATCH /api/admin/users/{id}/role`, `PUT .../facilities`) | Yes | — | — | — | — |
| `system_settings:manage` (`POST /api/facilities`, `GET/PATCH /api/admin/settings`) | Yes | — | — | — | — |
| `monitoring:admin_view` (`GET /api/admin/monitoring`, `GET /api/admin/audit-events`) | Yes | — | — | — | — |
| `monitoring:view` (`GET /api/monitoring`) | Yes | — | — | Yes | — |
| `facilities:read` (`GET /api/facilities`, `GET /api/facilities/{id}`) | Yes | Yes* | Yes* | Yes* | Yes* |
| `facilities:configure` (`PATCH /api/facilities/{id}/config`) | Yes | Yes* | — | — | — |
| `dashboard:view` (`GET/POST /api/dashboard/overview`) | Yes | Yes* | Yes* | Yes* | Yes* |
| `predictions:read` (`/api/predict/*`, `/api/forecast/arrivals`, `/api/patterns/flow`) | Yes | Yes* | Yes* | Yes* | Yes* |
| `surge:view` (`POST /api/surge/detect`) | Yes | Yes* | Yes* | Yes* | — |
| `surge:acknowledge` (`POST /api/surge/acknowledge`) | Yes | — | Yes* | — | — |
| `recommendations:review` (`GET/POST /api/orchestrator/analyze`, `/api/operations/orchestrator`) | Yes | Yes* | Yes* | Yes* | — |
| `reports:view` (Operational & historical reports) | Yes | Yes* | Yes* | Yes* | Yes* |
| `action_queue:view` (`GET /api/orchestrator/action-queue*`) | Yes | Yes* | Yes* | Yes* | — |
| `action_queue:create` (`POST /api/orchestrator/action-queue`, `/items`) | Yes | — | Yes* | — | — |
| `action_queue:acknowledge` (`PATCH /api/orchestrator/action-queue/{id}/status` -> `ACKNOWLEDGED`) | Yes | — | Yes** | — | — |
| `action_queue:manage` (`MONITORING`, `COMPLETED`, `NEW`, assignment updates) | Yes | — | Yes** | — | — |
| `chatbot:access` (Operations Assistant, `POST /api/ai-assistant/query`, `/api/chat`, `/api/rag/query`) | Yes | Yes* | Yes* | Yes* | Yes* |
| `chatbot_session:manage` (`GET/DELETE /api/chat/history|session/{id}`; owner-scoped) | Yes | Yes*** | Yes*** | Yes*** | Yes*** |

\* Scoped to facilities explicitly assigned to the user in `user_facility_assignments` (`403 FACILITY_ACCESS_DENIED` otherwise).  
\** Additionally scoped by action assignment: a `CHARGE_NURSE` cannot modify an action item explicitly assigned to another user (`403 ACTION_ASSIGNMENT_FORBIDDEN`).  
\*** Scoped to sessions owned by the authenticated user (`403 SESSION_ACCESS_DENIED` for another user's session).

---

## 3. Shared Operations Assistant Access

The `chatbot:access` permission is granted to all seven canonical roles for the React route, navigation item, FastAPI assistant query, chatbot message, health, and RAG endpoints. Conversation history uses `chatbot_session:manage` with server-side ownership enforcement. Chat requests still require a valid authenticated session and facility checks; separate administrative API permissions continue to guard management operations.

## 4. Server-Side Identity Derivation & Audit Events

- **Trusted Actor Fields**: On action queue creation, acknowledgement, updates, and resolution (`action_queue_service.py`), `created_by`, `updated_by`, `acknowledged_by`, and `resolved_by` (and their `*_user_id` foreign keys) are always derived server-side from the verified authenticated user identity (`principal.user`). Client-supplied actor fields are never trusted.
- **Authorization Audit Log (`authorization_audit_events`)**: Records `ROLE_ASSIGNED`, `FACILITY_ACCESS_UPDATED`, `FACILITY_CREATED`, `FACILITY_CONFIG_UPDATED`, `SYSTEM_SETTINGS_UPDATED`, `USER_STATUS_CHANGED`, `ACTION_CREATED`, `ACTION_MODIFIED`, `SURGE_ALERT_ACKNOWLEDGED`, and `ACCESS_DENIED` decisions with timestamp, actor ID/email/role, target resource, and facility ID.
- **UI vs Security Boundary**: Frontend navigation (`src/dashboard/Sidebar.jsx`) and UI controls hide unauthorized views/buttons for usability, while backend FastAPI dependencies (`require_permission`, `require_facility_permission`, `enforce_facility_access`) remain mandatory on every protected endpoint across both `backend/` and `chatbot/`.
