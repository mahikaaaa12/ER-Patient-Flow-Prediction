# ERFlow Frontend Responsive Testing Report

**Date:** 2026-12-10  
**Scope:** Application shell, navigation drawer, headers, overlays, charts, tables, prediction modules, Scenario Simulator, Operations Command Center / Action Queue, and Operations Assistant (`AIAssistant`) across desktop, laptop, tablet, and mobile viewports.

---

## 1. Breakpoint Strategy (Tailwind CSS v4)

ERFlow uses standard responsive utility breakpoints across the unified React frontend (`src/`):
- **Base (`< 640px`, tested at `360×800` and `390×844`)**: Single-column card stacking, mobile header drawer (`40×40px` hamburger toggle), full-width facility selector strip, stacked scenario comparison rows, document-flow Action Queue cards, and `54svh` responsive chat scroll height so the message composer stays above the fold.
- **`sm` (`≥ 640px`, tested at `768×1024`)**: 2-column grids for metrics, prediction factors, horizon interval cards, tabular desktop/tablet Scenario comparison rows, and compact inline header facility switcher.
- **`md` / `lg` (`≥ 768px` / `≥ 1024px`, tested at `1024×768` and `1280×800`)**: Collapsible left `DesktopSidebar` (`w-60` expanded / `w-[72px]` collapsed) with independent `overflow-y-auto`, 3-column metrics, and bounded `lg:max-h-[520px]` Action Queue pane alongside prioritized recommendations.
- **`xl` (`≥ 1280px` / `1440×900`)**: High-density 5-column KPI and model-registry rows preserved up to `max-w-[1400px]` centered container.

---

## 2. Layout Defects Identified & Fixed

