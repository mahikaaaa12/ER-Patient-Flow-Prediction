import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function readSrc(relPath) {
  return fs.readFileSync(path.join(ROOT, relPath), "utf8");
}

test("Frontend API client uses HttpOnly cookies (credentials: include) and never stores tokens in Web Storage", () => {
  const apiSrc = readSrc("src/services/api.js");
  assert.match(apiSrc, /credentials:\s*"include"/, "All fetches must send HttpOnly cookies with credentials: include");
  assert.match(apiSrc, /X-CSRF-Token/, "Mutations must forward X-CSRF-Token header");
  assert.match(apiSrc, /\/api\/auth\/refresh/, "401 interceptor must call cookie refresh endpoint");
  assert.match(apiSrc, /_retriedAfterRefresh/, "401 retry guard must prevent refresh loops");
  assert.doesNotMatch(apiSrc, /localStorage\.(setItem|getItem).*token/i, "Auth tokens must never touch localStorage");
  assert.doesNotMatch(apiSrc, /sessionStorage\.(setItem|getItem).*token/i, "Auth tokens must never touch sessionStorage");
});

test("AuthContext and ERContext protect dashboard sessions and clear caches cleanly on logout", () => {
  const authCtx = readSrc("src/context/AuthContext.jsx");
  assert.match(authCtx, /erflowApi\.getCurrentUser/, "AuthContext must verify active session via backend /api/auth/me");
  assert.match(authCtx, /clearPredictionCache/, "AuthContext must purge cached predictions when session clears");
  assert.doesNotMatch(authCtx, /localStorage\.setItem.*(password|token|secret)/i);

  const erCtx = readSrc("src/context/ERContext.jsx");
  assert.match(erCtx, /targetMode === "REAL" && !isAuthenticated/, "ERContext must never dispatch unauthenticated REAL fetches");
});

test("App routing guards /dashboard behind ProtectedRoute and mounts /login and /register", () => {
  const appSrc = readSrc("src/App.jsx");
  assert.match(appSrc, /path="\/login"/);
  assert.match(appSrc, /path="\/register"/);
  assert.match(appSrc, /<ProtectedRoute>\s*<DashboardLayout \/>\s*<\/ProtectedRoute>/);

  const guardSrc = readSrc("src/components/ProtectedRoute.jsx");
  assert.match(guardSrc, /Navigate to="\/login"/);
});

test("LoginPage and RegisterPage contain zero hardcoded admin/default credentials", () => {
  const loginSrc = readSrc("src/pages/LoginPage.jsx");
  const regSrc = readSrc("src/pages/RegisterPage.jsx");

  assert.doesNotMatch(loginSrc, /admin123|password123|default.*password/i);
  assert.doesNotMatch(regSrc, /admin123|password123|default.*password/i);
  assert.match(loginSrc, /useState\(""\)/);
});

test("Frontend RBAC navigation, facility selector, and route permission guards are configured cleanly", () => {
  const authCtx = readSrc("src/context/AuthContext.jsx");
  assert.match(authCtx, /hasPermission/);
  assert.match(authCtx, /setActiveFacilityHeader/);

  const apiSrc = readSrc("src/services/api.js");
  assert.match(apiSrc, /X-Facility-ID/);

  const sidebarSrc = readSrc("src/dashboard/Sidebar.jsx");
  assert.match(sidebarSrc, /requiredPermission/);
  assert.match(sidebarSrc, /requiredAnyPermissions/);
  assert.match(sidebarSrc, /requiredPermission:\s*"forecast:view"/);
  assert.match(sidebarSrc, /requiredPermission:\s*"flow_patterns:view"/);
  assert.match(sidebarSrc, /requiredPermission:\s*"simulator:use"/);
  assert.match(sidebarSrc, /label: "Operations Assistant", icon: Bot, requiredPermission: "chatbot:access"/);
  assert.match(sidebarSrc, /\/dashboard\/users/);
  assert.match(sidebarSrc, /requiredPermission:\s*"users:manage"/);
  assert.match(sidebarSrc, /\/dashboard\/admin/);

  const appSrc = readSrc("src/App.jsx");
  assert.match(appSrc, /requiredPermission="forecast:view"/);
  assert.match(appSrc, /requiredPermission="flow_patterns:view"/);
  assert.match(appSrc, /requiredPermission="simulator:use"/);
  assert.match(appSrc, /path="ai-assistant"[\s\S]*?requiredPermission="chatbot:access"/);
  assert.match(appSrc, /requiredPermission="action_queue:view"/);
  assert.match(appSrc, /requiredAnyPermissions=\{\["monitoring:view", "monitoring:admin_view"\]\}/);
  assert.match(appSrc, /path="users"/);
  assert.match(appSrc, /path="admin"/);

  const regSrc = readSrc("src/pages/RegisterPage.jsx");
  assert.match(regSrc, /md:grid-cols-2/, "RegisterPage must use responsive two-column form layout");
  assert.match(regSrc, /name="full_name"/);
  assert.match(regSrc, /name="email"/);
  assert.match(regSrc, /name="hospital_name"/);
  assert.match(regSrc, /name="designation"/);
  assert.match(regSrc, /name="password"/);
  assert.match(regSrc, /name="confirm_password"/);
  assert.match(regSrc, /Select Your Role/);
  assert.match(regSrc, /name="requested_role"/);
  assert.match(regSrc, /PUBLIC_SIGNUP_ROLES/);
  assert.doesNotMatch(regSrc, /PENDING_APPROVAL|administrator approval/i);
  assert.doesNotMatch(regSrc, /<select[^>]*name="role"/i, "Signup page must never include an assigned role selector");
  assert.doesNotMatch(regSrc, /<select[^>]*name="assigned_role"/i);

  assert.match(apiSrc, /AUTH_SERVICE_UNREACHABLE/, "Auth network errors must not be mislabeled as prediction unavailability");

  const headerSrc = readSrc("src/dashboard/Header.jsx");
  assert.match(headerSrc, /UserProfileMenu/);
  assert.match(headerSrc, /getRoleDisplayMeta/);

  const userMgmtSrc = readSrc("src/dashboard/pages/UserManagement.jsx");
  assert.doesNotMatch(userMgmtSrc, /adminApproveUser|adminRejectUser|PENDING_APPROVAL|approval status/i);
  assert.match(userMgmtSrc, /adminSuspendUser/);
  assert.match(userMgmtSrc, /adminReactivateUser/);
  assert.match(userMgmtSrc, /adminUpdateUserRole/);
  assert.match(userMgmtSrc, /Filter by hospital/);

  assert.match(userMgmtSrc, /Filter by assigned role/);
  assert.match(userMgmtSrc, /confirmAction/);

  const rbacJs = readSrc("src/dashboard/utils/rbac.js");
  for (const r of ["SUPER_ADMIN", "HOSPITAL_ADMIN", "ER_MANAGER", "DOCTOR", "NURSE", "DATA_ANALYST", "VIEWER"]) {
    assert.ok(rbacJs.includes(r), `src/dashboard/utils/rbac.js must include ${r}`);
  }
});
