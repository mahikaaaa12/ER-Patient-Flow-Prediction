import {
  Activity,
  AlertTriangle,
  ArrowDown,
  ArrowRight,
  CheckCircle2,
  Clock,
  FileText,
  LogOut,
  ShieldAlert,
  Users,
} from "lucide-react";

export default function PatientFlowJourney({
  data,
  operationalState = null,
  loading = false,
  error = null,
  hasRunPredictions = false,
}) {
  const isInitialLoading = Boolean(loading && !data);
  const isPending = Boolean(!data && !loading && !error && !hasRunPredictions);
  const isServiceError = Boolean(error && !data);
  const fallbackLabel = isInitialLoading
    ? "Loading..."
    : isPending
    ? "Pending..."
    : "Data unavailable";

  // Extract real metrics strictly from backend predictions and live operational state
  const arrRate = data?.surge_detection?.current_arrival_rate ?? operationalState?.arrival_rate;
  const normalRate = data?.surge_detection?.normal_arrival_rate;
  const deviationPercent = data?.surge_detection?.deviation_percent;
  const isSurge = data?.surge_detection?.is_surge;
  const surgeAlertState = data?.surge_detection?.alert_state;

  const waitMin = data?.waiting_time?.waiting_time_minutes;
  const waitTrend = data?.waiting_time?.trend;
  const triageLevel = data?.waiting_time?.triage_level;
  const acuityLevel = operationalState?.severity_level;
  const patientsWaiting = operationalState?.patients_waiting;
  const availableBeds = operationalState?.available_beds;

  const crowdingLevel = data?.crowding_risk?.crowding_level;
  const crowdingScore = data?.crowding_risk?.crowding_score;

  const patternName = data?.flow_pattern?.pattern_name;
  const clusterId = data?.flow_pattern?.cluster_id;
  const forecast = data?.forecast;
  const forecastMissingHistory = Boolean(
    forecast &&
      (forecast.is_available === false ||
        ["MISSING_HISTORY", "INSUFFICIENT_HISTORY", "EMPTY_HISTORY"].includes(forecast.error_code))
  );
  const peakTime = forecast?.predicted_peak_time;
  const h24Volume = forecast?.horizons?.["24h"];

  const stages = [
    {
      id: "arrival",
      title: "1. Arrival",
      subtitle: "Emergency Entrance Inflow",
      icon: Users,
      count: arrRate !== undefined && arrRate !== null ? `${arrRate} pts/hr` : fallbackLabel,
      avgTime: normalRate
        ? `Baseline: ${normalRate}/hr`
        : isInitialLoading
        ? "Loading baseline..."
        : isPending
        ? "Pending baseline"
        : "Baseline unavailable",
      status:
        isSurge === true
          ? `Surge Inflow (${deviationPercent || "Anomaly"})`
          : surgeAlertState === "ELEVATED_RISK"
          ? `Elevated (${deviationPercent || "Risk"})`
          : isSurge === false
          ? "Normal Inflow"
          : fallbackLabel,
      trend:
        isSurge === true
          ? "High Volume"
          : surgeAlertState === "ELEVATED_RISK"
          ? "Elevated"
          : isSurge === false
          ? "Stable"
          : isInitialLoading
          ? "Loading"
          : isPending
          ? "Pending"
          : "Unavailable",
      isBottleneck: isSurge === true,
      isLoading: isInitialLoading,
      isPending,
      isUnavailable: isServiceError || (hasRunPredictions && !data?.surge_detection),
      bottleneckReason: "Anomalous arrival volume detected",
    },
    {
      id: "triage",
      title: "2. Triage",
      subtitle: "Acuity Assessment",
      icon: FileText,
      count:
        patientsWaiting !== undefined && patientsWaiting !== null
          ? `${patientsWaiting} Patients`
          : fallbackLabel,
      avgTime: triageLevel
        ? `${triageLevel} Priority`
        : acuityLevel !== undefined && acuityLevel !== null
        ? `Avg Acuity ${Number(acuityLevel).toFixed(1)}/5`
        : fallbackLabel,
      status: waitTrend ? `${waitTrend} Queue` : fallbackLabel,
      trend:
        waitTrend === "Increasing"
          ? "Queue Growing"
          : waitTrend
          ? "Queue Stable"
          : isInitialLoading
          ? "Loading"
          : isPending
          ? "Pending"
          : "Unavailable",
      isBottleneck: waitTrend === "Increasing",
      isLoading: isInitialLoading,
      isPending,
      isUnavailable: isServiceError || (hasRunPredictions && !data?.waiting_time),
      bottleneckReason: "Increasing triage queue backlog",
    },
    {
      id: "waiting-treatment",
      title: "3. Waiting / Treatment",
      subtitle: "Bed Occupancy & Care",
      icon: Clock,
      count: crowdingLevel ? `${crowdingLevel} Risk` : fallbackLabel,
      avgTime:
        waitMin !== undefined && waitMin !== null
          ? `${Math.round(waitMin)} min wait`
          : fallbackLabel,
      status:
        crowdingScore !== undefined && crowdingScore !== null
          ? `Index: ${crowdingScore}/100`
          : fallbackLabel,
      trend:
        crowdingLevel === "CRITICAL"
          ? "Severe Strain"
          : crowdingLevel === "HIGH"
          ? "High Strain"
          : crowdingLevel
          ? "Moderate Strain"
          : isInitialLoading
          ? "Loading"
          : isPending
          ? "Pending"
          : "Unavailable",
      isBottleneck: crowdingLevel === "CRITICAL" || crowdingLevel === "HIGH",
      isLoading: isInitialLoading,
      isPending,
      isUnavailable: isServiceError || (hasRunPredictions && !data?.crowding_risk),
      bottleneckReason: "Critical department crowding risk",
    },
    {
      id: "clinical-decision",
      title: "4. Clinical Decision",
      subtitle: "Disposition Assessment",
      icon: Activity,
      count: patternName || fallbackLabel,
      avgTime: peakTime
        ? `Peak: ${peakTime}`
        : forecastMissingHistory
        ? "Awaiting 168h history"
        : clusterId !== undefined && clusterId !== null
        ? `Regime Cluster #${clusterId}`
        : fallbackLabel,
      status: patternName ? "Active Disposition" : fallbackLabel,
      trend: patternName ? "Steady Flow" : isInitialLoading ? "Loading" : isPending ? "Pending" : "Unavailable",
      isBottleneck: false,
      isLoading: isInitialLoading,
      isPending,
      isUnavailable: isServiceError || (hasRunPredictions && !data?.flow_pattern),
    },
    {
      id: "discharge-admission",
      title: "5. Discharge / Admission",
      subtitle: "Exit & Bed Transfer",
      icon: LogOut,
      count:
        h24Volume !== undefined && h24Volume !== null
          ? `${h24Volume} Total/24h`
          : forecastMissingHistory
          ? "Awaiting 168h history"
          : fallbackLabel,
      avgTime:
        availableBeds !== undefined && availableBeds !== null
          ? `${availableBeds} Open Beds`
          : "Capacity Management",
      status:
        h24Volume !== undefined && h24Volume !== null
          ? "Flow Ongoing"
          : forecastMissingHistory
          ? "History Required"
          : fallbackLabel,
      trend:
        h24Volume !== undefined && h24Volume !== null
          ? "Balanced"
          : forecastMissingHistory
          ? "Limited"
          : isInitialLoading
          ? "Loading"
          : isPending
          ? "Pending"
          : "Unavailable",
      isBottleneck: false,
      isLoading: isInitialLoading,
      isPending,
      isAwaitingHistory: forecastMissingHistory,
      isUnavailable: isServiceError || (hasRunPredictions && !forecast && !forecastMissingHistory),
    },
  ];

  return (
    <div className="rounded-lg border border-border bg-surface p-4 shadow-soft sm:p-5">
      <div className="flex flex-col gap-2 border-b border-border pb-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h3 className="text-[15px] font-semibold tracking-tight text-navy">Emergency Patient Flow Journey</h3>
          <p className="mt-0.5 text-[12px] text-navy-soft">
            5-stage patient journey pipeline tracking inflow, triage, care, disposition, and exit with live bottleneck detection
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded border border-red/30 bg-red-tint px-2.5 py-0.5 text-[11px] font-semibold text-red">
            <AlertTriangle className="h-3.5 w-3.5" /> Active Bottleneck
          </span>
          <span className="inline-flex items-center gap-1.5 rounded border border-green/30 bg-green-tint px-2.5 py-0.5 text-[11px] font-semibold text-green">
            <CheckCircle2 className="h-3.5 w-3.5" /> Normal Flow
          </span>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-1 gap-3.5 lg:grid-cols-5">
        {stages.map((stage, idx) => {
          const Icon = stage.icon;

          return (
            <div key={stage.id} className="relative flex flex-col justify-between">
              {/* Card Container */}
              <div
                className={`flex flex-col justify-between rounded-md border p-3.5 transition-all ${
                  stage.isBottleneck
                    ? "border-red/40 bg-red-tint/30 shadow-soft"
                    : "border-border bg-bg hover:border-border-strong"
                }`}
              >
                <div>
                  {/* Header & Status Badge */}
                  <div className="flex items-center justify-between">
                    <span className="flex h-7 w-7 items-center justify-center rounded-md border border-border bg-surface text-navy">
                      <Icon className="h-3.5 w-3.5" strokeWidth={2} />
                    </span>
                    {stage.isBottleneck ? (
                      <span className="inline-flex items-center gap-1 rounded border border-red/40 bg-red-tint px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-red">
                        <ShieldAlert className="h-3 w-3" /> Bottleneck
                      </span>
                    ) : stage.isLoading ? (
                      <span className="inline-flex items-center gap-1 rounded border border-blue/30 bg-blue-tint px-1.5 py-0.5 text-[10px] font-semibold text-blue">
                        Loading
                      </span>
                    ) : stage.isPending ? (
                      <span className="inline-flex items-center gap-1 rounded border border-border bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-navy-soft">
                        Pending
                      </span>
                    ) : stage.isAwaitingHistory ? (
                      <span className="inline-flex items-center gap-1 rounded border border-amber/40 bg-amber-tint px-1.5 py-0.5 text-[10px] font-semibold text-amber-dark">
                        History Needed
                      </span>
                    ) : stage.isUnavailable ? (
                      <span className="inline-flex items-center gap-1 rounded border border-red/30 bg-red-tint px-1.5 py-0.5 text-[10px] font-semibold text-red">
                        Unavailable
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 rounded border border-green/30 bg-green-tint px-1.5 py-0.5 text-[10px] font-semibold text-green">
                        Normal
                      </span>
                    )}
                  </div>

                  <h4 className="mt-2.5 text-[13.5px] font-semibold text-navy">{stage.title}</h4>
                  <p className="text-[11px] font-medium text-navy-soft">{stage.subtitle}</p>

                  <div className="my-2.5 border-t border-border/60 pt-2">
                    <p className="text-[14px] font-bold text-navy">{stage.count}</p>
                    <p className="mt-0.5 text-[11.5px] font-medium text-navy-muted">{stage.avgTime}</p>
                  </div>
                </div>

                {/* Footer Status & Bottleneck Warning */}
                <div>
                  <div className="flex items-center justify-between text-[11px] font-medium text-navy-soft">
                    <span>{stage.status}</span>
                    <span className="font-semibold text-navy">{stage.trend}</span>
                  </div>

                  {stage.isBottleneck && stage.bottleneckReason && (
                    <div className="mt-2 rounded border border-red/20 bg-red-tint px-2 py-1 text-[10.5px] font-semibold text-red">
                      ⚠️ {stage.bottleneckReason}
                    </div>
                  )}
                </div>
              </div>

              {/* Responsive Connector Arrows */}
              {idx < stages.length - 1 && (
                <>
                  {/* Desktop Right Arrow */}
                  <div className="absolute -right-3 top-1/2 hidden -translate-y-1/2 z-10 lg:block">
                    <span className="flex h-5 w-5 items-center justify-center rounded-full border border-border bg-surface text-navy-muted shadow-soft">
                      <ArrowRight className="h-3 w-3" strokeWidth={2} />
                    </span>
                  </div>
                  {/* Mobile Down Arrow */}
                  <div className="my-1 flex justify-center lg:hidden">
                    <span className="flex h-5 w-5 items-center justify-center rounded-full border border-border bg-surface text-navy-muted shadow-soft">
                      <ArrowDown className="h-3 w-3" strokeWidth={2} />
                    </span>
                  </div>
                </>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
