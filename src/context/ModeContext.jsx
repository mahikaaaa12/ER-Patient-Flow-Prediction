import React, { createContext, useContext, useEffect, useState } from "react";
import {
  MODE_STORAGE_KEY,
  resolveModeSwitchAction,
  resolveSafeMode,
} from "./modeHelpers";

const ModeContext = createContext({
  mode: "REAL", // "REAL" | "DEMO"
  setMode: () => {},
  toggleMode: () => {},
  requestToggleMode: () => {},
  confirmEnterDemo: () => {},
  cancelDemoConfirm: () => {},
  pendingDemoConfirm: false,
  isRealMode: true,
  isDemoMode: false,
});

export function ModeProvider({ children }) {
  const [mode, setModeState] = useState(() => {
    try {
      return resolveSafeMode(localStorage.getItem(MODE_STORAGE_KEY));
    } catch {
      return resolveSafeMode(null);
    }
  });
  const [pendingDemoConfirm, setPendingDemoConfirm] = useState(false);

  const setMode = (newMode) => {
    const safeMode = resolveSafeMode(newMode);
    setPendingDemoConfirm(false);
    setModeState(safeMode);
    try {
      localStorage.setItem(MODE_STORAGE_KEY, safeMode);
    } catch {
      // Ignore storage write errors
    }
  };

  const toggleMode = () => {
    setMode(mode === "REAL" ? "DEMO" : "REAL");
  };

  const requestToggleMode = () => {
    if (resolveModeSwitchAction(mode) === "confirm_demo") {
      setPendingDemoConfirm(true);
    } else {
      setMode("REAL");
    }
  };

  const confirmEnterDemo = () => {
    setMode("DEMO");
  };

  const cancelDemoConfirm = () => {
    setPendingDemoConfirm(false);
  };

  // Keep mode synchronized across multiple browser tabs
  useEffect(() => {
    function handleStorageChange(event) {
      if (event.key === MODE_STORAGE_KEY) {
        const nextMode = resolveSafeMode(event.newValue);
        setPendingDemoConfirm(false);
        setModeState((prev) => (prev === nextMode ? prev : nextMode));
      }
    }
    window.addEventListener("storage", handleStorageChange);
    return () => window.removeEventListener("storage", handleStorageChange);
  }, []);

  const value = {
    mode,
    setMode,
    toggleMode,
    requestToggleMode,
    confirmEnterDemo,
    cancelDemoConfirm,
    pendingDemoConfirm,
    isRealMode: mode === "REAL",
    isDemoMode: mode === "DEMO",
  };

  return <ModeContext.Provider value={value}>{children}</ModeContext.Provider>;
}

export function useMode() {
  return useContext(ModeContext);
}
