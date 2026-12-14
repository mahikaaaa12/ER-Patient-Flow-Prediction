import React from "react";
import { Link } from "react-router-dom";
import { Sliders, ArrowRight } from "lucide-react";
import { useERContext } from "../../context/ERContext";
import { useMode } from "../../context/ModeContext";

export default function CentralContextBanner() {
  const { operationalState, lastUpdated, hasRunPredictions, predictionMeta } = useERContext();
  const { mode } = useMode();

  return (
    <section className="flex min-w-0 flex-col gap-2 rounded-lg border-l-2 border-blue/70 bg-blue-tint/40 px-3.5 py-2.5 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-xs font-semibold text-navy">Operational inputs</span>
          <span
            role="status"
            className={`text-[11px] font-medium ${hasRunPredictions && lastUpdated ? "text-navy-soft" : "text-amber-dark"}`}
          >
            {hasRunPredictions && lastUpdated
              ? `Prediction run ${lastUpdated} · ${predictionMeta?.mode || mode}`
              : "Predictions pending"}
          </span>
        </div>
        <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11.5px] text-navy-muted">
          <span>Occupancy <strong className="font-medium text-navy">{operationalState.occupancy_percent}%</strong></span>
          <span>Waiting <strong className="font-medium text-navy">{operationalState.patients_waiting}</strong></span>
          <span>Arrivals <strong className="font-medium text-navy">{operationalState.arrival_rate}/h</strong></span>
          <span>Staff <strong className="font-medium text-navy">{operationalState.available_doctors} MD · {operationalState.available_nurses} RN</strong></span>
        </p>
      </div>

      <Link
        to="/dashboard"
        className="inline-flex min-h-9 shrink-0 items-center gap-1.5 self-start rounded-md px-2.5 text-[12px] font-semibold text-blue transition-colors hover:bg-white/70 sm:self-auto"
      >
        <Sliders className="h-3.5 w-3.5" />
        <span>Adjust inputs</span>
        <ArrowRight className="h-3.5 w-3.5" />
      </Link>
    </section>
  );
}
