import { APP_CONFIG } from "../../config/appConfig.js";

const MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const ISO_OFFSET_RE = /([Zz]|[+-](?:[01]\d|2[0-3]):?(?:[0-5]\d))$/;

export const DEFAULT_FRESHNESS_THRESHOLDS = APP_CONFIG.freshnessThresholds || {
  recentMaxSeconds: 300,
  olderMaxSeconds: 900,
  staleAfterSeconds: 900,
};

/**
 * Normalize backend- or client-supplied staleness thresholds cleanly.
 */
export function normalizeFreshnessThresholds(override = null) {
  const base = DEFAULT_FRESHNESS_THRESHOLDS;
  if (!override || typeof override !== "object") {
    return { ...base };
  }
  const recentRaw = Number(override.recent_max_seconds ?? override.recentMaxSeconds);
  const olderRaw = Number(override.older_max_seconds ?? override.olderMaxSeconds);
  const staleRaw = Number(override.stale_after_seconds ?? override.staleAfterSeconds);

  const recentMaxSeconds = Number.isFinite(recentRaw) && recentRaw > 0 ? Math.floor(recentRaw) : base.recentMaxSeconds;
  const olderMaxSeconds = Math.max(
    recentMaxSeconds,
    Number.isFinite(olderRaw) && olderRaw > 0 ? Math.floor(olderRaw) : base.olderMaxSeconds
  );
  const staleAfterSeconds = Math.max(
    olderMaxSeconds,
    Number.isFinite(staleRaw) && staleRaw > 0 ? Math.floor(staleRaw) : olderMaxSeconds
  );
  return { recentMaxSeconds, olderMaxSeconds, staleAfterSeconds };
}

/**
 * Extract readable underlying timezone label ("UTC", "UTC+05:30", "UTC-04:00") from ISO string.
 */
export function extractTimezoneOffsetInfo(isoString) {
  if (!isoString || typeof isoString !== "string") return null;
  const trimmed = isoString.trim();
  const m = trimmed.match(ISO_OFFSET_RE);
  if (!m) return null;
  const token = m[1];
  if (token === "Z" || token === "z" || token === "+00:00" || token === "+0000" || token === "-00:00") {
    return { label: "UTC", offsetMinutes: 0 };
  }
  const sign = token[0] === "-" ? -1 : 1;
  const digits = token.slice(1).replace(":", "");
  const hh = parseInt(digits.slice(0, 2), 10);
  const mm = parseInt(digits.slice(2, 4) || "0", 10);
  const hhStr = String(hh).padStart(2, "0");
  const mmStr = String(mm).padStart(2, "0");
  return {
    label: `UTC${sign < 0 ? "-" : "+"}${hhStr}:${mmStr}`,
    offsetMinutes: sign * (hh * 60 + mm),
  };
}

/**
 * Format an ISO timestamp in readable form while preserving its underlying timezone offset.
 * Never fabricates a timestamp for missing or malformed values.
 */
export function formatTimestampWithTimezone(ts) {
  if (ts === null || ts === undefined || (typeof ts === "string" && !ts.trim())) {
    return {
      isValid: false,
      isMissing: true,
      formatted: "Timestamp unavailable",
      shortTime: null,
      sourceTimezone: null,
      rawIso: null,
      epochMs: null,
    };
  }

  const rawStr = String(ts).trim();
  const epochMs = Date.parse(rawStr);
  if (!Number.isFinite(epochMs)) {
    return {
      isValid: false,
      isMissing: false,
      formatted: "Invalid timestamp",
      shortTime: null,
      sourceTimezone: null,
      rawIso: rawStr,
      epochMs: null,
    };
  }

  const tzInfo = extractTimezoneOffsetInfo(rawStr);
  if (tzInfo) {
    // Shift UTC components by exact underlying source offset so wall-clock time preserves the original timezone
    const shifted = new Date(epochMs + tzInfo.offsetMinutes * 60 * 1000);
    const mon = MONTHS_SHORT[shifted.getUTCMonth()];
    const day = String(shifted.getUTCDate()).padStart(2, "0");
    const yr = shifted.getUTCFullYear();
    const hh = String(shifted.getUTCHours()).padStart(2, "0");
    const min = String(shifted.getUTCMinutes()).padStart(2, "0");
    const sec = String(shifted.getUTCSeconds()).padStart(2, "0");
    return {
      isValid: true,
      isMissing: false,
      formatted: `${mon} ${day}, ${yr} ${hh}:${min}:${sec} ${tzInfo.label}`,
      shortTime: `${hh}:${min} ${tzInfo.label}`,
      sourceTimezone: tzInfo.label,
      rawIso: rawStr,
      epochMs,
    };
  }

  // Fallback for valid timestamps lacking an explicit offset token: use local formatting + resolved local zone
  const d = new Date(epochMs);
  const formattedLocal = d.toLocaleString("en-US", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
    timeZoneName: "short",
  });
  return {
    isValid: true,
    isMissing: false,
    formatted: formattedLocal,
    shortTime: d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", timeZoneName: "short" }),
    sourceTimezone: "Local",
    rawIso: rawStr,
    epochMs,
  };
}

/**
 * Format age duration concisely (e.g. "42s ago", "6m ago", "2h ago").
 */
export function formatAgeLabel(ageSeconds) {
  if (!Number.isFinite(ageSeconds) || ageSeconds < 0) return null;
  if (ageSeconds < 60) return `${Math.round(ageSeconds)}s old`;
  if (ageSeconds < 3600) return `${Math.round(ageSeconds / 60)}m old`;
  return `${(ageSeconds / 3600).toFixed(1)}h old`;
}

/**
 * Evaluate prediction freshness against explicit configuration thresholds.
 */
export function classifyPredictionFreshness(
  generatedAt,
  { thresholds = null, nowMs = Date.now() } = {}
) {
  const tsMeta = formatTimestampWithTimezone(generatedAt);
  if (!tsMeta.isValid) {
    return {
      status: "unavailable",
      label: tsMeta.isMissing ? "Timestamp unavailable" : "Invalid timestamp",
      tone: "muted",
      ageSeconds: null,
      ageLabel: null,
    };
  }

  const cfg = normalizeFreshnessThresholds(thresholds);
  const deltaSec = (nowMs - tsMeta.epochMs) / 1000;

  if (deltaSec < -60) {
    return {
      status: "unavailable",
      label: "Invalid timestamp",
      tone: "amber",
      ageSeconds: null,
      ageLabel: "Future clock skew",
    };
  }

  const ageSeconds = Math.max(0, deltaSec);
  const ageLabel = formatAgeLabel(ageSeconds);

  if (ageSeconds > cfg.staleAfterSeconds) {
    return {
      status: "stale",
      label: "Stale prediction",
      tone: "red",
      ageSeconds,
      ageLabel,
    };
  }
  if (ageSeconds > cfg.recentMaxSeconds) {
    return {
      status: "older",
      label: "Older prediction",
      tone: "amber",
      ageSeconds,
      ageLabel,
    };
  }
  return {
    status: "recent",
    label: "Recently generated",
    tone: "teal",
    ageSeconds,
    ageLabel,
  };
}

/**
 * Never invent an unverified model source name when metadata omits it.
 */
export function resolvePredictionSource(modelName) {
  if (!modelName || typeof modelName !== "string" || !modelName.trim()) {
    return { label: "Unknown source", isKnown: false };
  }
  return { label: modelName.trim(), isKnown: true };
}