| Area | Original Defect | Fix Implemented | File(s) |
| :--- | :--- | :--- | :--- |
| **Sidebars (`DesktopSidebar`, `MobileSidebar`)** | Missing `overflow-y-auto` on fixed/sticky height `<aside>` clipped nav items on `768px`/`800px` heights; `28×28px` mobile close button (`h-7 w-7`) below touch minimum. | Added `overflow-y-auto`, enlarged close button to `40×40px` (`h-10 w-10`), increased mobile nav target height (`min-h-[42px]`). | [Sidebar.jsx](file:///d:/Downloads/erflow_project/src/dashboard/Sidebar.jsx) |
| **Header & Facility Switcher** | Mobile hamburger (`32×32px`) small for touch; facility switcher `hidden sm:flex` hid multi-facility switching completely on `< 640px` mobile. | Enlarged mobile controls (`h-10 w-10`), added `flex-wrap` + full-width mobile facility dropdown strip (`sm:hidden`). | [Header.jsx](file:///d:/Downloads/erflow_project/src/dashboard/Header.jsx) |
| **Tooltips** | Fixed `-translate-x-1/2 left-1/2` positioning clipped outside narrow viewports and relied solely on hover. | Clamped width to `w-[min(17rem,calc(100vw-2.5rem))]`, right-aligned on narrow mobile screens, and added tap/outside-touch toggle support. | [Tooltip.jsx](file:///d:/Downloads/erflow_project/src/dashboard/components/Tooltip.jsx) |
| **Stepper Controls** | `24×24px` (`h-6 w-6`) `-`/`+` buttons inside `32px` track were difficult to tap accurately on phones/tablets. | Enlarged touch controls to `h-8 w-8` (`min-h-[42px]` row) below `sm`, keeping compact `h-7 w-7` desktop sizing. | [StepperControl.jsx](file:///d:/Downloads/erflow_project/src/dashboard/components/StepperControl.jsx) |
| **SVG Charts** | `overflow-visible` SVGs and unwrapped x-axis/legend rows risked extending past card edges on `360px` screens. | Clipped plot geometry safely (`overflow-hidden`), constrained wrappers with `min-w-0 w-full`, and wrapped ticks/legends cleanly (`flex-wrap`). | [TrendChart.jsx](file:///d:/Downloads/erflow_project/src/dashboard/components/TrendChart.jsx), [ClusterScatter.jsx](file:///d:/Downloads/erflow_project/src/dashboard/components/ClusterScatter.jsx), [AnomalyTimeline.jsx](file:///d:/Downloads/erflow_project/src/dashboard/components/AnomalyTimeline.jsx) |
| **KPI & Factor Grids** | 5-item `grid-cols-2` / `border-r` columns produced orphan half-width grid cells and floating vertical dividers on mobile & tablet. | Converted supporting factor strips and Overview operations tiles into clean responsive card tiles (`grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-5/6`). | [Overview.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/Overview.jsx), [PatientForecast.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/PatientForecast.jsx), [CrowdingRisk.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/CrowdingRisk.jsx), [WaitingTime.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/WaitingTime.jsx), [FlowPatterns.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/FlowPatterns.jsx), [SurgeDetection.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/SurgeDetection.jsx) |
| **Scenario Simulator** | Rigid 4-column `CompareRow` (`grid-cols-[1fr_auto_auto_auto]`) cramped labels on narrow screens; 2-column stepper grid squeezed inputs at `360px`. | Reorganized `CompareRow` to stack clearly with inline `Base:` / `Scenario:` labels on `< 640px`, hid redundant desktop column headers on mobile, and switched inputs to `grid-cols-1 sm:grid-cols-2 lg:grid-cols-4`. | [ScenarioSimulator.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/ScenarioSimulator.jsx) |
| **Action Queue** | Nested `max-h-[420px] overflow-y-auto` trapped vertical touch scrolling on mobile; footer action buttons packed tightly. | Scoped fixed inner scrolling to `lg:max-h-[520px] lg:overflow-y-auto`, stacked summary counts (`grid-cols-1 sm:grid-cols-3`), and increased footer/filter button touch height (`min-h-[38px]` / `min-h-[36px]`). | [EDCommandOrchestrator.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/EDCommandOrchestrator.jsx) |
| **Operations Assistant (Chatbot)** | Fixed `h-[560px]` message pane pushed the input composer below fold on mobile screens (`800px` height); cramped 3-col ER strip. | Switched message viewport height to `h-[54svh] min-h-[300px] max-h-[560px] lg:h-[560px]`, enlarged send button (`h-11 w-11`) & topic prompts (`min-h-[44px]`), and responsive status grid (`grid-cols-1 sm:grid-cols-3`). | [AIAssistant.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/AIAssistant.jsx) |
| **Data Tables** | Wide multi-column tables compressed below readable column widths inside mobile containers. | Wrapped Monitoring, Reports, and Access Governance tables with bounded `min-w-[580px..680px]` inside `-mx-2 overflow-x-auto px-2` horizontal scroll containers. | [ModelMonitoring.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/ModelMonitoring.jsx), [Reports.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/Reports.jsx), [AccessGovernance.jsx](file:///d:/Downloads/erflow_project/src/dashboard/pages/AccessGovernance.jsx) |

---

## 3. Multi-Viewport Automated Verification Results

Executed headless Chromium (Puppeteer) against the production Vite preview build (`dist/`) across all **15 routes** (`/`, `/login`, `/register`, and all 12 `/dashboard/*` views with mocked API & CORS preflight responses) at all **6 target viewports** (`90` route-viewport checks + mobile drawer & authenticated DOM checks):

| Viewport | Dimensions | Routes Checked | Max Horizontal Overflow (`px`) | Runtime Page Errors |
| :--- | :--- | :---: | :---: | :---: |
| Desktop | `1440 × 900` | 15 | `0` | `0` |
| Laptop | `1280 × 800` | 15 | `0` | `0` |
| Tablet Landscape | `1024 × 768` | 15 | `0` | `0` |
| Tablet Portrait | `768 × 1024` | 15 | `0` | `0` |
| Mobile (iPhone-class) | `390 × 844` | 15 | `0` | `0` |
| Compact Mobile | `360 × 800` | 15 + 12 hydrated `/dashboard/*` | `0` | `0` |

### Mobile Drawer & Touch Verification (`360 × 800`, `/dashboard`)
- Hamburger button rendered and measured at **`40×40px`**.
- Clicking `Open menu` opened `MobileSidebar` (`aria-hidden="false"`), with close control measured at **`40×40px`**.
- All 12 hydrated `/dashboard/*` pages reported `scrollWidth === 360 === innerWidth` (`0px` horizontal overflow).

---

## 4. Test Suite, Linter & Build Summary
- **Unit & Responsive Regression Tests (`npm test`)**: `89 passed, 0 failed` across `27` suites (including [responsive_design.test.js](file:///d:/Downloads/erflow_project/tests/responsive_design.test.js)).
- **Linter (`npm run lint`)**: `oxlint` passed with `0 errors` (`132` pre-existing warnings).
- **Production Build (`npm run build`)**: `vite build` completed cleanly in `1.67s`.
