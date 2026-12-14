import { useEffect } from "react";
import { AlertTriangle, ShieldCheck, X } from "lucide-react";
import { useMode } from "../../context/ModeContext";
import { useERContext } from "../../context/ERContext";
import { resolveAuthoritativeMode } from "../../context/modeHelpers";

export { resolveAuthoritativeMode };

/**
 * Distinct, accessible badge communicating REAL (neutral professional) vs DEMO (warning).
 */
export function OperatingModePill({
  mode = "REAL",
  responseMode = null,
  isDemoPayload = false,
  showPathway = true,
  className = "",
}) {
  const resolved = resolveAuthoritativeMode({ appMode: mode, responseMode, isDemoPayload });
  const isDemo = resolved.displayMode === "DEMO";

  return (
    <span
      data-testid="operating-mode-badge"
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-bold uppercase tracking-wider ${
        isDemo
          ? "border-amber/60 bg-amber-tint text-amber-dark"
          : "border-border-strong bg-bg text-navy"
      } ${className}`}
      title={resolved.pathwayLabel}
    >
      {isDemo ? (
        <AlertTriangle className="h-3 w-3 shrink-0 text-amber-dark" aria-hidden="true" />
      ) : (
        <ShieldCheck className="h-3 w-3 shrink-0 text-navy-muted" aria-hidden="true" />
      )}
      <span>{resolved.label}</span>
      {showPathway && (
        <span className={`font-semibold normal-case tracking-normal ${isDemo ? "text-amber-dark" : "text-navy-soft"}`}>
          · {resolved.pathwayLabel}
        </span>
      )}
    </span>
  );
}

/**
 * Persistent global operating mode strip mounted inside DashboardLayout across every route.
 */
export function GlobalOperatingModeBanner() {
  const { mode, isDemoMode, requestToggleMode } = useMode();
  const { predictionMeta } = useERContext();

  const resolved = resolveAuthoritativeMode({
    appMode: mode,
    responseMode: predictionMeta?.mode || null,
  });

  if (isDemoMode || resolved.isMismatch) {
    return (
      <div
        role="status"
        data-testid="global-mode-banner"
        data-mode="DEMO"
        className="mb-4 flex flex-col gap-2 rounded-lg border-l-2 border-amber bg-amber-tint/70 px-3.5 py-2.5 text-amber-dark sm:flex-row sm:items-center sm:justify-between"
      >
        <div className="flex items-start gap-2.5">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-dark" aria-hidden="true" />
          <div className="text-[12.5px] leading-snug">
            <span className="mr-2 inline-block rounded bg-amber px-2 py-0.5 text-[10.5px] font-bold uppercase tracking-wider text-white">
              DEMO MODE ACTIVE
            </span>
            <span className="font-semibold">
              Simulated client-side demonstration data is active across ERFlow views. Predictions and trends do NOT reflect real hospital telemetry.
            </span>
          </div>
        </div>
        <button
          type="button"
          onClick={requestToggleMode}
          className="inline-flex shrink-0 items-center justify-center rounded-md border border-amber/60 bg-surface px-3 py-1.5 text-[11.5px] font-bold text-amber-dark transition-colors hover:bg-bg"
        >
          Switch to REAL Pathway
        </button>
      </div>
    );
  }

  return null;
}

/**
 * Explicit confirmation dialog preventing accidental switches from REAL into simulated DEMO mode.
 */
export function DemoModeConfirmModal() {
  const { pendingDemoConfirm, confirmEnterDemo, cancelDemoConfirm } = useMode();

  useEffect(() => {
    if (!pendingDemoConfirm) return;
    const onKeyDown = (e) => {
      if (e.key === "Escape") cancelDemoConfirm();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pendingDemoConfirm, cancelDemoConfirm]);

  if (!pendingDemoConfirm) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="demo-confirm-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-navy/50 px-4 backdrop-blur-xs"
      onClick={cancelDemoConfirm}
    >
      <div
        className="w-full max-w-md rounded-xl border border-amber/50 bg-surface p-5 shadow-lift"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-border pb-3">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-amber/40 bg-amber-tint text-amber-dark">
              <AlertTriangle className="h-4.5 w-4.5" aria-hidden="true" />
            </span>
            <div>
              <h2 id="demo-confirm-title" className="text-[15px] font-bold text-navy">
                Switch to DEMO Mode?
              </h2>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-amber-dark">
                Simulated Data Warning
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={cancelDemoConfirm}
            aria-label="Cancel switch to DEMO mode"
            className="flex h-7 w-7 items-center justify-center rounded-md border border-border text-navy-soft hover:bg-bg hover:text-navy"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-3.5 space-y-2 text-[13px] leading-relaxed text-navy-muted">
          <p>
            Entering <strong className="text-amber-dark">DEMO Mode</strong> will immediately cancel active{" "}
            <strong className="text-navy">REAL</strong> backend requests, clear live prediction views from memory, and render synthetic client-side demonstration data.
          </p>
          <p className="rounded-md border border-amber/30 bg-amber-tint/70 px-3 py-2 text-[12px] font-medium text-amber-dark">
            Do not use DEMO mode metrics or recommendations for live clinical staffing or patient flow decisions.
          </p>
        </div>

        <div className="mt-5 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            onClick={cancelDemoConfirm}
            className="rounded-md border border-border bg-surface px-3.5 py-2 text-[12.5px] font-semibold text-navy hover:bg-bg"
          >
            Stay in REAL Mode
          </button>
          <button
            type="button"
            data-testid="confirm-demo-mode-btn"
            onClick={confirmEnterDemo}
            className="rounded-md border border-amber-dark/20 bg-amber px-3.5 py-2 text-[12.5px] font-bold text-white hover:bg-amber-dark"
          >
            Enter DEMO Mode
          </button>
        </div>
      </div>
    </div>
  );
}
