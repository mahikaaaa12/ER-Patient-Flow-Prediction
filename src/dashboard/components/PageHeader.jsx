export default function PageHeader({ section, title, subtitle, lastUpdated, action }) {
  return (
    <div className="flex flex-col gap-3 border-b border-border/80 pb-4 sm:flex-row sm:items-end sm:justify-between">
      <div>
        {section && (
          <span className="text-[11px] font-bold tracking-[0.14em] uppercase text-navy-soft block mb-0.5">
            {section}
          </span>
        )}
        <h1 className="text-xl font-semibold tracking-tight text-navy sm:text-2xl">
          {title}
        </h1>
        {subtitle && (
          <p className="mt-1 max-w-3xl text-[13px] leading-relaxed text-navy-muted">
            {subtitle}
          </p>
        )}
        {lastUpdated && (
          <p className="mt-1 font-mono text-[11.5px] text-navy-soft">
            Last updated: {lastUpdated}
          </p>
        )}
      </div>
      {action && <div className="shrink-0 mt-2 sm:mt-0">{action}</div>}
    </div>
  );
}
