import { AlertTriangle, CheckCircle2, ChevronDown, Database, Info } from "lucide-react";
import PageCard from "./PageCard";
import { DataQualityBadge } from "./DataQualityWarning";
import { DATA_QUALITY_STATUS } from "../utils/dataQuality";

/**
 * Consolidated Overview dashboard summary reporting missing, insufficient, partial,
 * and complete data signals across all 5 ERFlow prediction engines without duplicate banners.
 */
export default function DataQualitySummary({
  summary,
  className = "",
}) {
  if (!summary) return null;

  const {
    overallStatus,
    config,
    pillars = [],
    warnings = [],
    missingSignals = [],
    isDemoMode = false,
  } = summary;

  return (
    <PageCard
      title="Operational Data-Quality Summary"
      subtitle="Consolidated completeness across arrival history, occupancy, wait queues, clustering, and surge signals"
      icon={Database}
      className={className}
      action={<DataQualityBadge status={overallStatus} />}
    >
      <details data-testid="overview-data-quality-summary" open={overallStatus !== DATA_QUALITY_STATUS.COMPLETE}>
        <summary className="flex cursor-pointer list-none items-center gap-1 text-[11.5px] font-medium text-navy-muted hover:text-navy marker:hidden [&::-webkit-details-marker]:hidden">
          View completeness by signal and data caveats
          <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
        </summary>
        <div className="mt-3 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-bg px-3.5 py-2.5 text-[12px]">
          <div className="flex items-center gap-2 text-navy">
            {overallStatus === DATA_QUALITY_STATUS.COMPLETE ? (
              <CheckCircle2 className="h-4 w-4 text-teal shrink-0" aria-hidden="true" />
            ) : (
              <AlertTriangle className="h-4 w-4 text-amber-dark shrink-0" aria-hidden="true" />
            )}
            <span className="font-medium">
              {isDemoMode
                ? "DEMO mode active: displaying simulated operational scenario signals."
                : config?.description}
            </span>
          </div>
          {missingSignals.length > 0 && !isDemoMode && (
            <span className="font-mono text-[11px] font-semibold text-amber-dark">
              Affected signals: {missingSignals.join(", ")}
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          {pillars.map(({ key, title, assessment }) => (
            <div
              key={key}
              className="flex flex-col justify-between rounded-md border border-border bg-bg p-3"
            >
              <div className="flex items-start justify-between gap-2">
                <span className="text-[12px] font-semibold text-navy leading-snug">
                  {title}
                </span>
              </div>
              <div className="mt-2 flex flex-col gap-1">
                <DataQualityBadge status={assessment.status} compact />
                {assessment.historyWindow &&
                  Number.isFinite(Number(assessment.historyWindow.provided_hours)) &&
                  Number.isFinite(Number(assessment.historyWindow.required_hours)) && (
                    <span className="font-mono text-[10.5px] text-navy-soft">
                      {assessment.historyWindow.provided_hours}/{assessment.historyWindow.required_hours} hrs
                    </span>
                  )}
                {assessment.missingSignals.length > 0 && (
                  <span
                    className="text-[10.5px] text-navy-muted truncate"
                    title={assessment.missingSignals.join(", ")}
                  >
                    Missing: {assessment.missingSignals.join(", ")}
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>

        {warnings.length > 0 && !isDemoMode && (
          <div className="rounded-md border border-border bg-surface px-3.5 py-2.5 text-[12px] text-navy-muted space-y-1">
            <div className="flex items-center gap-1.5 font-semibold text-navy">
              <Info className="h-3.5 w-3.5 text-blue shrink-0" aria-hidden="true" />
              <span>Consolidated Data Caveats</span>
            </div>
            <ul className="list-disc pl-5 space-y-0.5">
              {warnings.map((w, idx) => (
                <li key={`${w.code}-${idx}`}>
                  <span className="text-navy font-medium">{w.message}</span>
                  {w.impact ? <span className="text-navy-soft"> — {w.impact}</span> : null}
                </li>
              ))}
            </ul>
          </div>
        )}
        </div>
      </details>
    </PageCard>
  );
}
