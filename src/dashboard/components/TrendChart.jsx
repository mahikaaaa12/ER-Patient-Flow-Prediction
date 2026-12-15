// Reusable area/line chart built with plain SVG (no charting library).
// `data` is an array of { t: string, value: number, kind?: "observed"|"forecast" }.
// When entries carry a `kind`, the line is split visually into a solid
// "observed" segment and a dashed "forecast" segment.
export default function TrendChart({
  data,
  height = 220,
  color = "#008890",
  forecastColor = "#48AFC0",
  showLegend = true,
  valueSuffix = "",
  tickEvery,
  historicalLabel = "Observed",
  intervalLabel = "Calibrated Prediction Interval",
}) {
  const width = 100;
  const chartHeight = 100;
  const allNums = [];
  for (const d of data) {
    allNums.push(d.value);
    if (typeof d.upper === "number") allNums.push(d.upper);
    if (typeof d.lower === "number") allNums.push(d.lower);
  }
  const max = Math.max(...allNums);
  const min = Math.min(0, ...allNums);
  const range = max - min || 1;
  const step = data.length > 1 ? width / (data.length - 1) : 0;

  const toY = (val) => chartHeight - ((val - min) / range) * chartHeight * 0.86 - 6;

  const points = data.map((d, i) => {
    const x = i * step;
    return [x, toY(d.value)];
  });

  const intervalEntries = data
    .map((d, i) => (typeof d.lower === "number" && typeof d.upper === "number" ? { x: i * step, yLo: toY(d.lower), yHi: toY(d.upper) } : null))
    .filter(Boolean);
  const hasIntervalBand = intervalEntries.length >= 2;
  const intervalBandPath = hasIntervalBand
    ? [
        ...intervalEntries.map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x.toFixed(2)},${p.yHi.toFixed(2)}`),
        ...intervalEntries
          .slice()
          .reverse()
          .map((p) => `L${p.x.toFixed(2)},${p.yLo.toFixed(2)}`),
        "Z",
      ].join(" ")
    : null;

  const path = points
    .map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`)
    .join(" ");
  const areaPath = `${path} L${width},${chartHeight} L0,${chartHeight} Z`;

  const hasForecast = data.some((d) => d.kind === "forecast");
  const splitIndex = hasForecast ? data.findIndex((d) => d.kind === "forecast") : -1;

  const observedPath =
    splitIndex > 0
      ? points
          .slice(0, splitIndex + 1)
          .map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`)
          .join(" ")
      : path;

  const forecastPath =
    splitIndex >= 0
      ? points
          .slice(splitIndex)
          .map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`)
          .join(" ")
      : null;

  const gridLines = [0.25, 0.5, 0.75];
  const gap = tickEvery || Math.ceil(data.length / 6);
  const tickIndices = data
    .map((_, i) => i)
    .filter((i) => i % gap === 0 || i === data.length - 1);

  return (
    <div className="w-full min-w-0">
      <div style={{ height }} className="w-full overflow-hidden rounded-sm">
        <svg
          viewBox={`0 0 ${width} ${chartHeight}`}
          preserveAspectRatio="none"
          className="h-full w-full"
          aria-hidden="true"
        >
          <defs>
            <linearGradient id="trendFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity="0.22" />
              <stop offset="100%" stopColor="#A0E0E0" stopOpacity="0.02" />
            </linearGradient>
          </defs>

          {gridLines.map((g) => (
            <line
              key={g}
              x1="0"
              x2={width}
              y1={chartHeight * g}
              y2={chartHeight * g}
              stroke="rgba(0, 100, 110, 0.14)"
              strokeWidth="0.5"
              strokeDasharray="2 2"
              vectorEffect="non-scaling-stroke"
            />
          ))}

          <path d={areaPath} fill="url(#trendFill)" />
          {intervalBandPath && (
            <path d={intervalBandPath} fill="#A0E0E0" fillOpacity="0.32" />
          )}
          <path
            d={observedPath}
            fill="none"
            stroke={color}
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
          />
          {forecastPath && (
            <path
              d={forecastPath}
              fill="none"
              stroke={forecastColor}
              strokeWidth="1.8"
              strokeDasharray="3 2.5"
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
            />
          )}
        </svg>
      </div>

      <div className="mt-3 flex flex-wrap justify-between gap-x-2 gap-y-1 text-[11px] font-semibold text-navy-soft sm:text-[11.5px]">
        {tickIndices.map((i) => (
          <span key={i} className="truncate">{data[i].t}</span>
        ))}
      </div>

      {showLegend && (
        <div className="mt-3 flex flex-wrap items-center gap-2 text-[11.5px] font-semibold text-navy-muted">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-white/75 px-2.5 py-1">
            <span className="h-1 w-3.5 rounded-full" style={{ background: color }} />
            {hasForecast ? historicalLabel : "Value"}
            {valueSuffix}
          </span>
          {hasForecast && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-white/75 px-2.5 py-1">
              <span className="h-1 w-3.5 rounded-full" style={{ background: forecastColor }} />
              Forecast
            </span>
          )}
          {hasIntervalBand && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-white/75 px-2.5 py-1">
              <span className="h-2.5 w-3 rounded-sm" style={{ background: "#A0E0E0", opacity: 0.65 }} />
              {intervalLabel}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
