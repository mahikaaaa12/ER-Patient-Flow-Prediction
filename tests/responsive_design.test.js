import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

function readRel(relPath) {
  return fs.readFileSync(path.join(REPO_ROOT, relPath), "utf8");
}

test("Application shell enforces responsive sidebar overflow, mobile drawer, and touch-sized header controls", () => {
  const sidebarSrc = readRel("src/dashboard/Sidebar.jsx");
  assert.match(sidebarSrc, /overflow-y-auto/, "Sidebars must scroll vertically on compact viewport heights");
  assert.match(sidebarSrc, /h-10 w-10/, "Mobile drawer close control must meet touch-target height");
  assert.match(sidebarSrc, /min-h-\[42px\]/, "Navigation items must keep accessible touch targets on mobile");

  const headerSrc = readRel("src/dashboard/Header.jsx");
  assert.match(headerSrc, /flex-wrap/, "Header must allow controlled wrapping on narrow mobile screens");
  assert.match(headerSrc, /h-10 w-10/, "Mobile hamburger/notification controls must be touch-sized");
  assert.match(headerSrc, /Active facility mobile/, "Facility switcher must remain accessible on mobile viewports");

  const cssSrc = readRel("src/index.css");
  assert.match(cssSrc, /overflow-x:\s*hidden/, "Document body must guard against accidental horizontal overflow");
});

test("SVG chart components clamp plot bounds and wrap legends/ticks safely on narrow screens", () => {
  for (const rel of [
    "src/dashboard/components/TrendChart.jsx",
    "src/dashboard/components/ClusterScatter.jsx",
    "src/dashboard/components/AnomalyTimeline.jsx",
  ]) {
    const src = readRel(rel);
    assert.match(src, /overflow-hidden/, `${rel} must contain SVG geometry inside card bounds`);
    assert.doesNotMatch(src, /svg[^>]*overflow-visible/, `${rel} must not use unclipped overflow-visible SVGs`);
    assert.match(src, /flex-wrap/, `${rel} must allow tick/legend wrapping on mobile`);
  }
});

test("Tooltips, Steppers, ScenarioSimulator, Action Queue, and Chatbot enforce responsive ergonomics", () => {
  const tooltipSrc = readRel("src/dashboard/components/Tooltip.jsx");
  assert.match(tooltipSrc, /calc\(100vw-2\.5rem\)/, "Tooltip width must clamp inside mobile viewport");
  assert.match(tooltipSrc, /touchstart/, "Tooltip must support tap dismissal/toggle on touch screens");

  const stepperSrc = readRel("src/dashboard/components/StepperControl.jsx");
  assert.match(stepperSrc, /min-h-\[42px\]/, "StepperControl must provide >=42px touch height on mobile");
  assert.match(stepperSrc, /h-8 w-8 sm:h-7 sm:w-7/, "Stepper +/- buttons must scale cleanly for touch");

  const simSrc = readRel("src/dashboard/pages/ScenarioSimulator.jsx");
  assert.match(simSrc, /flex flex-col gap-1\.5 py-3 sm:grid/, "Scenario comparison rows must reorganize into stacked mobile layout");
  assert.match(simSrc, /hidden sm:grid/, "Desktop table header must collapse when CompareRow stacks on mobile");
  assert.match(simSrc, /grid-cols-1 gap-3 sm:grid-cols-2 sm:gap-4 lg:grid-cols-4/, "Scenario input controls must stack cleanly on 360px/390px viewports");

  const orchSrc = readRel("src/dashboard/pages/EDCommandOrchestrator.jsx");
  assert.match(orchSrc, /lg:max-h-\[520px\] lg:overflow-y-auto/, "Action Queue scroll container must not trap mobile document scroll");
  assert.match(orchSrc, /min-h-\[38px\]/, "Action buttons must have adequate mobile touch height");

  const chatSrc = readRel("src/dashboard/pages/AIAssistant.jsx");
  assert.match(chatSrc, /h-\[54svh\]/, "Chatbot message pane must adapt to mobile viewport height");
  assert.match(chatSrc, /min-h-\[44px\]/, "Chatbot suggested topics must satisfy 44px touch target");
});

test("Data tables expose horizontal scroll containers cleanly across Monitoring, Reports, and Governance", () => {
  for (const rel of [
    "src/dashboard/pages/ModelMonitoring.jsx",
    "src/dashboard/pages/Reports.jsx",
    "src/dashboard/pages/AccessGovernance.jsx",
  ]) {
    const src = readRel(rel);
    assert.match(src, /overflow-x-auto/, `${rel} table must wrap inside overflow-x-auto container`);
    assert.match(src, /min-w-\[\d+px\]/, `${rel} table must preserve readable column widths during horizontal scroll`);
  }
});

test("Supporting operational factor grids avoid ragged borders and squeeze on small viewports", () => {
  for (const rel of [
    "src/dashboard/pages/Overview.jsx",
    "src/dashboard/pages/PatientForecast.jsx",
    "src/dashboard/pages/CrowdingRisk.jsx",
    "src/dashboard/pages/WaitingTime.jsx",
    "src/dashboard/pages/FlowPatterns.jsx",
    "src/dashboard/pages/SurgeDetection.jsx",
  ]) {
    const src = readRel(rel);
    assert.doesNotMatch(src, /border-r border-border pr-4 last:border-r-0/, `${rel} should use responsive card tiles rather than fragile column right-borders`);
  }
});
