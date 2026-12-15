import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Download,
  FileText,
  Printer,
  ShieldCheck,
  TrendingUp,
  Users,
} from "lucide-react";
import PageHeader from "../components/PageHeader";
import MetricCard from "../components/MetricCard";
import ModelBadge from "../components/ModelBadge";
import StatusBadge from "../components/StatusBadge";
import CentralContextBanner from "../components/CentralContextBanner";
import { ErrorState, LoadingState } from "../components/OperationalStates";
import { erflowApi } from "../../services/api";
import { isAbortError } from "../../services/apiError";
import { useAuth } from "../../context/AuthContext";
import { useMode } from "../../context/ModeContext";
import { useERContext } from "../../context/ERContext";

const SHIFT_OPTIONS = [
  { id: "current", label: "Current Shift (Active)" },
  { id: "morning", label: "Morning Shift (07:00 - 15:00)" },
  { id: "evening", label: "Evening Shift (15:00 - 23:00)" },
  { id: "night", label: "Night Shift (23:00 - 07:00)" },
];

function isTimestampInShift(ts, shiftId) {
  if (shiftId === "current") return true;
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return false;
  const hr = d.getHours();
  if (shiftId === "morning") return hr >= 7 && hr < 15;
  if (shiftId === "evening") return hr >= 15 && hr < 23;
  if (shiftId === "night") return hr >= 23 || hr < 7;
  return true;
}

