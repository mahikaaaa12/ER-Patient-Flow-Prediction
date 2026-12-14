import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function readRel(relPath) {
  return fs.readFileSync(path.join(ROOT, relPath), "utf8");
}

function existsRel(relPath) {
  return fs.existsSync(path.join(ROOT, relPath));
}

test("Repository enforces a single authoritative frontend without nested duplicate tree", () => {
  const requiredRootFiles = [
    "index.html",
    "package.json",
    "package-lock.json",
    "vite.config.js",
    "nginx.conf",
    "Dockerfile",
    "docker-compose.yml",
    ".env.example",
    ".env.production",
    "src/main.jsx",
    "src/App.jsx",
    "src/index.css",
    "src/config/appConfig.js",
    "src/services/api.js",
    "src/services/apiError.js",
  ];
  for (const rel of requiredRootFiles) {
    assert.ok(existsRel(rel), `Missing authoritative root frontend file: ${rel}`);
  }

  assert.equal(
    existsRel("erflow_project"),
    false,
    "Stale nested erflow_project/ clone directory must remain removed"
  );
  assert.equal(
    existsRel("src/dashboard/components/PatientFlowPipeline.jsx"),
    false,
    "Deprecated hardcoded PatientFlowPipeline.jsx must not exist alongside PatientFlowJourney.jsx"
  );
});

test("Docker, CI, and ignore configs target repository root and exclude duplicate frontend paths", () => {
  const dockerfile = readRel("Dockerfile");
  assert.match(dockerfile, /COPY package\*\.json \.\//);
  assert.match(dockerfile, /COPY index\.html vite\.config\.js \.\//);
  assert.match(dockerfile, /COPY src \.\/src/);
  assert.doesNotMatch(dockerfile, /COPY erflow_project\//);

  const compose = readRel("docker-compose.yml");
  assert.match(compose, /dockerfile:\s*Dockerfile/);
  assert.match(compose, /VITE_API_BASE_URL=/);
  assert.match(compose, /VITE_CHATBOT_API_URL=/);

  const ci = readRel(".github/workflows/ci.yml");
  assert.match(ci, /cache-dependency-path:\s*package-lock\.json/);
  assert.match(ci, /run:\s*npm test/);
  assert.match(ci, /run:\s*npm run build/);
  assert.doesNotMatch(ci, /cd erflow_project/);
  assert.doesNotMatch(ci, /erflow_project\/package-lock\.json/);

  const dockerignore = readRel(".dockerignore");
  assert.doesNotMatch(dockerignore, /erflow_project\//);
});

test("All required ERFlow application modules, routes, and navigation entries remain intact", () => {
  const appSrc = readRel("src/App.jsx");
  const requiredRoutes = [
    'path="/"',
    'path="/login"',
    'path="/register"',
    'path="/dashboard"',
    'path="orchestrator"',
    'path="forecast"',
    'path="waiting-time"',
    'path="crowding-risk"',
    'path="flow-patterns"',
    'path="surge-detection"',
    'path="scenario-simulator"',
    'path="monitoring"',
    'path="reports"',
    'path="ai-assistant"',
    'path="admin"',
  ];
  for (const routeToken of requiredRoutes) {
    assert.ok(appSrc.includes(routeToken), `Expected route missing in src/App.jsx: ${routeToken}`);
  }

  const sidebarSrc = readRel("src/dashboard/Sidebar.jsx");
  const requiredNavTargets = [
    '"/dashboard"',
    '"/dashboard/orchestrator"',
    '"/dashboard/forecast"',
    '"/dashboard/waiting-time"',
    '"/dashboard/crowding-risk"',
    '"/dashboard/flow-patterns"',
    '"/dashboard/surge-detection"',
    '"/dashboard/scenario-simulator"',
    '"/dashboard/monitoring"',
    '"/dashboard/reports"',
    '"/dashboard/ai-assistant"',
    '"/dashboard/admin"',
  ];
  for (const navTarget of requiredNavTargets) {
    assert.ok(sidebarSrc.includes(navTarget), `Expected nav item missing in Sidebar.jsx: ${navTarget}`);
  }
});

test("Authoritative production URLs, env config, and centralized API/chatbot integration are preserved", () => {
  const prodEnv = readRel(".env.production");
  assert.match(prodEnv, /VITE_API_BASE_URL=https:\/\/erflow-backend\.onrender\.com/);

  const appConfigSrc = readRel("src/config/appConfig.js");
  assert.match(appConfigSrc, /VITE_API_BASE_URL/);
  assert.match(appConfigSrc, /VITE_CHATBOT_API_URL/);
  assert.match(appConfigSrc, /VITE_ERFLOW_APP_MODE/);
  assert.match(appConfigSrc, /https:\/\/erflow-backend\.onrender\.com/);
  assert.match(appConfigSrc, /https:\/\/erflow-chatbot\.onrender\.com/);
  assert.doesNotMatch(appConfigSrc, /BACKEND_INTERNAL_AUTH_TOKEN|AUTH_JWT_SECRET/);

  const aiAssistantSrc = readRel("src/dashboard/pages/AIAssistant.jsx");
  assert.match(aiAssistantSrc, /erflowApi\.sendChatMessage/);
  assert.doesNotMatch(aiAssistantSrc, /\bfetch\s*\(/);
});
