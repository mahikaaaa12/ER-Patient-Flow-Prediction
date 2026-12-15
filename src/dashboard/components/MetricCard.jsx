const TONE_TEXT = {
  navy: "text-navy",
  blue: "text-teal",
  teal: "text-teal",
  green: "text-green",
  amber: "text-amber-dark",
  red: "text-red",
};

const TONE_ICON_BG = {
  navy: "border border-border bg-bg text-navy-muted",
  blue: "border border-teal/20 bg-teal-tint text-teal",
  teal: "border border-teal/20 bg-teal-tint text-teal",
  green: "border border-green/20 bg-green-tint text-green",
  amber: "border border-amber/25 bg-amber-tint text-amber-dark",
  red: "border border-red/25 bg-red-tint text-red",
};

// Translucent KPI / factor tile used across Overview and ML modules.
export default function MetricCard({ label, value, unit, icon: Icon, tone = "navy", align = "center" }) {
  const isCenter = align === "center";

  return (
    <div
      className={`aqua-card-hover min-w-0 rounded-[18px] border border-white/85 bg-white/72 backdrop-blur-md p-4 shadow-soft sm:p-5 ${
        isCenter ? "text-center" : "flex items-center gap-3.5"
      }`}
    >
      {Icon && !isCenter && (
        <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${TONE_ICON_BG[tone]}`}>
          <Icon className="h-4 w-4" strokeWidth={1.85} aria-hidden="true" />
        </span>
      )}
      <div className={isCenter ? "" : "min-w-0"}>
        {Icon && isCenter && (
          <span
            className={`mx-auto mb-2 flex h-8 w-8 items-center justify-center rounded-xl ${TONE_ICON_BG[tone]}`}
          >
            <Icon className="h-4 w-4" strokeWidth={1.85} aria-hidden="true" />
          </span>
        )}
        <p className={`text-[1.75rem] font-extrabold leading-tight tracking-tight tabular-nums sm:text-[2rem] ${TONE_TEXT[tone]}`}>
          {value}
          {unit && <span className="ml-1 text-xs font-semibold text-navy-soft sm:text-sm">{unit}</span>}
        </p>
        <p className="mt-1 truncate text-xs font-semibold text-navy-soft">{label}</p>
      </div>
    </div>
  );
}
