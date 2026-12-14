import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import {
  erflowApi,
  setActiveFacilityHeader,
  setAuthExpiredHandler,
  setInMemoryCsrfToken,
} from "../services/api";
import { clearPredictionCache } from "./predictionCache";
import { normalizeRoleName } from "../dashboard/utils/rbac";

const AuthContext = createContext({
  user: null,
  status: "unauthenticated", // "loading" | "authenticated" | "unauthenticated"
  isAuthenticated: false,
  isAdmin: false,
  isSuperAdmin: false,
  isHospitalAdmin: false,
  permissions: [],
  facilities: [],
  availableHospitals: [],
  activeFacilityId: null,
  setActiveFacilityId: () => {},
  hasPermission: () => false,
  hasAnyPermission: () => false,
  hasRole: () => false,
  registrationEnabled: true,
  passwordMinLength: 12,
  authServiceStatus: "UNKNOWN",
  authError: null,
  login: async () => {},
  register: async () => {},
  logout: async () => {},
  refreshUser: async () => {},
  clearAuthError: () => {},
});

function pickDefaultFacility(userObj) {
  const facs = Array.isArray(userObj?.facilities) ? userObj.facilities : [];
  const primary = facs.find((f) => f.is_primary && f.is_active !== false);
  return primary?.id || facs[0]?.id || null;
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [status, setStatus] = useState("loading");
  const [activeFacilityId, setActiveFacilityIdState] = useState(null);
  const [registrationEnabled, setRegistrationEnabled] = useState(true);
  const [availableHospitals, setAvailableHospitals] = useState([]);
  const [passwordMinLength, setPasswordMinLength] = useState(12);
  const [authServiceStatus, setAuthServiceStatus] = useState("UNKNOWN");
  const [authError, setAuthError] = useState(null);

  const setActiveFacilityId = useCallback((facId) => {
    setActiveFacilityIdState(facId || null);
    setActiveFacilityHeader(facId || null);
  }, []);

  const syncUserSession = useCallback(
    (nextUser) => {
      setUser(nextUser);
      setStatus("authenticated");
      const allowedIds = (nextUser?.facilities || []).map((f) => f.id);
      setActiveFacilityIdState((prev) => {
        const chosen = prev && allowedIds.includes(prev) ? prev : pickDefaultFacility(nextUser);
        setActiveFacilityHeader(chosen);
        return chosen;
      });
    },
    []
  );

  const handleSessionCleared = useCallback(() => {
    setUser(null);
    setStatus("unauthenticated");
    setActiveFacilityIdState(null);
    setInMemoryCsrfToken(null);
    setActiveFacilityHeader(null);
    try {
      if (typeof sessionStorage !== "undefined") {
        clearPredictionCache(sessionStorage);
      }
    } catch {
      // ignore storage cleanup errors
    }
  }, []);

  useEffect(() => {
    setAuthExpiredHandler(handleSessionCleared);
    return () => setAuthExpiredHandler(null);
  }, [handleSessionCleared]);

  const bootstrapSession = useCallback(async () => {
    setStatus("loading");
    try {
      const cfg = await erflowApi.getAuthConfig().catch(() => null);
      if (cfg) {
        setAuthServiceStatus("AVAILABLE");
        setRegistrationEnabled(Boolean(cfg.registration_enabled));
        if (Array.isArray(cfg.hospitals)) {
          setAvailableHospitals(cfg.hospitals);
        }
        if (cfg.password_min_length) {
          setPasswordMinLength(cfg.password_min_length);
        }
      } else {
        setAuthServiceStatus("UNAVAILABLE");
      }
      const me = await erflowApi.getCurrentUser();
      if (me?.authenticated && me?.user) {
        syncUserSession(me.user);
      } else {
        handleSessionCleared();
      }
    } catch {
      handleSessionCleared();
    }
  }, [handleSessionCleared, syncUserSession]);

  useEffect(() => {
    bootstrapSession();
  }, [bootstrapSession]);

  const login = useCallback(
    async (email, password) => {
      setAuthError(null);
      try {
        const data = await erflowApi.login(email, password);
        syncUserSession(data.user);
        return data.user;
      } catch (err) {
        setAuthError(err?.message || "Invalid email or password.");
        throw err;
      }
    },
    [syncUserSession]
  );

  const register = useCallback(
    async (fullName, email, password, onboardingDetails = {}) => {
      setAuthError(null);
      try {
        const data = await erflowApi.register(fullName, email, password, onboardingDetails);
        if (data?.authenticated && data?.user) {
          syncUserSession(data.user);
          return { authenticated: true, user: data.user };
        }
        throw new Error("Registration did not establish an authenticated session.");
      } catch (err) {
        setAuthError(err?.message || "Registration failed. Please verify your details.");
        throw err;
      }
    },
    [syncUserSession]
  );

  const logout = useCallback(async () => {
    try {
      await erflowApi.logout();
    } catch {
      // Clear local client state even if backend cookie already expired
    } finally {
      handleSessionCleared();
    }
  }, [handleSessionCleared]);

  const refreshUser = useCallback(async () => {
    const me = await erflowApi.getCurrentUser();
    if (me?.authenticated && me?.user) {
      syncUserSession(me.user);
      return me.user;
    }
    handleSessionCleared();
    return null;
  }, [handleSessionCleared, syncUserSession]);

  const permissions = useMemo(
    () => (Array.isArray(user?.permissions) ? user.permissions : []),
    [user]
  );
  const facilities = useMemo(
    () => (Array.isArray(user?.facilities) ? user.facilities : []),
    [user]
  );

  const hasPermission = useCallback(
    (perm) => {
      if (!perm) return true;
      return permissions.includes(perm);
    },
    [permissions]
  );

  const hasAnyPermission = useCallback(
    (perms) => {
      if (!perms || perms.length === 0) return true;
      return perms.some((p) => permissions.includes(p));
    },
    [permissions]
  );

  const hasRole = useCallback(
    (...roles) => {
      const current = normalizeRoleName(user?.role);
      return roles.some((r) => normalizeRoleName(r) === current);
    },
    [user]
  );

  const canonRole = user ? normalizeRoleName(user.role) : null;
  const isSuperAdmin = canonRole === "SUPER_ADMIN";
  const isHospitalAdmin = canonRole === "HOSPITAL_ADMIN";

  const value = useMemo(
    () => ({
      user,
      status,
      isAuthenticated: status === "authenticated" && Boolean(user),
      isAdmin: isSuperAdmin || isHospitalAdmin,
      isSuperAdmin,
      isHospitalAdmin,
      permissions,
      facilities,
      availableHospitals,
      activeFacilityId,
      setActiveFacilityId,
      hasPermission,
      hasAnyPermission,
      hasRole,
      registrationEnabled,
      passwordMinLength,
      authServiceStatus,
      authError,
      login,
      register,
      logout,
      refreshUser,
      clearAuthError: () => setAuthError(null),
    }),
    [
      user,
      status,
      isSuperAdmin,
      isHospitalAdmin,
      permissions,
      facilities,
      availableHospitals,
      activeFacilityId,
      setActiveFacilityId,
      hasPermission,
      hasAnyPermission,
      hasRole,
      registrationEnabled,
      passwordMinLength,
      authServiceStatus,
      authError,
      login,
      register,
      logout,
      refreshUser,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  return useContext(AuthContext);
}
