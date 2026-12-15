import { useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Cpu,
  Database,
  FileCheck,
  Lock,
  RefreshCw,
  ShieldAlert,
  Server,
  Zap,
} from "lucide-react";
import PageHeader from "../components/PageHeader";
import ModelBadge from "../components/ModelBadge";
import ModelStatus from "../components/ModelStatus";
import ModelInfoPanel from "../components/ModelInfoPanel";
import StatusBadge from "../components/StatusBadge";
import MetricCard from "../components/MetricCard";
import { ErrorState, LoadingState } from "../components/OperationalStates";
import { erflowApi } from "../../services/api";
import { isAbortError } from "../../services/apiError";
import { useAuth } from "../../context/AuthContext";
import { useMode } from "../../context/ModeContext";
import { useModelMetadata } from "../../context/ModelMetadataContext";
import { MODEL_HEALTH_STATUS, resolveAuthoritativeModelHealth } from "../utils/modelStatus";

export default function ModelMonitoring() {
  const { isAuthenticated, status: authStatus, hasAnyPermission } = useAuth();
  const { isRealMode, isDemoMode } = useMode();
  const { getModelInfo, canViewDetailedMonitoring } = useModelMetadata();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const controllerRef = useRef(null);
  const activeModeRef = useRef(isRealMode);
  activeModeRef.current = isRealMode;

  const hasMonitoringAccess =
    isDemoMode ||
    (isAuthenticated &&
      (canViewDetailedMonitoring || hasAnyPermission(["monitoring:view", "monitoring:admin_view"])));

  async function fetchReport() {
    if (controllerRef.current) {
      controllerRef.current.abort();
    }
    const dispatchedMode = isRealMode;
    if (dispatchedMode && (!isAuthenticated || !hasMonitoringAccess)) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    controllerRef.current = controller;

    setLoading(true);
    setError(null);
    try {
      if (dispatchedMode) {
        const res = await erflowApi.getMonitoringReport({ signal: controller.signal });
        if (!controller.signal.aborted && activeModeRef.current === true) {
          setData(res);
        }
      } else {
        // Synthetic Demo Telemetry Data
        setData({
          models: {
            waiting_time_model: {
              model_name: "Supervised XGBoost Regressor",
              status: "online",
              last_latency_ms: 24.2,
              avg_latency_ms: 22.8,
              inference_count: 58,
              error_count: 0,
              validation_failures: 1,
              last_inference_timestamp: new Date().toISOString(),
              drift_info: { drift_status: "Normal", message: "Input features within baseline bounds." },
            },
            crowding_model: {
              model_name: "Supervised XGBoost Classifier",
              status: "online",
              last_latency_ms: 18.5,
              avg_latency_ms: 19.1,
              inference_count: 52,
              error_count: 0,
              validation_failures: 0,
              last_inference_timestamp: new Date().toISOString(),
              drift_info: { drift_status: "Normal", message: "Input features within baseline bounds." },
            },
            high_demand_model: {
              model_name: "Hybrid K-Means and Statistical Surge Detector",
              status: "online",
              last_latency_ms: 12.0,
              avg_latency_ms: 13.4,
              inference_count: 45,
              error_count: 0,
              validation_failures: 0,
              last_inference_timestamp: new Date().toISOString(),
              drift_info: { drift_status: "Normal", message: "Input features within baseline bounds." },
            },
            flow_pattern_model: {
              model_name: "Unsupervised K-Means + PCA",
              status: "online",
              last_latency_ms: 15.3,
              avg_latency_ms: 16.0,
              inference_count: 48,
              error_count: 0,
              validation_failures: 0,
              last_inference_timestamp: new Date().toISOString(),
              drift_info: { drift_status: "Monitoring baseline unavailable", message: "Insufficient inference history (<5 samples)." },
            },
            patient_volume_model: {
              model_name: "Statistical Direct Ridge Forecaster",
              status: "online",
              last_latency_ms: 45.1,
              avg_latency_ms: 48.6,
              inference_count: 36,
              error_count: 0,
              validation_failures: 0,
              last_inference_timestamp: new Date().toISOString(),
              drift_info: { drift_status: "Normal", message: "Input features within baseline bounds." },
            },
          },
          alerts: [],
        });
      }
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted || activeModeRef.current !== dispatchedMode) {
        return;
      }
      console.warn("Monitoring telemetry fetch failed:", err?.message);
      setData(null);
      setError(err);
    } finally {
      if (!controller.signal.aborted && activeModeRef.current === dispatchedMode) {
        setLoading(false);
      }
    }
  }

  useEffect(() => {
    if (isRealMode && authStatus === "loading") return undefined;
    fetchReport();
    if (isRealMode && (!isAuthenticated || !hasMonitoringAccess)) {
      return undefined;
    }
    const interval = setInterval(fetchReport, 5000);
    return () => {
      clearInterval(interval);
      if (controllerRef.current) {
        controllerRef.current.abort();
      }
    };
  }, [isRealMode, isAuthenticated, authStatus, hasMonitoringAccess]);

  const isForbiddenError =
    Boolean(error) && (error?.status === 403 || error?.isPermissionError || error?.code === "FORBIDDEN");
  const isRbacRestricted = isRealMode && ((!hasMonitoringAccess && authStatus !== "loading") || isForbiddenError);
  const showTelemetryContent = isDemoMode || (!isRbacRestricted && !error && Boolean(data));

  const models = data?.models ? Object.values(data.models) : [];
  const alerts = data?.alerts || [];

  const availableCount = models.filter((m) =>
    resolveAuthoritativeModelHealth({
      backendHealthStatus: m.health_status,
      manifestVerified: m.manifest_verified,
      sha256Verified: m.sha256_verified,
      validationStatus: m.validation_status,
      isDemoMode,
    }) === MODEL_HEALTH_STATUS.AVAILABLE
  ).length;
  const avgLatency = models.length > 0
    ? Math.round(models.reduce((acc, m) => acc + (m.avg_latency_ms || m.last_latency_ms || 0), 0) / models.length)
    : 0;
  const totalCalls = models.reduce((acc, m) => acc + (m.inference_count || 0), 0);
  const totalErrors = models.reduce((acc, m) => acc + (m.error_count || 0), 0);

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        section="SYSTEM HEALTH"
        title="Model Health & Telemetry"
        subtitle="Real-time inference telemetry, latency performance, error tracking, and input drift monitoring."
        action={
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={fetchReport}
              className="flex items-center gap-1.5 rounded-md border border-border bg-surface px-3 py-2 text-[12.5px] font-semibold text-navy hover:bg-bg"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /> Refresh
            </button>
            <ModelBadge model="Telemetry Layer v1.0" />
          </div>
        }
      />

      {isRbacRestricted ? (
        <div
          role="alert"
          data-testid="monitoring-rbac-restricted"
          className="rounded-xl border border-amber/40 bg-amber-tint/70 p-5 shadow-soft text-navy"
        >
          <div className="flex items-start gap-3">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-amber/40 bg-surface text-amber-dark">
              <Lock className="h-4.5 w-4.5" aria-hidden="true" />
            </span>
            <div>
              <h2 className="text-[15px] font-bold text-navy">Detailed Model Telemetry Access Restricted</h2>
              <p className="mt-1 text-[13px] text-navy-muted leading-relaxed">
                Live inference telemetry, drift diagnostics, and performance monitoring require{" "}
                <code className="rounded bg-white/80 px-1.5 py-0.5 font-mono text-[11.5px]">monitoring:view</code>{" "}
                or{" "}
                <code className="rounded bg-white/80 px-1.5 py-0.5 font-mono text-[11.5px]">monitoring:admin_view</code>{" "}
                authorization (e.g., DATA_ANALYST, ER_MANAGER, HOSPITAL_ADMIN, or SUPER_ADMIN).
              </p>
            </div>
          </div>
        </div>
      ) : isRealMode && loading && !data ? (
        <LoadingState message="Loading live model telemetry and drift diagnostics..." showSkeleton />
      ) : isRealMode && error ? (
        <ErrorState
          error={error}
          serviceLabel="Model monitoring & telemetry"
          onRetry={fetchReport}
        />
      ) : showTelemetryContent ? (
        <>
          {/* SUMMARY METRICS PILLARS */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <MetricCard
              label="Authoritative Model Health"
              value={isDemoMode ? "DEMO Simulation" : `${availableCount} / ${models.length || 5} Available`}
              unit={
                isDemoMode
                  ? "Production ML health requires REAL mode"
                  : availableCount === 5
                  ? "Manifest verified & serving"
                  : "Check degraded / unavailable models"
              }
              icon={Server}
              tone={isDemoMode ? "amber" : availableCount === 5 ? "teal" : "amber"}
            />
            <MetricCard
              label="Average Latency"
              value={`${avgLatency} ms`}
              unit="Model execution time"
              icon={Zap}
              tone="blue"
            />
            <MetricCard
              label="Total Inferences"
              value={totalCalls.toLocaleString()}
              unit="Across all endpoints"
              icon={Activity}
              tone="teal"
            />
            <MetricCard
              label="Inference Errors"
              value={totalErrors.toString()}
              unit={totalErrors === 0 ? "0.0% Error rate" : "Failures logged"}
              icon={ShieldAlert}
              tone={totalErrors === 0 ? "teal" : "red"}
            />
          </div>

          {/* SYSTEM ALERTS BANNER */}
          {alerts.length > 0 ? (
            <div className="rounded-lg border border-amber/40 bg-amber-tint p-4 sm:p-5">
              <div className="flex items-center gap-2 mb-3">
                <AlertTriangle className="h-5 w-5 text-amber-dark" />
                <h3 className="text-[14px] font-bold text-amber-dark uppercase">Active Operational System Alerts</h3>
              </div>
              <div className="flex flex-col gap-2">
                {alerts.map((alert, idx) => (
                  <div key={idx} className="flex items-center justify-between rounded-md bg-surface px-4 py-2.5 text-[13px] border border-border">
                    <span className="font-semibold text-navy">{alert.model}: {alert.message}</span>
                    <StatusBadge label={alert.severity.toUpperCase()} tone={alert.severity === "critical" ? "red" : "amber"} />
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-2 rounded-md border border-teal/30 bg-teal-tint px-4 py-3 text-[13px] text-teal font-semibold">
              <CheckCircle2 className="h-4 w-4" />
              <span>All {models.length || 5} ML prediction models are operating cleanly within normal performance parameters.</span>
            </div>
          )}

          {/* DETAILED MODEL TELEMETRY TABLE */}
          <div className="rounded-lg border border-border bg-surface p-5 sm:p-6 shadow-soft">
            <div className="flex items-center justify-between border-b border-border pb-4 mb-4">
              <div>
                <span className="text-[11.5px] font-bold tracking-wider text-navy-soft uppercase">
                  Registered ML Artifact Telemetry
                </span>
                <h2 className="text-xl font-bold tracking-tight text-navy">Model Operational Health</h2>
              </div>
            </div>

            <div className="-mx-2 overflow-x-auto px-2">
              <table className="min-w-[680px] w-full text-left border-collapse text-[13px]">
                <thead>
                  <tr className="border-b border-border text-navy-soft text-[11.5px] font-bold uppercase tracking-wider">
                    <th className="py-3 px-3">Model Name</th>
                    <th className="py-3 px-3">Status</th>
                    <th className="py-3 px-3">Latency</th>
                    <th className="py-3 px-3">Inferences</th>
                    <th className="py-3 px-3">Errors</th>
                    <th className="py-3 px-3">Drift Monitor</th>
                    <th className="py-3 px-3">Last Execution</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {models.map((m, idx) => {
                    const info = getModelInfo(m.model_key, { predictionPayload: m });
                    const effectiveHealth = isRealMode
                      ? m.health_status || info.healthStatus
                      : MODEL_HEALTH_STATUS.UNKNOWN;
                    const driftText = m.drift_info?.drift_status || "Monitoring baseline unavailable";
                    const hasDrift = m.drift_info?.has_drift;
                    return (
                      <tr key={idx} className="hover:bg-bg/50 transition-colors">
                        <td className="py-3.5 px-3">
                          <p className="font-bold text-navy">{m.model_name}</p>
                          <p className="font-mono text-[11px] text-navy-muted">
                            {m.model_key} • {m.model_version || m.version ? `v${String(m.model_version || m.version).replace(/^v/i, "")}` : "Version unknown"}
                          </p>
                          {m.validation_status && (
                            <p className="text-[10.5px] text-navy-soft mt-0.5">{m.validation_status}</p>
                          )}
                        </td>
                        <td className="py-3.5 px-3">
                          <ModelStatus
                            healthStatus={effectiveHealth}
                            modelVersion={m.model_version || m.version}
                            versionMismatch={info.versionMismatch}
                            isDemoMode={isDemoMode}
                          />
                        </td>
                        <td className="py-3.5 px-3 font-mono font-bold text-navy">
                          {m.last_latency_ms ? `${m.last_latency_ms} ms` : "—"}
                        </td>
                        <td className="py-3.5 px-3 font-mono text-navy font-semibold">
                          {m.inference_count || 0}
                        </td>
                        <td className="py-3.5 px-3 font-mono font-semibold">
                          <span className={m.error_count > 0 ? "text-red font-bold" : "text-navy-muted"}>
                            {m.error_count || 0}
                          </span>
                        </td>
                        <td className="py-3.5 px-3">
                          <span
                            className={`text-[12px] font-semibold ${
                              hasDrift ? "text-amber-dark" : driftText === "Normal" ? "text-teal" : "text-navy-muted"
                            }`}
                          >
                            {driftText}
                          </span>
                        </td>
                        <td className="py-3.5 px-3 font-mono text-[11.5px] text-navy-soft">
                          {m.last_inference_timestamp
                            ? new Date(m.last_inference_timestamp).toLocaleTimeString()
                            : "No recent calls"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </>
      ) : null}

      {/* MANIFEST & PROVENANCE INSPECTOR */}
      <div className="flex flex-col gap-3">
        <div className="flex items-center gap-2">
          <FileCheck className="h-4 w-4 text-blue" />
          <h3 className="text-[13px] font-bold uppercase tracking-wider text-navy">
            Model Artifact Manifest & Evaluation Traceability
          </h3>
        </div>
        {["patient_volume_model", "waiting_time_model", "crowding_model", "flow_pattern_model", "high_demand_model"].map((mKey) => (
          <ModelInfoPanel
            key={mKey}
            modelKey={mKey}
            predictionPayload={data?.models?.[mKey] || null}
          />
        ))}
      </div>
    </div>
  );
}
