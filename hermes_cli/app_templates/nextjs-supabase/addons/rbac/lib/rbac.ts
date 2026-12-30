import type { AppUser } from "./auth";
import { getUser } from "./auth";
import { db } from "./db";
import { RBAC_BOOTSTRAP_ADMIN } from "./rbac-config";

export interface PermissionOverride {
  permission: string;
  granted: boolean;
}

export interface EffectiveAccess {
  userId: string;
  displayName: string;
  roleCode: string | null;
  roleName: string;
  superUser: boolean;
  isActive: boolean;
  permissions: Set<string>;
  allowedScopes: string[];
}

export function computeEffectivePermissions(
  rolePermissions: string[],
  overrides: PermissionOverride[],
  superUser: boolean,
): Set<string> {
  const perms = new Set<string>(rolePermissions);
  for (const ov of overrides) {
    if (ov.granted) perms.add(ov.permission);
    else perms.delete(ov.permission);
  }
  if (superUser) perms.add("*");
  return perms;
}

export function isActiveSuperUser(access: EffectiveAccess | null): boolean {
  return Boolean(access && access.isActive && access.superUser);
}

export function hasPermission(access: EffectiveAccess | null, permission: string): boolean {
  if (!access || !access.isActive) return false;
  if (access.superUser || access.permissions.has("*")) return true;
  return access.permissions.has(permission);
}

export function isScopeAllowed(access: EffectiveAccess | null, scope: string): boolean {
  if (!access || !access.isActive) return false;
  if (access.superUser) return true;
  if (!scope || access.allowedScopes.length === 0) return true;
  return access.allowedScopes.includes(scope);
}

export function filterByScope<T extends Record<string, unknown>>(
  rows: T[],
  access: EffectiveAccess | null,
  field = "scope",
): T[] {
  if (!access || !access.isActive) return [];
  if (access.superUser || access.allowedScopes.length === 0) return rows;
  const allowed = new Set(access.allowedScopes);
  return rows.filter((row) => {
    const val = String(row[field] ?? "").trim();
    return !val || allowed.has(val);
  });
}

export function stripProtectedFields<T extends Record<string, unknown>>(
  rows: T[],
  access: EffectiveAccess | null,
  permission: string,
  fields: string[],
): T[] {
  if (hasPermission(access, permission)) return rows;
  const hidden = new Set(fields);
  return rows.map((row) => {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(row)) {
      if (!hidden.has(k)) out[k] = v;
    }
    return out as T;
  });
}

/**
 * Resolve the signed-in user to their effective in-app RBAC profile.
 * Auto-provisions on first visit: only the recorded bootstrap admin
 * (RBAC_BOOTSTRAP_ADMIN, the operator who scaffolded the app) is promoted
 * to super_user ('admin'); all other visitors start active with no role
 * until assigned one under /admin/access.
 */
export async function resolveAccess(user: AppUser | null): Promise<EffectiveAccess | null> {
  if (!user) return null;
  const pool = db();
  if (!pool) {
    return {
      userId: user.id,
      displayName: user.id,
      roleCode: null,
      roleName: "Unassigned",
      superUser: false,
      isActive: true,
      permissions: new Set(),
      allowedScopes: [],
    };
  }

  let rowRes = await pool.query(
    `SELECT u.aquarium_user_id, u.display_name, u.role_code, u.super_user, u.is_active,
            u.allowed_scopes, r.name AS role_name,
            r.default_permissions AS role_permissions, r.default_scopes AS role_scopes
     FROM rbac_users u
     LEFT JOIN rbac_roles r ON r.code = u.role_code
     WHERE u.aquarium_user_id = $1`,
    [user.id],
  );

  if (rowRes.rows.length === 0) {
    const isBootstrapAdmin = Boolean(RBAC_BOOTSTRAP_ADMIN && user.id === RBAC_BOOTSTRAP_ADMIN);
    await pool.query(
      `INSERT INTO rbac_users (aquarium_user_id, display_name, role_code, super_user, is_active, last_seen_at)
       VALUES ($1, $2, $3, $4, true, now())
       ON CONFLICT (aquarium_user_id) DO NOTHING`,
      [user.id, user.id, isBootstrapAdmin ? "admin" : null, isBootstrapAdmin],
    );
    rowRes = await pool.query(
      `SELECT u.aquarium_user_id, u.display_name, u.role_code, u.super_user, u.is_active,
              u.allowed_scopes, r.name AS role_name,
              r.default_permissions AS role_permissions, r.default_scopes AS role_scopes
       FROM rbac_users u
       LEFT JOIN rbac_roles r ON r.code = u.role_code
       WHERE u.aquarium_user_id = $1`,
      [user.id],
    );
  } else {
    pool
      .query(`UPDATE rbac_users SET last_seen_at = now() WHERE aquarium_user_id = $1`, [user.id])
      .catch(() => {});
  }

  const r = rowRes.rows[0];
  if (!r) return null;

  const ovRes = await pool.query(
    `SELECT permission, granted FROM rbac_user_permissions WHERE aquarium_user_id = $1`,
    [user.id],
  );
  const overrides: PermissionOverride[] = ovRes.rows.map((o) => ({
    permission: String(o.permission),
    granted: Boolean(o.granted),
  }));

  const rolePerms = Array.isArray(r.role_permissions) ? (r.role_permissions as string[]) : [];
  const userScopes = Array.isArray(r.allowed_scopes) ? (r.allowed_scopes as string[]) : [];
  const roleScopes = Array.isArray(r.role_scopes) ? (r.role_scopes as string[]) : [];
  const superUser = Boolean(r.super_user);

  return {
    userId: String(r.aquarium_user_id),
    displayName: String(r.display_name || user.id),
    roleCode: r.role_code ? String(r.role_code) : null,
    roleName: String(r.role_name || "Unassigned"),
    superUser,
    isActive: Boolean(r.is_active),
    permissions: computeEffectivePermissions(rolePerms, overrides, superUser),
    allowedScopes: userScopes.length > 0 ? userScopes : roleScopes,
  };
}

export async function requireAccess(
  permission?: string,
): Promise<{ access: EffectiveAccess | null; allowed: boolean; status: 200 | 401 | 403 }> {
  const access = await resolveAccess(await getUser());
  if (!access) return { access: null, allowed: false, status: 401 };
  if (!access.isActive) return { access, allowed: false, status: 403 };
  if (permission && !hasPermission(access, permission)) {
    return { access, allowed: false, status: 403 };
  }
  return { access, allowed: true, status: 200 };
}

export async function logAudit(
  userId: string,
  userName: string,
  resource: string,
  resourceId: string,
  action: string,
  details: Record<string, unknown> = {},
): Promise<void> {
  const pool = db();
  if (!pool) return;
  try {
    await pool.query(
      `INSERT INTO rbac_audit_logs (aquarium_user_id, user_name, resource, resource_id, action, details)
       VALUES ($1, $2, $3, $4, $5, $6::jsonb)`,
      [userId, userName, resource, resourceId, action, JSON.stringify(details)],
    );
    await pool.query(
      `UPDATE rbac_users SET last_seen_at = now(), last_action = $2 WHERE aquarium_user_id = $1`,
      [userId, `${resource}:${action}`],
    );
  } catch (e) {
    console.error("rbac audit log error:", (e as Error).message);
  }
}
