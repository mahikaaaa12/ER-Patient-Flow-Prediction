export default function PageCard({ title, subtitle, action, icon: Icon, children, className = "" }) {
  return (
    <section className={`dashboard-surface min-w-0 p-4 sm:p-5 ${className}`}>
      {(title || action) && (
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3 border-b border-border/70 pb-3">
          <div className="flex min-w-0 items-start gap-2">
            {Icon && <Icon className="mt-0.5 h-4 w-4 shrink-0 text-blue" strokeWidth={2} aria-hidden="true" />}
            <div>
              {title && <h3 className="dashboard-section-title">{title}</h3>}
              {subtitle && <p className="mt-0.5 text-[12px] text-navy-soft">{subtitle}</p>}
            </div>
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}
