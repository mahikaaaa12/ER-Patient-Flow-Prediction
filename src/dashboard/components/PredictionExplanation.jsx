import { useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  ChevronDown,
  ChevronUp,
  Compass,
  Eye,
  Info,
  Sliders,
  Sparkles,
} from "lucide-react";
import Tooltip from "./Tooltip";
import { buildPredictionExplanation } from "../utils/predictionExplanations";

/**
 * Reusable administrative explanation panel translating ML model outputs into
 * plain-language operational guidance while isolating technical metrics inside
 * an optional expandable section for analysts and engineers.
 */
export default function PredictionExplanation({
  moduleKey,
  predictionPayload = null,
  operationalState = null,
  baselineState = null,
  baselinePayload = null,
  dataQualityAssessment = null,
  isDemoMode = false,
  horizon = "24h",
  title = "Operational Explanation",
  className = "",
}) {
  const [showTechnical, setShowTechnical] = useState(false);

  const explanation = buildPredictionExplanation({
    moduleKey,
    predictionPayload,
    operationalState,
    baselineState,
    baselinePayload,
    dataQualityAssessment,
    isDemoMode,
    horizon,
  });

  const {
    modeLabel,
    demoDisclaimer,
    sections,
    epistemicLabels,
    technicalMetrics = [],
  } = explanation;

  return (
    <section
      aria-label={`${title} for ${moduleKey}`}
      data-testid="prediction-explanation-panel"
      className={`rounded-lg border border-border bg-surface p-5 shadow-soft ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3 mb-4">
        <div className="flex flex-wrap items-center gap-2">
          <BookOpen className="h-4 w-4 text-blue shrink-0" aria-hidden="true" />
          <h3 className="text-[14px] font-bold uppercase tracking-wider text-navy">
            {title}
          </h3>
          <span
            data-testid="explanation-mode-tag"
            className={`rounded border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
              isDemoMode
                ? "border-amber/50 bg-amber-tint text-amber-dark"
                : "border-border bg-bg text-navy-muted"
            }`}
          >
            {modeLabel}
          </span>
        </div>

        <button
          type="button"
          onClick={() => setShowTechnical((v) => !v)}
          aria-expanded={showTechnical}
          data-testid="explanation-technical-toggle"
          className="inline-flex items-center gap-1 rounded border border-border bg-bg px-2.5 py-1 text-[11px] font-semibold text-navy-muted transition-colors hover:bg-surface hover:text-navy"
        >
          <span>{showTechnical ? "Hide Technical Details" : "Technical Details"}</span>
          {showTechnical ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        </button>
      </div>

      {demoDisclaimer && (
        <div
          data-testid="explanation-demo-disclaimer"
          className="mb-3 flex items-start gap-2 rounded border border-amber/40 bg-amber-tint px-3 py-2 text-[12px] font-medium text-amber-dark"
        >
          <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{demoDisclaimer}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <div className="rounded-md border border-border bg-bg p-3.5 space-y-1">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-blue">
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              What the System Estimates
            </span>
            <Tooltip term={moduleKey === "flow_pattern" ? "similarity_index" : "prediction_interval"}>
              <span className="rounded border border-border bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-navy-soft">
                {epistemicLabels.prediction}
              </span>
            </Tooltip>
          </div>
          <p className="text-[13px] leading-relaxed text-navy" data-testid="explanation-what-predicted">
            {sections.whatPredicted}
          </p>
        </div>

        <div className="rounded-md border border-border bg-bg p-3.5 space-y-1">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-navy-muted">
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
              Supporting Observations
            </span>
            <span className="rounded border border-border bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-navy-soft">
              {epistemicLabels.observation}
            </span>
          </div>
          <p className="text-[13px] leading-relaxed text-navy" data-testid="explanation-supporting-info">
            {sections.supportingInfo}
          </p>
        </div>

        <div className="rounded-md border border-border bg-bg p-3.5 space-y-1">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-navy-muted">
              <Sliders className="h-3.5 w-3.5" aria-hidden="true" />
              Associated Operational Conditions
            </span>
            <Tooltip term="statistical_association">
              <span className="rounded border border-border bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-navy-soft">
                {epistemicLabels.association}
              </span>
            </Tooltip>
          </div>
          <p className="text-[13px] leading-relaxed text-navy" data-testid="explanation-contributing-conditions">
            {sections.contributingConditions}
          </p>
        </div>

        <div className="rounded-md border border-border bg-bg p-3.5 space-y-1">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-amber-dark">
              <Info className="h-3.5 w-3.5" aria-hidden="true" />
              Uncertainty &amp; Limitations
            </span>
          </div>
          <p className="text-[13px] leading-relaxed text-navy" data-testid="explanation-uncertainties">
            {sections.uncertainties}
          </p>
        </div>
      </div>

      <div className="mt-3 rounded-md border border-blue/25 bg-blue-tint/40 p-3.5 space-y-1">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-navy">
            <Compass className="h-3.5 w-3.5 text-blue" aria-hidden="true" />
            What to Consider Next
          </span>
          <span className="rounded border border-border bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-navy-soft">
            {epistemicLabels.consideration}
          </span>
        </div>
        <p className="text-[13px] leading-relaxed text-navy" data-testid="explanation-next-considerations">
          {sections.nextConsiderations}
        </p>
        <p className="text-[11px] text-navy-soft">
          Decision-support notice: ERFlow summarizes statistical patterns for operational awareness and does not prescribe clinical or triage actions.
        </p>
      </div>

      {showTechnical && technicalMetrics.length > 0 && (
        <div
          data-testid="explanation-technical-details"
          className="mt-3 rounded-md border border-border bg-bg p-3.5"
        >
          <p className="text-[11px] font-bold uppercase tracking-wider text-navy-soft mb-2">
            Technical Details (Analysts &amp; Engineers)
          </p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3 text-[11.5px]">
            {technicalMetrics.map((m, idx) => (
              <div key={idx} className="rounded border border-border bg-surface px-2.5 py-1.5">
                <span className="block text-[10px] font-semibold uppercase tracking-wide text-navy-soft">
                  {m.label}
                </span>
                <span className="font-mono text-navy break-words">{m.value}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
