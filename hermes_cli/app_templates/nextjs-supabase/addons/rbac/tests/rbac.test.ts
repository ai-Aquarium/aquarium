import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import {
  computeEffectivePermissions,
  filterByScope,
  hasPermission,
  isActiveSuperUser,
  isScopeAllowed,
  stripProtectedFields,
  type EffectiveAccess,
} from "../lib/rbac";

function makeAccess(overrides: Partial<EffectiveAccess> = {}): EffectiveAccess {
  return {
    userId: "user-1",
    displayName: "Test User",
    roleCode: "editor",
    roleName: "Editor",
    superUser: false,
    isActive: true,
    permissions: new Set(["records:read", "records:write"]),
    allowedScopes: ["EAST", "WEST"],
    ...overrides,
  };
}

describe("RBAC engine", () => {
  it("combines role defaults with per-user grant and deny overrides", () => {
    const perms = computeEffectivePermissions(
      ["records:read", "records:write"],
      [
        { permission: "records:write", granted: false },
        { permission: "records:export", granted: true },
      ],
      false,
    );
    expect(perms.has("records:read")).toBe(true);
    expect(perms.has("records:write")).toBe(false);
    expect(perms.has("records:export")).toBe(true);
  });

  it("grants super_user wildcard access while denying inactive users", () => {
    const activeSuper = makeAccess({ superUser: true, permissions: new Set(["*"]) });
    expect(isActiveSuperUser(activeSuper)).toBe(true);
    expect(hasPermission(activeSuper, "admin:manage")).toBe(true);

    const inactiveSuper = makeAccess({ superUser: true, isActive: false, permissions: new Set(["*"]) });
    expect(isActiveSuperUser(inactiveSuper)).toBe(false);
    expect(hasPermission(inactiveSuper, "records:read")).toBe(false);
    expect(isActiveSuperUser(null)).toBe(false);
  });

  it("filters rows by allowed scopes and strips protected fields without permission", () => {
    const access = makeAccess({ allowedScopes: ["EAST"] });
    expect(isScopeAllowed(access, "EAST")).toBe(true);
    expect(isScopeAllowed(access, "NORTH")).toBe(false);

    const rows = [
      { id: 1, scope: "EAST", amount: 100 },
      { id: 2, scope: "NORTH", amount: 200 },
    ];
    expect(filterByScope(rows, access).map((r) => r.id)).toEqual([1]);
    expect(stripProtectedFields(rows, access, "records:price", ["amount"])).toEqual([
      { id: 1, scope: "EAST" },
      { id: 2, scope: "NORTH" },
    ]);
  });
});

function walkFiles(dir: string, filename: string): string[] {
  const out: string[] = [];
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walkFiles(full, filename));
    else if (entry.name === filename) out.push(full);
  }
  return out;
}

/**
 * Automated RBAC coverage check (runs inside `npm run test` / `npm run check`):
 * every non-public page and API route must enforce RBAC server-side rather than
 * relying solely on hiding navigation links.
 */
const PUBLIC_PAGES = new Set<string>(["page.tsx"]);
const PUBLIC_API_ROUTES = new Set<string>(["health/route.ts", "mcp/route.ts"]);

describe("RBAC server-side route coverage", () => {
  it("guards every non-public page server-side", () => {
    const appDir = path.resolve(__dirname, "../app");
    const uncovered: string[] = [];
    for (const file of walkFiles(appDir, "page.tsx")) {
      const rel = path.relative(appDir, file).replace(/\\/g, "/");
      if (PUBLIC_PAGES.has(rel)) continue;
      const src = fs.readFileSync(file, "utf8");
      const guarded =
        src.includes("ProtectedPage") ||
        src.includes("requireAccess") ||
        src.includes("resolveAccess");
      if (!guarded) uncovered.push(rel);
    }
    expect(uncovered).toEqual([]);
  });

  it("guards every non-public API route server-side", () => {
    const apiDir = path.resolve(__dirname, "../app/api");
    const uncovered: string[] = [];
    for (const file of walkFiles(apiDir, "route.ts")) {
      const rel = path.relative(apiDir, file).replace(/\\/g, "/");
      if (PUBLIC_API_ROUTES.has(rel)) continue;
      const src = fs.readFileSync(file, "utf8");
      const guarded = src.includes("requireAccess") || src.includes("resolveAccess");
      if (!guarded) uncovered.push(rel);
    }
    expect(uncovered).toEqual([]);
  });
});
