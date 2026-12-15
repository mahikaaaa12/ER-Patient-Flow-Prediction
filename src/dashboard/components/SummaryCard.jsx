import { ArrowUpRight, ArrowDownRight, HelpCircle } from "lucide-react";

const TONE = {
  blue: { icon: "text-teal", bg: "border border-teal/20 bg-teal-tint" },
  teal: { icon: "text-teal", bg: "border border-teal/20 bg-teal-tint" },
  green: { icon: "text-green", bg: "border border-green/20 bg-green-tint" },
  amber: { icon: "text-amber-dark", bg: "border border-amber/25 bg-amber-tint" },
  red: { icon: "text-red", bg: "border border-red/25 bg-red-tint" },
};

export default function SummaryCard({ label, value, trend, trendDirection, tone = "teal", icon: Icon, onExplain }) {
  const t = TONE[tone] || TONE.teal;
  const TrendIcon = trendDirection === "down" ? ArrowDownRight : ArrowUpRight;

  return (
    <div className="dashboard-surface aqua-card-hover min-w-0 p-5">
      <div className="flex items-center justify-between gap-2">
        <p className="min-w-0 flex-1 truncate text-xs font-semibold text-navy-soft">{label}</p>
        <div className="flex items-center gap-1.5 shrink-0">
          {onExplain && (
            <button
              type="button"
              onClick={onExplain}
              className="inline-flex items-center gap-1 rounded-full border border-teal/30 bg-teal-tint px-2 py-0.5 text-[10.5px] font-bold text-teal hover:bg-teal hover:text-white transition-colors"
              title="Click to view verified feature attributions"
            >
              <HelpCircle className="h-3 w-3" /> Why?
            </button>
          )}
          {Icon && (
            <span className={`flex h-8 w-8 items-center justify-center rounded-xl ${t.bg} ${t.icon}`}>
              <Icon className="h-4 w-4" strokeWidth={1.9} aria-hidden="true" />
            </span>
          )}
        </div>
      </div>
      <p className="mt-2.5 text-[1.75rem] font-extrabold leading-tight tracking-tight text-navy tabular-nums sm:text-[2.15rem]">
        {value}
      </p>
      {trend && (
        <p
          className={`mt-1.5 inline-flex items-center gap-1 text-[12px] font-medium ${
            trendDirection === "down" ? "text-green font-semibold" : "text-navy-soft"
          }`}
        >
          <TrendIcon className="h-3.5 w-3.5" strokeWidth={2.1} aria-hidden="true" />
          {trend}
        </p>
      )}
    </div>
  );
}
