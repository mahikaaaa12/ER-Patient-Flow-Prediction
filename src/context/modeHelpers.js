import { APP_CONFIG } from "../config/appConfig.js";

export const MODE_STORAGE_KEY = "erflow_app_mode";

export function resolveSafeMode(rawMode) {
  if (rawMode === "REAL" || rawMode === "DEMO") return rawMode;
  return APP_CONFIG.defaultMode === "DEMO" ? "DEMO" : "REAL";
}

/**
 * Determine whether switching mode should require explicit operator confirmation.
 * Switching REAL -> DEMO enters simulated data and requires confirmation;
 * returning DEMO -> REAL switches immediately.
 */
export function resolveModeSwitchAction(currentMode) {
  return resolveSafeMode(currentMode) === "REAL" ? "confirm_demo" : "switch_to_real";
}

/**
 * Determine authoritative mode provenance without inferring REAL merely from HTTP success.
 */
export function resolveAuthoritativeMode({ appMode = "REAL", responseMode = null, isDemoPayload = false } = {}) {
  const normalizedApp = appMode === "DEMO" ? "DEMO" : "REAL";
  const normalizedResp =
    responseMode === "DEMO" || responseMode === "demo"
      ? "DEMO"
      : responseMode === "REAL" || responseMode === "real"
        ? "REAL"
        : null;

  const isMismatch =
    (normalizedApp === "REAL" && (isDemoPayload || normalizedResp === "DEMO")) ||
    (normalizedApp === "DEMO" && normalizedResp === "REAL");

  if (normalizedApp === "DEMO") {
    return {
      displayMode: "DEMO",
      isMismatch,
      label: "DEMO",
      pathwayLabel: "Simulated Demonstration Data",
    };
  }

  return {
    displayMode: isMismatch ? "DEMO" : "REAL",
    isMismatch,
    label: isMismatch ? "DEMO" : "REAL",
    pathwayLabel:
      isMismatch
        ? "Simulated Payload Blocked in REAL Context"
        : normalizedResp === "REAL"
          ? "Real-Data Operating Pathway (Verified)"
          : "Real-Data Operating Pathway",
  };
}
