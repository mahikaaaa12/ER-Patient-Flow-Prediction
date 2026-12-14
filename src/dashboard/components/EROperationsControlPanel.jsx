import React, { useState, useEffect, useRef } from "react";
import { Sliders, RefreshCw, CheckCircle2, Play, Activity, Cpu } from "lucide-react";
import StepperControl from "./StepperControl";
import { useERContext } from "../../context/ERContext";
import { useMode } from "../../context/ModeContext";
import { validateHospitalOperationalInput } from "../../services/apiError";

// Debounce delay in ms - user must stop changing inputs for this long before
// the context (and orchestrator) are updated.
const INPUT_DEBOUNCE_MS = 800;

export default function EROperationsControlPanel({ className = "" }) {
  const { isRealMode } = useMode();
  const {
    operationalState,
    setOperationalState,
    operationalStateConfirmed,
    confirmOperationalState,
    updatePredictions,
    loading,
    error,
    lastUpdated,
    modelStatus,
  } = useERContext();

  // Local draft - tracks what the user is currently editing WITHOUT
  // immediately broadcasting to ERContext on every stepper click.
  const [form, setForm] = useState(operationalState);
  const [validationErrors, setValidationErrors] = useState({});

  // Track whether there are unsaved/uncommitted local changes
  const [hasPendingChange, setHasPendingChange] = useState(false);

  // Debounce timer ref
  const debounceTimerRef = useRef(null);

  // Keep local form in sync with operationalState when it's changed externally
  // (e.g. Reset to Baseline, or navigating back to this panel)
  const prevExtRef = useRef(operationalState);
  useEffect(() => {
    if (prevExtRef.current !== operationalState) {
      prevExtRef.current = operationalState;
      // Only sync if there are no pending local changes (i.e. external update wins)
      if (!hasPendingChange) {
        setForm(operationalState);
      }
    }
  }, [operationalState, hasPendingChange]);

  // Cleanup debounce timer on unmount
  useEffect(() => {
    return () => {
      if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);
    };
  }, []);

  const isStateDifferent = (a, b) => {
    if (!a || !b) return true;
    return (
      Number(a.occupancy_percent) !== Number(b.occupancy_percent) ||
      Number(a.patients_waiting) !== Number(b.patients_waiting) ||
      Number(a.arrival_rate) !== Number(b.arrival_rate) ||
      Number(a.available_beds) !== Number(b.available_beds) ||
      Number(a.available_doctors) !== Number(b.available_doctors) ||
      Number(a.available_nurses) !== Number(b.available_nurses) ||
      Number(a.severity_level) !== Number(b.severity_level)
    );
  };

  const handleChange = (field, val) => {
    const updated = { ...form, [field]: val };
    setForm(updated);
    setHasPendingChange(true);

    // Clear any previous timer
    if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);

    // After INPUT_DEBOUNCE_MS of inactivity, commit the change to context and trigger predictions
    debounceTimerRef.current = setTimeout(() => {
      const check = validateHospitalOperationalInput(updated);
      setValidationErrors(check.errors);
      if (!check.valid) {
        setHasPendingChange(false);
        debounceTimerRef.current = null;
        return;
      }
      if (isStateDifferent(updated, operationalState)) {
      console.log("[CONTROL PANEL] Input settled & changed → updating the operator draft:", updated);
        setOperationalState(updated);
        setHasPendingChange(false);
        if (!isRealMode) {
          updatePredictions(updated).catch((err) => {
            console.warn("[CONTROL PANEL] Demo prediction update failed:", err.message);
          });
        }
      } else {
        console.log("[CONTROL PANEL] Input settled but values unchanged → skipping prediction request");
        setHasPendingChange(false);
      }
      debounceTimerRef.current = null;
    }, INPUT_DEBOUNCE_MS);
  };

  const handleUpdateAll = async (e) => {
    e.preventDefault();
    // Cancel any pending debounce - explicit submit takes priority
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    const check = validateHospitalOperationalInput(form);
    setValidationErrors(check.errors);
    if (!check.valid) {
      return;
    }
    console.log("[CONTROL PANEL] Manual 'Update All Predictions' clicked");
    setOperationalState(form);
    confirmOperationalState();
    setHasPendingChange(false);
    await updatePredictions(form, true);
  };

  return (
    <div className={`rounded-lg border border-border bg-surface p-4 shadow-soft sm:p-5 ${className}`}>
      {/* HEADER */}
      <div className="flex flex-col gap-2 border-b border-border pb-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2.5">
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-border bg-bg text-blue">
            <Sliders className="h-4 w-4" strokeWidth={2} />
          </span>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-[15px] font-semibold text-navy">ER Operations Control Panel</h2>
              <span className="rounded border border-blue/30 bg-blue-tint px-2 py-0.5 text-[10px] font-bold text-blue uppercase">
                Central Command
              </span>
              {hasPendingChange && (
                <span className="rounded border border-amber/40 bg-amber-tint px-2 py-0.5 text-[10px] font-bold text-amber-dark uppercase animate-pulse">
                  Pending…
                </span>
              )}
              {isRealMode && (
                <span className={`rounded border px-2 py-0.5 text-[10px] font-bold uppercase ${operationalStateConfirmed ? "border-amber/40 bg-amber-tint text-amber-dark" : "border-border bg-bg text-navy-muted"}`}>
                  {operationalStateConfirmed ? "Operator snapshot" : "Inputs unconfirmed"}
                </span>
              )}
            </div>
            <p className="mt-0.5 text-[12px] text-navy-soft">
              {isRealMode
                ? "Operator-entered snapshot; confirm with Update All Predictions. Live telemetry is not connected."
                : "Update demonstration inputs to synchronize the prediction engines."}
            </p>
          </div>
        </div>

        {lastUpdated && (
          <div className="flex items-center gap-1.5 rounded-md border border-green/30 bg-green-tint px-2.5 py-1 text-[11.5px] font-semibold text-green shrink-0">
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-green" />
            <span>Synced at {lastUpdated}</span>
          </div>
        )}
      </div>

      {/* FORM INPUTS GRID */}
      <form onSubmit={handleUpdateAll} className="mt-3.5 flex flex-col gap-3.5">
        <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
          {/* SECTION 1: CURRENT ER STATUS */}
          <div className="rounded-md border border-border/80 bg-bg/50 p-3">
            <div className="mb-2.5 flex items-center gap-1.5 border-b border-border/50 pb-1.5">
              <Activity className="h-3.5 w-3.5 text-blue" />
              <h3 className="text-[11px] font-bold uppercase tracking-wider text-navy">
                1. Current ER Operational Status
              </h3>
            </div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              <StepperControl
                label="ER Occupancy"
                value={form.occupancy_percent}
                onChange={(val) => handleChange("occupancy_percent", val)}
                min={20}
                max={100}
                step={1}
                unit="%"
              />
              <StepperControl
                label="Patients Waiting"
                value={form.patients_waiting}
                onChange={(val) => handleChange("patients_waiting", val)}
                min={0}
                max={80}
                step={1}
                unit="pts"
              />
              <StepperControl
                label="Available Beds"
                value={form.available_beds}
                onChange={(val) => handleChange("available_beds", val)}
                min={0}
                max={40}
                step={1}
                unit="beds"
              />
            </div>
          </div>

          {/* SECTION 2: DEMAND & STAFFING */}
          <div className="rounded-md border border-border/80 bg-bg/50 p-3">
            <div className="mb-2.5 flex items-center gap-1.5 border-b border-border/50 pb-1.5">
              <Cpu className="h-3.5 w-3.5 text-teal" />
              <h3 className="text-[11px] font-bold uppercase tracking-wider text-navy">
                2. Patient Demand & Staffing Inputs
              </h3>
            </div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-4">
              <StepperControl
                label="Arrival Velocity"
                value={form.arrival_rate}
                onChange={(val) => handleChange("arrival_rate", val)}
                min={5}
                max={60}
                step={1}
                unit="pts/hr"
              />
              <StepperControl
                label="Severity Acuity"
                value={form.severity_level}
                onChange={(val) => handleChange("severity_level", val)}
                min={1}
                max={5}
                step={0.5}
                unit="level"
              />
              <StepperControl
                label="Active Physicians"
                value={form.available_doctors}
                onChange={(val) => handleChange("available_doctors", val)}
                min={1}
                max={20}
                step={1}
                unit="docs"
              />
              <StepperControl
                label="Active Nurses"
                value={form.available_nurses}
                onChange={(val) => handleChange("available_nurses", val)}
                min={1}
                max={40}
                step={1}
                unit="nurses"
              />
            </div>
          </div>
        </div>

        {/* PRIMARY ACTION BAR */}
        <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between border-t border-border pt-3">
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-medium text-navy-soft">
            <span className="font-semibold text-navy">Engine Pipelines:</span>
            {[
              { key: "forecast", label: "Forecast" },
              { key: "waiting_time", label: "Wait Time" },
              { key: "crowding_risk", label: "Crowding" },
              { key: "flow_pattern", label: "Patterns" },
              { key: "surge_detection", label: "Surge" },
            ].map(({ key, label }) => {
              const status = modelStatus?.[key];
              const isSuccess = status === "success" || status === "demo" || status === "loaded";
              const isUpdating = status === "updating" || status === "loading";
              const isFailed = status === "error" || status === "failed";

              const symbol = isSuccess ? "✓" : isUpdating ? "○" : isFailed ? "⚠" : "—";
              const cls = isSuccess
                ? "border-green/30 bg-green-tint text-green font-bold"
                : isUpdating
                ? "border-blue/30 bg-blue-tint text-blue font-semibold animate-pulse"
                : isFailed
                ? "border-red/30 bg-red-tint text-red font-bold"
                : "border-border bg-bg text-navy-muted";

              return (
                <span
                  key={key}
                  className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] ${cls}`}
                >
                  <span>{symbol}</span>
                  <span>{label}</span>
                </span>
              );
            })}
          </div>

          <button
            type="submit"
            disabled={loading}
            className="inline-flex items-center justify-center gap-2 rounded-md bg-blue px-4 py-2 text-[12.5px] font-semibold text-white shadow-soft hover:bg-blue-dark transition-all disabled:opacity-50 shrink-0"
          >
            {loading ? (
              <>
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                <span>Updating Predictions...</span>
              </>
            ) : (
              <>
                <Play className="h-3.5 w-3.5 fill-white" />
                <span>Update All Predictions</span>
              </>
            )}
          </button>
        </div>

        {Object.keys(validationErrors).length > 0 && (
          <div className="rounded-md border border-red/30 bg-red-tint p-2.5 text-[12px] text-red">
            <div className="font-semibold">Please fix operational input values:</div>
            <ul className="mt-1 list-disc pl-4 space-y-0.5">
              {Object.entries(validationErrors).map(([fieldKey, msg]) => (
                <li key={fieldKey}>
                  <span className="font-mono font-semibold">{fieldKey}</span>: {msg}
                </li>
              ))}
            </ul>
          </div>
        )}

        {error && (
          <div className="rounded-md border border-red/30 bg-red-tint p-2.5 text-[12px] font-semibold text-red">
            <div>{typeof error === "string" ? error : error?.message || "Prediction update failed."}</div>
            {Array.isArray(error?.errors) && error.errors.length > 0 && (
              <ul className="mt-1 list-disc pl-4 font-normal space-y-0.5">
                {error.errors.map((errItem, idx) => (
                  <li key={`${errItem.field || "field"}-${idx}`}>
                    <span className="font-mono font-semibold">{errItem.field || "request"}</span>: {errItem.message}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </form>
    </div>
  );
}

