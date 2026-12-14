# ERFlow Frontend Architecture & Consolidation Guide

**Status:** Consolidated Single Authoritative Frontend Application  
**Framework:** React 19.2.7 · Vite 8.1.1 · Tailwind CSS v4 (`@tailwindcss/vite 4.3.3`) · React Router v7 (`7.18.1`)  
**Entry Point:** [`index.html`](file:///d:/Downloads/erflow_project/index.html) → [`src/main.jsx`](file:///d:/Downloads/erflow_project/src/main.jsx) → [`src/App.jsx`](file:///d:/Downloads/erflow_project/src/App.jsx)

---

## 1. Repository Consolidation & Duplication Audit

Prior to Phase 4 consolidation, the repository contained two frontend application trees plus a superseded flow-pipeline component:

| Aspect | Authoritative Root Frontend (`./`) — **Retained** | Nested Clone (`./erflow_project/`) — **Removed** |
| :--- | :--- | :--- |
| **Git Status / Origin** | Active `HEAD` (`13c9249` + Phases 1–3) | Stale embedded gitlink (`160000` pinned at `d2281e7`, 5+ commits + 3 phases behind) |
| **Packages (`package.json`)** | `react 19.2.7`, `react-router-dom 7.18.1`, `@tailwindcss/vite 4.3.3`, `lucide-react`, `react-markdown 10.1.0`, `remark-gfm 4.0.1` + `"test"` script | Missing `react-markdown`, `remark-gfm`, and test script |
| **Routes & Modules** | `16` routes: `/`, `/login`, `/register`, `NotFound`, plus `12` protected `/dashboard/*` views (incl. Action Queue / Command Center, Reports, Facility & Access) | Only `11` routes; lacked `/login`, `/register`, `/dashboard/orchestrator`, `/dashboard/reports`, `/dashboard/admin` |
| **Authentication & RBAC** | `AuthContext.jsx`, `ProtectedRoute.jsx`, HttpOnly cookies + CSRF (`X-CSRF-Token`), refresh retry, multi-facility header (`X-Facility-ID`) | Absent |
| **API & Error Contracts** | Centralized `api.js` + `apiError.js` (`X-Request-ID`, structured validation envelopes, explicit `VITE_CHATBOT_API_URL` targeting `:8001` / `erflow-chatbot.onrender.com`) | Pre-fix `appConfig.js` routed production chatbot traffic to `:8000` fallback |
| **REAL/DEMO Isolation** | `ModeContext.jsx` + `predictionCache.js` (`AbortSignal` cancellation, state-scoped session cache) | Absent |
| **Phase 3 ML UI Integration** | `Statistical Direct Ridge v2.0.0`, `80%/90%/95%` conformal uncertainty bands (`PatientForecast.jsx` + `TrendChart.jsx`), 4-state surge tracker (`SurgeDetection.jsx`) | Outdated LSTM UI and legacy `1.4` / `88%` static surge text |
| **Unique Features Found** | Complete superset of all UI pages and assets | **0 unique files** in `src/` or `public/`; normalized file diffs matched commit `d2281e7` 100% |

### Removed Redundancies & Updated Deployment Wiring
1. **Removed Duplicate Tree (`erflow_project/`):** Confirmed zero unique source or public assets, then deleted the stale nested repository clone (note: if Git retains the unmerged `160000` index gitlink `erflow_project`, run `git rm --cached erflow_project` when committing).
2. **Removed Superseded Component ([`PatientFlowPipeline.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/components/PatientFlowPipeline.jsx) deleted):** Unreferenced legacy 4-stage widget containing hardcoded fallback predictions (`28 pts/hr`, `67 min`, `"CRITICAL"`); consolidated onto [`PatientFlowJourney.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/components/PatientFlowJourney.jsx), which explicitly displays `"Data unavailable"` when backend metrics are missing.
3. **Fixed CI Pipeline ([`.github/workflows/ci.yml`](file:///d:/Downloads/erflow_project/.github/workflows/ci.yml)):** Re-pointed `frontend-ci` from stale `erflow_project/` to repository root (`package-lock.json`, `npm ci`, `npm run lint`, `npm test`, `npm run build`).
4. **Cleaned Container Configs ([`.dockerignore`](file:///d:/Downloads/erflow_project/.dockerignore), [`Dockerfile`](file:///d:/Downloads/erflow_project/Dockerfile), [`docker-compose.yml`](file:///d:/Downloads/erflow_project/docker-compose.yml)):** Removed obsolete `erflow_project/*` ignore paths; Docker multi-stage Nginx build compiles strictly from root `index.html`, `vite.config.js`, `public/`, and `src/`.

---

## 2. Application Provider Tree & Directory Structure

```text
index.html
 └─ src/main.jsx
     └─ BrowserRouter
         └─ AuthProvider            (Cookie session hydration, RBAC permissions, active facility)
             └─ ModeProvider        (REAL vs DEMO mode toggle & invalidation boundary)
                 └─ ERProvider      (Operational state inputs, AbortController-safe overview cache)
                     └─ AppContent  (Routes guarded by ProtectedRoute & ErrorBoundary)
```

### Folder Organization (`src/`)
- **`config/`**: [`appConfig.js`](file:///d:/Downloads/erflow_project/src/config/appConfig.js) — public client URL resolution (`VITE_API_BASE_URL`, `VITE_CHATBOT_API_URL`, `VITE_ERFLOW_APP_MODE`).
- **`services/`**: [`api.js`](file:///d:/Downloads/erflow_project/src/services/api.js) (centralized HTTP client for ML backend, Action Queue, Auth, and Chatbot) and [`apiError.js`](file:///d:/Downloads/erflow_project/src/services/apiError.js) (canonical `{success: false, error}` parsing, client validation, `X-Request-ID` generation).
- **`context/`**: [`AuthContext.jsx`](file:///d:/Downloads/erflow_project/src/context/AuthContext.jsx), [`ModeContext.jsx`](file:///d:/Downloads/erflow_project/src/context/ModeContext.jsx), [`ERContext.jsx`](file:///d:/Downloads/erflow_project/src/context/ERContext.jsx), [`predictionCache.js`](file:///d:/Downloads/erflow_project/src/context/predictionCache.js).
- **`pages/`**: Public pages — [`LandingPage.jsx`](file:///d:/Downloads/erflow_project/src/pages/LandingPage.jsx), [`LoginPage.jsx`](file:///d:/Downloads/erflow_project/src/pages/LoginPage.jsx), [`RegisterPage.jsx`](file:///d:/Downloads/erflow_project/src/pages/RegisterPage.jsx), [`NotFound.jsx`](file:///d:/Downloads/erflow_project/src/pages/NotFound.jsx).
- **`components/`**: Route guard ([`ProtectedRoute.jsx`](file:///d:/Downloads/erflow_project/src/components/ProtectedRoute.jsx)) and public landing showcase sections.
- **`dashboard/`**: Layout shell ([`DashboardLayout.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/DashboardLayout.jsx), [`Header.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/Header.jsx), [`Sidebar.jsx`](file:///d:/Downloads/erflow_project/src/dashboard/Sidebar.jsx)), `DEMO`-only [`mockData.js`](file:///d:/Downloads/erflow_project/src/dashboard/mockData.js), reusable components (`dashboard/components/`), report parser (`dashboard/utils/`), and operational modules (`dashboard/pages/`).

---

## 3. Authoritative Route & Module Matrix

All dashboard routes sit inside `<ProtectedRoute><DashboardLayout /></ProtectedRoute>` and enforce server-verified RBAC permissions:

| Route | Component | Required Permission(s) | Operational Role |
| :--- | :--- | :--- | :--- |
| `/` | `LandingPage` | Public | Product overview & entry navigation |
| `/login` | `LoginPage` | Public | Cookie-based authentication |
| `/register` | `RegisterPage` | Public | User registration (when deployment allows) |
| `/dashboard` | `Overview` | `dashboard:view` | Executive overview KPIs, [`PatientFlowJourney`](file:///d:/Downloads/erflow_project/src/dashboard/components/PatientFlowJourney.jsx), operational summary |
| `/dashboard/orchestrator` | `EDCommandOrchestrator` | `action_queue:view` | Operational Command Center & PostgreSQL Action Queue lifecycle |
| `/dashboard/forecast` | `PatientForecast` | `predictions:read` | `Statistical Direct Ridge v2.0.0` arrival forecasts + `80%/90%/95%` conformal bounds |
| `/dashboard/waiting-time` | `WaitingTime` | `predictions:read` | XGBoost wait-time risk & SHAP factor attributions |
| `/dashboard/crowding-risk` | `CrowdingRisk` | `predictions:read` | 4-tier crowding classification (`Low`, `Moderate`, `High`, `Critical`) |
| `/dashboard/flow-patterns` | `FlowPatterns` | `predictions:read` | Unsupervised K-Means (`K=3`) + 2D PCA flow regime clustering |
| `/dashboard/surge-detection` | `SurgeDetection` | `surge:view` | 4-state hysteresis surge monitor synced with `/api/surge/policy` |
| `/dashboard/scenario-simulator` | `ScenarioSimulator` | `predictions:read` | Multi-parameter what-if simulation without mutating live Action Queue |
| `/dashboard/monitoring` | `ModelMonitoring` | `monitoring:view` or `monitoring:admin_view` | Runtime latency, errors, queue overload, and input drift alerts |
| `/dashboard/reports` | `Reports` | `reports:view` | Structured clinical/operational report generator & viewer |
| `/dashboard/ai-assistant` | `AIAssistant` | `chatbot:use` | RAG & ML conversational assistant delegating to chatbot API (`:8001`) |
| `/dashboard/admin` | `AccessGovernance` | `facilities:configure` or `users:manage` | Role assignments, facility access governance, user status management |

---

## 4. Environment Configuration & Build Scripts

### Public Frontend Environment Variables (`VITE_*` Only)
Never inject backend secrets (`AUTH_JWT_SECRET`, `BACKEND_INTERNAL_AUTH_TOKEN`, `POSTGRES_PASSWORD`) into `VITE_*` variables.

| Variable | Local Default (`vite.config.js` / Dev) | Docker Compose (`docker-compose.yml`) | Production (`.env.production` / Render) |
| :--- | :--- | :--- | :--- |
| `VITE_API_BASE_URL` | `http://localhost:8000` | `http://localhost:8000` | `https://erflow-backend.onrender.com` |
| `VITE_CHATBOT_API_URL` | `http://localhost:8001` | `http://localhost:8001` | `https://erflow-chatbot.onrender.com` *(fallback in `appConfig.js`)* |
| `VITE_ERFLOW_APP_MODE` | `REAL` | `REAL` | `REAL` |

- **Vite Dev Proxy ([`vite.config.js`](file:///d:/Downloads/erflow_project/vite.config.js)):** Proxies `/api/chat` → `http://localhost:8001` and `/api` → `http://localhost:8000`.
- **Production SPA Serving ([`nginx.conf`](file:///d:/Downloads/erflow_project/nginx.conf)):** Serves built `/usr/share/nginx/html` with gzip compression and `try_files $uri $uri/ /index.html` client-side routing fallback.

### Standard NPM Scripts ([`package.json`](file:///d:/Downloads/erflow_project/package.json))
- `npm run dev` — Start Vite development server.
- `npm run lint` — Run `oxlint` across active root files (`.oxlintrc.json`).
- `npm test` — Run all frontend Node regression test suites (`node --test "tests/*.test.js"`).
- `npm run build` — Compile production static assets into `dist/`.
- `npm run preview` — Preview compiled production bundle locally.
