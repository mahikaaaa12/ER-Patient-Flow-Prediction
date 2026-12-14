import { useEffect, useRef, useState } from "react";
import { HelpCircle } from "lucide-react";

export const GLOSSARY = {
  occupancy: "Share of licensed emergency department beds currently occupied by patients.",
  crowding_risk: "Estimated overall department strain category based on occupancy, queue depth, arrivals, and staffing.",
  forecast: "Estimated patient arrival volume over the selected upcoming time window.",
  arrival_rate: "Number of new patients arriving in the emergency department per hour.",
  flow_pattern: "Operational demand group matching current staffing, wait, and arrival conditions to similar past shifts.",
  waiting_time: "Estimated average minutes before non-critical patients begin clinician evaluation.",
  prediction_interval: "Expected arrival range derived from past out-of-sample forecast errors; reflects historical spread rather than certainty.",
  statistical_association: "Pattern observed together with an outcome in past data; association does not prove direct cause and effect.",
  surge_signals: "Three checks — arrival velocity vs typical hours, unusual multi-metric strain, and high bed occupancy — reviewed together.",
  similarity_index: "Non-probabilistic closeness score (0 to 1) comparing current conditions with a typical historical shift group.",
  demo_mode: "Demonstration simulation using synthetic inputs rather than live hospital data or production backend ML.",
};

export default function Tooltip({ term, text, children }) {
  const explanation = text || (term ? GLOSSARY[term] : null);
  const [open, setOpen] = useState(false);
  const containerRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    function onOutside(e) {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", onOutside);
    document.addEventListener("touchstart", onOutside);
    return () => {
      document.removeEventListener("mousedown", onOutside);
      document.removeEventListener("touchstart", onOutside);
    };
  }, [open]);

  if (!explanation) return <>{children}</>;

  return (
    <span ref={containerRef} className="group relative inline-flex items-center gap-1" title={explanation}>
      {children}
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((v) => !v);
        }}
        aria-label="Show explanation"
        aria-expanded={open}
        className="inline-flex h-6 w-6 items-center justify-center rounded text-navy-soft/75 transition-colors hover:text-blue focus:outline-none sm:h-4 sm:w-4"
      >
        <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      <span
        role="tooltip"
        className={`pointer-events-none absolute bottom-full right-0 z-30 mb-2 w-[min(17rem,calc(100vw-2.5rem))] whitespace-normal rounded-lg bg-navy px-3 py-2 text-left text-[11.5px] font-normal leading-snug text-white shadow-lift sm:left-1/2 sm:right-auto sm:-translate-x-1/2 sm:text-center ${
          open ? "block" : "hidden group-hover:block group-focus-within:block"
        }`}
      >
        {explanation}
      </span>
    </span>
  );
}
