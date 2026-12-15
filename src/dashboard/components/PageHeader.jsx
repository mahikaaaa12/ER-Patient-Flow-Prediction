export default function PageHeader({ section, title, subtitle, lastUpdated, action }) {
  return (
    <div className="flex flex-col gap-3 border-b border-border pb-5 sm:flex-row sm:items-end sm:justify-between">
      <div>
        {section && (
          <span className="mb-1 inline-block text-[11px] font-bold uppercase tracking-[0.14em] text-teal">
            {section}
          </span>
        )}
        <h1 className="text-[1.75rem] font-extrabold leading-tight tracking-[-0.025em] text-navy sm:text-[2.25rem]">
          {title}
        </h1>
        {subtitle && (
          <p className="mt-1.5 max-w-3xl text-sm leading-relaxed text-navy-soft sm:text-[15px]">
            {subtitle}
          </p>
        )}
        {lastUpdated && (
          <p className="mt-1.5 text-[12px] font-medium text-navy-muted">
            Last updated: {lastUpdated}
          </p>
        )}
      </div>
      {action && <div className="mt-2 shrink-0 sm:mt-0">{action}</div>}
    </div>
  );
}
