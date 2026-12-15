export default function PageCard({ title, subtitle, action, icon: Icon, children, className = "" }) {
  return (
    <section className={`dashboard-surface min-w-0 p-5 sm:p-6 ${className}`}>
      {(title || action) && (
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3 border-b border-border pb-3.5">
          <div className="flex min-w-0 items-start gap-2.5">
            {Icon && (
              <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-teal-tint text-teal">
                <Icon className="h-4 w-4" strokeWidth={1.9} aria-hidden="true" />
              </span>
            )}
            <div>
              {title && <h3 className="dashboard-section-title text-[16px] sm:text-[17px]">{title}</h3>}
              {subtitle && <p className="mt-0.5 text-[12.5px] text-navy-soft">{subtitle}</p>}
            </div>
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}
