import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { erflowApi } from "../services/api";
import { isAbortError } from "../services/apiError";
import { useAuth } from "./AuthContext";
import { useMode } from "./ModeContext";
import { buildModelInfoRecord } from "../dashboard/utils/modelStatus";

const INITIAL_REGISTRY_STATE = {
  health: null,
  manifestModels: {},
  monitoringModels: {},
  manifestVerified: null,
  manifestVersion: null,
  lastLoadedAt: null,
  chatbotHealth: null,
  chatbotError: null,
  loading: false,
  error: null,
  restrictedByRbac: false,
  lastCheckedAt: null,
};

const ModelMetadataContext = createContext({
  ...INITIAL_REGISTRY_STATE,
  canViewDetailedMonitoring: false,
  refreshModelRegistry: async () => {},
  getModelInfo: () => null,
});

export function ModelMetadataProvider({ children }) {
  const { isAuthenticated, status: authStatus, hasAnyPermission } = useAuth();
  const { isRealMode } = useMode();
  const canViewDetailedMonitoring = hasAnyPermission(["monitoring:view", "monitoring:admin_view"]);

  const [registryState, setRegistryState] = useState(INITIAL_REGISTRY_STATE);
  const controllerRef = useRef(null);
  const activeModeRef = useRef(isRealMode);
  activeModeRef.current = isRealMode;

  const refreshModelRegistry = useCallback(async () => {
    if (controllerRef.current) {
      controllerRef.current.abort();
    }

    if (!activeModeRef.current) {
      setRegistryState({
        ...INITIAL_REGISTRY_STATE,
        lastCheckedAt: new Date().toISOString(),
      });
      return;
    }

    const controller = new AbortController();
    controllerRef.current = controller;
    setRegistryState((prev) => ({ ...prev, loading: true, error: null }));

    try {
      const healthPromise = erflowApi
        .checkHealth({ signal: controller.signal })
        .catch((err) => {
          if (isAbortError(err)) throw err;
          return { __healthError: err.message || "Health endpoint unavailable" };
        });

      const canFetchDetailed = Boolean(isAuthenticated && canViewDetailedMonitoring);

      const metadataPromise = canFetchDetailed
        ? erflowApi.getModelsMetadata({ signal: controller.signal }).catch((err) => {
            if (isAbortError(err)) throw err;
            return { __metaError: err.message || "Model metadata endpoint unavailable", status: err.status };
          })
        : Promise.resolve(null);

      const monitoringPromise = canFetchDetailed
        ? erflowApi.getMonitoringReport({ signal: controller.signal }).catch((err) => {
            if (isAbortError(err)) throw err;
            return { __monError: err.message || "Monitoring endpoint unavailable", status: err.status };
          })
        : Promise.resolve(null);

      // Independent auxiliary chatbot health probe; never blocks or degrades main backend ML health
      const chatbotPromise = erflowApi
        .checkChatbotHealth({ signal: controller.signal })
        .catch((err) => {
          if (isAbortError(err)) throw err;
          return { __chatbotError: err.message || "Chatbot service unavailable" };
        });

      const [healthRes, metaRes, monRes, chatbotRes] = await Promise.all([
        healthPromise,
        metadataPromise,
        monitoringPromise,
        chatbotPromise,
      ]);

      if (controller.signal.aborted || !activeModeRef.current) {
        return;
      }

      const validHealth = healthRes && !healthRes.__healthError ? healthRes : null;
      const validMeta = metaRes && !metaRes.__metaError ? metaRes : null;
      const validMon = monRes && !monRes.__monError ? monRes : null;
      const validChatbot = chatbotRes && !chatbotRes.__chatbotError ? chatbotRes : null;

      const combinedError =
        healthRes?.__healthError ||
        metaRes?.__metaError ||
        monRes?.__monError ||
        null;

      setRegistryState({
        health: validHealth,
        manifestModels: validMeta?.models || {},
        monitoringModels: validMon?.models || validHealth?.monitoring || {},
        manifestVerified:
          validMeta?.manifest_verified ??
          validMon?.manifest_verified ??
          validHealth?.manifest_verified ??
          null,
        manifestVersion:
          validMeta?.manifest_version ||
          validMon?.manifest_version ||
          validHealth?.manifest_version ||
          null,
        lastLoadedAt:
          validMeta?.last_loaded_at ||
          validMon?.last_loaded_at ||
          validHealth?.last_loaded_at ||
          null,
        chatbotHealth: validChatbot,
        chatbotError: chatbotRes?.__chatbotError || null,
        loading: false,
        error: validHealth || validMeta || validMon ? combinedError : (combinedError || "Model metadata unavailable"),
        restrictedByRbac: !canViewDetailedMonitoring || metaRes?.status === 403 || monRes?.status === 403,
        lastCheckedAt: new Date().toISOString(),
      });
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      setRegistryState((prev) => ({
        ...prev,
        loading: false,
        error: err.message || "Failed to fetch model registry state",
        lastCheckedAt: new Date().toISOString(),
      }));
    }
  }, [isAuthenticated, canViewDetailedMonitoring]);

  useEffect(() => {
    if (authStatus === "loading") return undefined;
    if (!isRealMode) {
      if (controllerRef.current) {
        controllerRef.current.abort();
      }
      setRegistryState({
        ...INITIAL_REGISTRY_STATE,
        lastCheckedAt: new Date().toISOString(),
      });
      return undefined;
    }

    refreshModelRegistry();
    const intervalId = setInterval(() => {
      if (activeModeRef.current) {
        refreshModelRegistry();
      }
    }, 30000);

    return () => {
      clearInterval(intervalId);
      if (controllerRef.current) {
        controllerRef.current.abort();
      }
    };
  }, [authStatus, isRealMode, isAuthenticated, canViewDetailedMonitoring, refreshModelRegistry]);

  const getModelInfo = useCallback(
    (identifier, { predictionPayload = null, predictionMeta = null } = {}) =>
      buildModelInfoRecord({
        identifier,
        registryState,
        predictionPayload,
        predictionMeta,
        isDemoMode: !isRealMode,
        canViewDetailedMonitoring,
      }),
    [registryState, isRealMode, canViewDetailedMonitoring]
  );

  const value = useMemo(
    () => ({
      ...registryState,
      canViewDetailedMonitoring,
      refreshModelRegistry,
      getModelInfo,
    }),
    [registryState, canViewDetailedMonitoring, refreshModelRegistry, getModelInfo]
  );

  return (
    <ModelMetadataContext.Provider value={value}>
      {children}
    </ModelMetadataContext.Provider>
  );
}

export function useModelMetadata() {
  return useContext(ModelMetadataContext);
}
