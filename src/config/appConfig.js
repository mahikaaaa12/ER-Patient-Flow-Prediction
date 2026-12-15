const metaEnv = import.meta.env || {};
const rawApiUrl = metaEnv.VITE_API_BASE_URL;
const rawChatbotUrl = metaEnv.VITE_CHATBOT_API_URL;

function parsePositiveSeconds(rawVal, fallbackSec) {
  const num = Number(rawVal);
  return Number.isFinite(num) && num > 0 ? Math.floor(num) : fallbackSec;
}

function getProductionFallbackUrl(service = "backend") {
  if (typeof window !== "undefined" && window.location) {
    const hostname = window.location.hostname;
    if (hostname.includes("onrender.com")) {
      return service === "chatbot"
        ? "https://erflow-chatbot.onrender.com"
        : "https://erflow-backend.onrender.com";
    }
  }
  return service === "chatbot"
    ? "https://erflow-chatbot.onrender.com"
    : "https://erflow-backend.onrender.com";
}

const defaultApiBase = metaEnv.DEV
  ? "http://localhost:8000"
  : getProductionFallbackUrl("backend");

const defaultChatbotBase = metaEnv.DEV
  ? "http://localhost:8001"
  : getProductionFallbackUrl("chatbot");

const recentMaxSeconds = parsePositiveSeconds(metaEnv.VITE_PREDICTION_RECENT_SECONDS, 300);
const olderMaxSeconds = Math.max(
  recentMaxSeconds,
  parsePositiveSeconds(metaEnv.VITE_PREDICTION_OLDER_SECONDS, 900)
);
const staleAfterSeconds = Math.max(
  olderMaxSeconds,
  parsePositiveSeconds(metaEnv.VITE_PREDICTION_STALE_SECONDS, olderMaxSeconds)
);

function normalizeConfiguredBaseUrl(rawVal, fallbackUrl) {
  const trimmed = typeof rawVal === "string" ? rawVal.trim() : "";
  if (!trimmed) {
    return fallbackUrl.replace(/\/+$/, "");
  }
  if (trimmed === "/") {
    return "";
  }
  return trimmed.replace(/\/+$/, "");
}

const useSameOriginProxy = String(metaEnv.VITE_USE_SAME_ORIGIN_PROXY || "").trim().toLowerCase() === "true";

export const APP_CONFIG = {
  apiBaseUrl: useSameOriginProxy ? "" : normalizeConfiguredBaseUrl(rawApiUrl, defaultApiBase),
  chatbotApiUrl: useSameOriginProxy ? "" : normalizeConfiguredBaseUrl(rawChatbotUrl, defaultChatbotBase),
  defaultMode: metaEnv.VITE_ERFLOW_APP_MODE || "REAL", // "REAL" | "DEMO"
  freshnessThresholds: {
    recentMaxSeconds,
    olderMaxSeconds,
    staleAfterSeconds,
  },
};
