import { Routes, Route, useLocation } from "react-router-dom";
import LandingPage from "./pages/LandingPage";
import DashboardLayout from "./dashboard/DashboardLayout";
import Overview from "./dashboard/pages/Overview";
import PatientForecast from "./dashboard/pages/PatientForecast";
import WaitingTime from "./dashboard/pages/WaitingTime";
import CrowdingRisk from "./dashboard/pages/CrowdingRisk";
import FlowPatterns from "./dashboard/pages/FlowPatterns";
import SurgeDetection from "./dashboard/pages/SurgeDetection";
import ScenarioSimulator from "./dashboard/pages/ScenarioSimulator";
import ModelMonitoring from "./dashboard/pages/ModelMonitoring";
import AIAssistant from "./dashboard/pages/AIAssistant";
import Reports from "./dashboard/pages/Reports";
import NotFound from "./pages/NotFound";
import ErrorBoundary from "./dashboard/components/ErrorBoundary";
import ProtectedRoute from "./components/ProtectedRoute";
import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";
import { AuthProvider } from "./context/AuthContext";
import { ModeProvider } from "./context/ModeContext";
import { ModelMetadataProvider } from "./context/ModelMetadataContext";
import { ERProvider } from "./context/ERContext";

import EDCommandOrchestrator from "./dashboard/pages/EDCommandOrchestrator";
import AccessGovernance from "./dashboard/pages/AccessGovernance";
import UserManagement from "./dashboard/pages/UserManagement";

function AppContent() {
  const location = useLocation();
  const resetKey = location.pathname;

  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />

      <Route
        path="/dashboard"
        element={
          <ProtectedRoute>
            <DashboardLayout />
          </ProtectedRoute>
        }
      >
        <Route
          index
          element={
            <ProtectedRoute requiredPermission="dashboard:view">
              <ErrorBoundary resetKey={resetKey}><Overview /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="orchestrator"
          element={
            <ProtectedRoute requiredPermission="action_queue:view">
              <ErrorBoundary resetKey={resetKey}><EDCommandOrchestrator /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="forecast"
          element={
            <ProtectedRoute requiredPermission="forecast:view">
              <ErrorBoundary resetKey={resetKey}><PatientForecast /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="waiting-time"
          element={
            <ProtectedRoute requiredPermission="predictions:read">
              <ErrorBoundary resetKey={resetKey}><WaitingTime /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="crowding-risk"
          element={
            <ProtectedRoute requiredPermission="predictions:read">
              <ErrorBoundary resetKey={resetKey}><CrowdingRisk /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="flow-patterns"
          element={
            <ProtectedRoute requiredPermission="flow_patterns:view">
              <ErrorBoundary resetKey={resetKey}><FlowPatterns /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="surge-detection"
          element={
            <ProtectedRoute requiredPermission="surge:view">
              <ErrorBoundary resetKey={resetKey}><SurgeDetection /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="scenario-simulator"
          element={
            <ProtectedRoute requiredPermission="simulator:use">
              <ErrorBoundary resetKey={resetKey}><ScenarioSimulator /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="monitoring"
          element={
            <ProtectedRoute requiredAnyPermissions={["monitoring:view", "monitoring:admin_view"]}>
              <ErrorBoundary resetKey={resetKey}><ModelMonitoring /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="reports"
          element={
            <ProtectedRoute requiredPermission="reports:view">
              <ErrorBoundary resetKey={resetKey}><Reports /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="ai-assistant"
          element={
            <ProtectedRoute requiredPermission="chatbot:access">
              <ErrorBoundary resetKey={resetKey}><AIAssistant /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="users"
          element={
            <ProtectedRoute requiredPermission="users:manage">
              <ErrorBoundary resetKey={resetKey}><UserManagement /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
        <Route
          path="admin"
          element={
            <ProtectedRoute requiredAnyPermissions={["facilities:configure", "system_settings:manage", "monitoring:admin_view", "users:manage"]}>
              <ErrorBoundary resetKey={resetKey}><AccessGovernance /></ErrorBoundary>
            </ProtectedRoute>
          }
        />
      </Route>

      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}

function App() {
  return (
    <AuthProvider>
      <ModeProvider>
        <ModelMetadataProvider>
          <ERProvider>
            <AppContent />
          </ERProvider>
        </ModelMetadataProvider>
      </ModeProvider>
    </AuthProvider>
  );
}

export default App;
