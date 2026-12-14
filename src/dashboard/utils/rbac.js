export const CANONICAL_ROLES = [
  "SUPER_ADMIN",
  "HOSPITAL_ADMIN",
  "ER_MANAGER",
  "DOCTOR",
  "NURSE",
  "DATA_ANALYST",
  "VIEWER",
];

export const PUBLIC_SIGNUP_ROLES = [
  "ER_MANAGER",
  "DOCTOR",
  "NURSE",
  "DATA_ANALYST",
  "VIEWER",
];

export const HOSPITAL_ASSIGNABLE_ROLES = [
  "ER_MANAGER",
  "DOCTOR",
  "NURSE",
  "DATA_ANALYST",
  "VIEWER",
];

const ROLE_ALIASES = {
  SUPER_ADMIN: "SUPER_ADMIN",
  ADMINISTRATOR: "SUPER_ADMIN",
  ADMIN: "SUPER_ADMIN",
  HOSPITAL_ADMIN: "HOSPITAL_ADMIN",
  HOSPITAL_ADMINISTRATOR: "HOSPITAL_ADMIN",
  ER_MANAGER: "ER_MANAGER",
  MANAGER: "ER_MANAGER",
  DOCTOR: "DOCTOR",
  PHYSICIAN: "DOCTOR",
  NURSE: "NURSE",
  CHARGE_NURSE: "NURSE",
  CLINICIAN: "NURSE",
  DATA_ANALYST: "DATA_ANALYST",
  ANALYST: "DATA_ANALYST",
  VIEWER: "VIEWER",
  USER: "VIEWER",
};

export const ROLE_DISPLAY_META = {
  SUPER_ADMIN: {
    label: "Super Admin",
    code: "SUPER_ADMIN",
    badgeClass: "bg-navy text-white",
    description: "System-wide administration, user management, role management and platform configuration.",
  },
  HOSPITAL_ADMIN: {
    label: "Hospital Admin",
    code: "HOSPITAL_ADMIN",
    badgeClass: "bg-blue/15 text-blue",
    description: "Hospital-level operational management, user oversight and hospital reporting.",
  },
  ER_MANAGER: {
    label: "ER Manager",
    code: "ER_MANAGER",
    badgeClass: "bg-teal-tint text-teal-dark",
    description: "Emergency department operations, patient-flow monitoring, crowd-risk monitoring and action management.",
  },
  DOCTOR: {
    label: "Doctor",
    code: "DOCTOR",
    badgeClass: "bg-blue-tint text-blue-dark",
    description: "Read-only access to relevant emergency department operational information and forecasts.",
  },
  NURSE: {
    label: "Nurse",
    code: "NURSE",
    badgeClass: "bg-teal/15 text-teal-dark",
    description: "Access to relevant patient-flow information, waiting-time monitoring and crowding information.",
  },
  DATA_ANALYST: {
    label: "Data Analyst",
    code: "DATA_ANALYST",
    badgeClass: "bg-amber-tint text-amber-dark",
    description: "Access to operational trends, ML evaluation reports, prediction analytics and model monitoring.",
  },
  VIEWER: {
    label: "Viewer",
    code: "VIEWER",
    badgeClass: "bg-bg text-navy-muted border border-border",
    description: "Read-only access to authorized dashboards and operational reports.",
  },
};

export const ACCOUNT_STATUS_META = {
  ACTIVE: {
    label: "Active",
    tone: "green",
    badgeClass: "bg-green-tint text-green border border-green/30",
  },
  SUSPENDED: {
    label: "Suspended",
    tone: "red",
    badgeClass: "bg-red-tint text-red border border-red/30",
  },
  DISABLED: {
    label: "Disabled",
    tone: "muted",
    badgeClass: "bg-bg text-navy-soft border border-border",
  },
};

export function normalizeRoleName(rawRole) {
  const cleaned = String(rawRole || "").trim().toUpperCase();
  return ROLE_ALIASES[cleaned] || "VIEWER";
}

export function getRoleDisplayMeta(rawRole) {
  const canon = normalizeRoleName(rawRole);
  return ROLE_DISPLAY_META[canon] || ROLE_DISPLAY_META.VIEWER;
}

export function getAccountStatusMeta(rawStatus) {
  const upper = String(rawStatus || "DISABLED").trim().toUpperCase();
  return ACCOUNT_STATUS_META[upper] || ACCOUNT_STATUS_META.DISABLED;
}

export function getAssignableRolesForActor(actorRole) {
  const canon = normalizeRoleName(actorRole);
  if (canon === "SUPER_ADMIN") return [...CANONICAL_ROLES];
  if (canon === "HOSPITAL_ADMIN") return [...HOSPITAL_ASSIGNABLE_ROLES];
  return [];
}

export function canActorManageTargetUser(actorUser, targetUser) {
  if (!actorUser || !targetUser) return false;
  if (actorUser.id === targetUser.id) return false;
  const actorCanon = normalizeRoleName(actorUser.role);
  const targetCanon = normalizeRoleName(targetUser.role);
  if (actorCanon === "SUPER_ADMIN") return true;
  if (actorCanon === "HOSPITAL_ADMIN") {
    return HOSPITAL_ASSIGNABLE_ROLES.includes(targetCanon);
  }
  return false;
}