export default function Reports() {
  const { isAuthenticated } = useAuth();
  const { isRealMode, isDemoMode } = useMode();
  const { operationalState, predictions } = useERContext();
  const [selectedShift, setSelectedShift] = useState("current");
  const [exporting, setExporting] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState(null);
  const [arrivalObservations, setArrivalObservations] = useState([]);
  const [arrivalCoverage, setArrivalCoverage] = useState(null);
  const historyControllerRef = useRef(null);

  const loadArrivalBaseline = async () => {
    if (!isRealMode || !isAuthenticated) {
      setArrivalObservations([]);
      setArrivalCoverage(null);
      setHistoryError(null);
      setHistoryLoading(false);
      return;
    }

    if (historyControllerRef.current) {
      historyControllerRef.current.abort();
    }
    const controller = new AbortController();
    historyControllerRef.current = controller;
    setHistoryLoading(true);
    setHistoryError(null);

    try {
      const res = await erflowApi.getArrivalHistory({ limit: 336 }, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setArrivalObservations(Array.isArray(res?.observations) ? res.observations : []);
      setArrivalCoverage(res?.coverage || null);
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) return;
      setHistoryError(err);
      setArrivalObservations([]);
      setArrivalCoverage(null);
    } finally {
      if (!controller.signal.aborted) {
        setHistoryLoading(false);
      }
    }
  };

  useEffect(() => {
    loadArrivalBaseline();
    return () => {
      if (historyControllerRef.current) {
        historyControllerRef.current.abort();
      }
    };
  }, [isRealMode, isAuthenticated]);

  const arrivalBaselineStats = useMemo(() => {
    if (isDemoMode) {
      return { status: "demo", baseline: null, variance: null, count: 0 };
    }
    if (historyLoading) {
      return { status: "loading", baseline: null, variance: null, count: 0 };
    }
    if (historyError) {
      return { status: "error", baseline: null, variance: null, count: 0 };
    }
    const filtered = arrivalObservations
      .filter((obs) => isTimestampInShift(obs?.timestamp, selectedShift) && Number.isFinite(Number(obs?.arrival_rate)))
      .map((obs) => Number(obs.arrival_rate));

    if (filtered.length === 0) {
      return { status: "uncollected", baseline: null, variance: null, count: 0 };
    }
    const avg = filtered.reduce((acc, v) => acc + v, 0) / filtered.length;
    const currentVal = Number(operationalState?.arrival_rate);
    const pctDiff =
      Number.isFinite(currentVal) && avg > 0
        ? ((currentVal - avg) / avg) * 100
        : null;
    return {
      status: "available",
      baseline: Number(avg.toFixed(1)),
      variance: pctDiff != null ? `${pctDiff >= 0 ? "+" : ""}${pctDiff.toFixed(1)}%` : "--",
      count: filtered.length,
    };
  }, [isDemoMode, historyLoading, historyError, arrivalObservations, selectedShift, operationalState?.arrival_rate]);

  const uncollectedLabel = isRealMode
    ? historyError
      ? "Service unavailable"
      : "Not yet collected"
    : "Demo snapshot only";

  const timestamp = new Date().toLocaleString("en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });

  const handlePrint = () => {
    window.print();
  };

  const handleExportCSV = () => {
    setExporting(true);
    setTimeout(() => {
      const arrivalBaselineCsv =
        arrivalBaselineStats.status === "available"
          ? `${arrivalBaselineStats.baseline} pts/hr (${arrivalBaselineStats.count} hrs)`
          : uncollectedLabel;
      const arrivalNoteCsv =
        arrivalBaselineStats.status === "available"
          ? `PostgreSQL arrival history (${arrivalBaselineStats.variance})`
          : "Snapshot only";
      const csvContent =
        "data:text/csv;charset=utf-8," +
        "Metric,Current Snapshot,Historical Baseline,Assessment\n" +
        `Occupancy,${operationalState.occupancy_percent}%,${uncollectedLabel},Snapshot only\n` +
        `Patients Waiting,${operationalState.patients_waiting},${uncollectedLabel},Snapshot only\n` +
        `Arrival Rate,${operationalState.arrival_rate} pts/hr,${arrivalBaselineCsv},${arrivalNoteCsv}\n` +
        `Available Beds,${operationalState.available_beds},${uncollectedLabel},Snapshot only\n` +
        `Expected Wait Time,${
          predictions?.waiting_time?.waiting_time_minutes != null
            ? `${Math.round(predictions.waiting_time.waiting_time_minutes)} min`
            : "Unavailable"
        },${uncollectedLabel},Model output\n`;
      const encodedUri = encodeURI(csvContent);
      const link = document.createElement("a");
      link.setAttribute("href", encodedUri);
      link.setAttribute("download", `ER_Operational_Report_${Date.now()}.csv`);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setExporting(false);
    }, 500);
  };

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        section="TELEMETRY & REPORTS"
        title="Shift & Operational Reports"
        subtitle="Current operational snapshot and available model outputs. Historical shift data requires a connected telemetry source."
        action={
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handlePrint}
              className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-3 py-1.5 text-[12.5px] font-semibold text-navy hover:bg-bg transition-colors"
            >
              <Printer className="h-3.5 w-3.5" /> Print
            </button>
            <button
              type="button"
              onClick={handleExportCSV}
              disabled={exporting}
              className="inline-flex items-center gap-1.5 rounded-md bg-blue px-3.5 py-1.5 text-[12.5px] font-semibold text-white hover:bg-blue-dark transition-colors disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" /> {exporting ? "Exporting..." : "Export CSV"}
            </button>
          </div>
        }
      />

      <CentralContextBanner moduleName="Operational Shift Reports" />

      {/* SHIFT SELECTOR CONTROLS */}
      <div className="rounded-lg border border-border bg-surface p-4 shadow-soft">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between border-b border-border pb-3">
          <div>
            <h3 className="text-[14.5px] font-bold text-navy">Select Shift Window</h3>
            <p className="text-[12px] text-navy-soft">
              Report generated at: <span className="font-mono font-bold text-navy">{timestamp}</span>
            </p>
            {selectedShift !== "current" && (
              <p className="mt-1 text-[12px] text-amber-dark">
                {arrivalBaselineStats.status === "available"
                  ? `Showing persisted arrival history filtered for the ${selectedShift} window (${arrivalBaselineStats.count} hourly records). Other telemetry metrics reflect the active operational snapshot only.`
                  : `Historical ${selectedShift} shift baseline data is not yet collected for this window; snapshot fields reflect the current operator state.`}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {SHIFT_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setSelectedShift(opt.id)}
                className={`rounded-md border px-3 py-1.5 text-[12.5px] font-semibold transition-all ${
                  selectedShift === opt.id
                    ? "border-blue bg-blue-tint text-blue shadow-soft"
                    : "border-border bg-bg text-navy-soft hover:bg-surface"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* SHIFT SUMMARY METRICS PILLARS */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <MetricCard
          label="Current Arrival Rate"
          value={`${operationalState.arrival_rate} /hr`}
          unit="operator snapshot"
          tone="blue"
        />
        <MetricCard
          label="Avg Wait Time"
          value={
            predictions?.waiting_time?.waiting_time_minutes != null
              ? `${Math.round(predictions.waiting_time.waiting_time_minutes)} min`
              : "--"
          }
          unit="triage estimate"
          tone="amber"
        />
        <MetricCard
          label="Peak Occupancy"
          value={`${operationalState.occupancy_percent}%`}
          unit="capacity max"
          tone={operationalState.occupancy_percent > 85 ? "red" : "teal"}
        />
        <MetricCard
          label="Crowding Threat Level"
          value={predictions?.crowding_risk?.crowding_level || "--"}
          unit="evaluated score"
          tone={predictions?.crowding_risk?.crowding_level === "HIGH" ? "amber" : "teal"}
        />
      </div>

      {/* HISTORIES TELEMETRY STATE */}
      {isRealMode && historyLoading && (
        <LoadingState message="Loading persisted arrival telemetry history..." />
      )}
      {isRealMode && historyError && (
        <ErrorState
          error={historyError}
          serviceLabel="Arrival telemetry history service"
          onRetry={loadArrivalBaseline}
        />
      )}

      {/* DETAILED OPERATIONAL TABLE */}
      <div className="rounded-lg border border-border bg-surface p-5 sm:p-6 shadow-soft">
        <div className="flex items-center justify-between border-b border-border pb-3 mb-4">
          <div>
            <span className="text-[11.5px] font-bold tracking-wider text-navy-soft uppercase">
              {arrivalBaselineStats.status === "available"
                ? `Current Snapshot · Persisted Arrival Telemetry (${arrivalCoverage?.total_records ?? arrivalBaselineStats.count} hrs stored)`
                : "Current Snapshot · Historical telemetry unavailable"}
            </span>
            <h2 className="text-xl font-bold tracking-tight text-navy">Operational Metrics Detail</h2>
          </div>
          <StatusBadge
            label={arrivalBaselineStats.status === "available" ? "Arrival baseline synced" : "Operator snapshot"}
            tone={arrivalBaselineStats.status === "available" ? "teal" : "navy"}
          />
        </div>

        <div className="-mx-2 overflow-x-auto px-2">
          <table className="min-w-[620px] w-full text-left border-collapse text-[13px]">
            <thead>
              <tr className="border-b border-border text-navy-soft text-[11.5px] font-bold uppercase tracking-wider bg-bg">
                <th className="py-3 px-4">Operational Category</th>
                <th className="py-3 px-4">Observed Metric</th>
                <th className="py-3 px-4">Historical Baseline</th>
                <th className="py-3 px-4">Variance</th>
                <th className="py-3 px-4">Assessment</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              <tr className="hover:bg-bg/50 transition-colors">
                <td className="py-3.5 px-4 font-semibold text-navy">ER Bed Occupancy</td>
                <td className="py-3.5 px-4 font-mono font-bold text-navy">{operationalState.occupancy_percent}%</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4"><StatusBadge label="Snapshot only" tone="navy" /></td>
              </tr>
              <tr className="hover:bg-bg/50 transition-colors">
                <td className="py-3.5 px-4 font-semibold text-navy">Triage Queue Volume</td>
                <td className="py-3.5 px-4 font-mono font-bold text-navy">{operationalState.patients_waiting} Patients</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4"><StatusBadge label="Snapshot only" tone="navy" /></td>
              </tr>
              <tr className="hover:bg-bg/50 transition-colors">
                <td className="py-3.5 px-4 font-semibold text-navy">Patient Arrival Velocity</td>
                <td className="py-3.5 px-4 font-mono font-bold text-navy">{operationalState.arrival_rate} /hr</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">
                  {arrivalBaselineStats.status === "available"
                    ? `${arrivalBaselineStats.baseline} /hr (${arrivalBaselineStats.count}h)`
                    : arrivalBaselineStats.status === "loading"
                    ? "Loading..."
                    : uncollectedLabel}
                </td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">
                  {arrivalBaselineStats.status === "available"
                    ? arrivalBaselineStats.variance
                    : arrivalBaselineStats.status === "loading"
                    ? "Loading..."
                    : uncollectedLabel}
                </td>
                <td className="py-3.5 px-4">
                  <StatusBadge
                    label={
                      arrivalBaselineStats.status === "available"
                        ? "DB Telemetry"
                        : arrivalBaselineStats.status === "error"
                        ? "Service Error"
                        : "Snapshot only"
                    }
                    tone={
                      arrivalBaselineStats.status === "available"
                        ? "teal"
                        : arrivalBaselineStats.status === "error"
                        ? "red"
                        : "navy"
                    }
                  />
                </td>
              </tr>
              <tr className="hover:bg-bg/50 transition-colors">
                <td className="py-3.5 px-4 font-semibold text-navy">Available Treatment Beds</td>
                <td className="py-3.5 px-4 font-mono font-bold text-navy">{operationalState.available_beds} Beds</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4"><StatusBadge label="Snapshot only" tone="navy" /></td>
              </tr>
              <tr className="hover:bg-bg/50 transition-colors">
                <td className="py-3.5 px-4 font-semibold text-navy">Physician Staffing Ratio</td>
                <td className="py-3.5 px-4 font-mono font-bold text-navy">{operationalState.available_doctors} MD/DO</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4"><StatusBadge label="Snapshot only" tone="navy" /></td>
              </tr>
              <tr className="hover:bg-bg/50 transition-colors">
                <td className="py-3.5 px-4 font-semibold text-navy">Nurse Staffing Ratio</td>
                <td className="py-3.5 px-4 font-mono font-bold text-navy">{operationalState.available_nurses} RN/BSN</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4 font-mono text-navy-muted">{uncollectedLabel}</td>
                <td className="py-3.5 px-4"><StatusBadge label="Snapshot only" tone="navy" /></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
