/**
 * Every BFF route under `src/app/api/**\/route.ts` says who may call it
 * (security review F2). `route-roles.json` maps "<METHOD> <route>" to:
 *
 * - `public`    — no sign-in (login, invitations, service worker, survey)
 * - `internal`  — called by the Python side with a shared secret
 * - `signed-in` — any signed-in user; the Python API scopes data to them
 * - `admin`     — owner or admin only (checked here, before proxying)
 * - `owner`     — owner only
 * - `skill:<action>` — Settings → Skills permissions (`use`, `view`,
 *   `agent_edit`, `manage`, `lab`): the handler calls
 *   `requireSkillPermission("<action>", …)` before proxying
 *
 * A new route (or a new method on an existing route) that is not in the table
 * fails this test, and a route labelled admin/owner must call the matching
 * check in its own handler body.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join, relative, sep } from "node:path";

import { describe, expect, it } from "vitest";

import { SKILL_ACTIONS, type SkillAction } from "@/lib/skills/permissions";

import table from "./route-roles.json";

type Role = "public" | "internal" | "signed-in" | "admin" | "owner" | `skill:${SkillAction}`;

const ROLE_CHECKS: Record<Role, string[]> = {
  ...(Object.fromEntries(
    SKILL_ACTIONS.map((a) => [`skill:${a}`, [`requireSkillPermission("${a}",`]]),
  ) as Record<`skill:${SkillAction}`, string[]>),
  public: [],
  internal: ["verifyAppPushSecret("],
  "signed-in": [
    "getPrincipal(",
    "requirePrincipal(",
    "apiClientForRequest(",
    "withPrincipal(",
    "requireEnrolled(",
  ],
  admin: ["canAdminister(", "canManageTools(", "requireMemberAdmin("],
  owner: ["requireMemberOwner("],
};

/**
 * Entries added ahead of the sibling FG-33 P8-2 PRs that build these routes
 * (2.7 secrets form, 2.10 Settings → apps), so either PR can merge first.
 * Only "no such route" is tolerated for them; drop a key once its route lands.
 */
export const PENDING_SIBLING_ROUTES = new Set([
  "GET /api/tools/apps/[name]/secrets",
  "PUT /api/tools/apps/[name]/secrets",
  "DELETE /api/tools/apps/[name]/secrets",
  "GET /api/settings/apps/limits",
  "PUT /api/settings/apps/limits",
  "GET /api/settings/apps/storage",
  "PUT /api/settings/apps/storage",
  "GET /api/settings/apps/github",
  "PUT /api/settings/apps/github",
  "DELETE /api/settings/apps/github",
]);

const API_DIR = join(__dirname, "..", "..", "app", "api");
const METHOD_RE =
  /export (?:async )?function (GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b/g;

/** "<METHOD> /api/..." -> that handler's source, for one route file. */
export function handlersIn(route: string, source: string): Map<string, string> {
  const found = [...source.matchAll(METHOD_RE)];
  const out = new Map<string, string>();
  found.forEach((m, i) => {
    const end = i + 1 < found.length ? found[i + 1].index : source.length;
    out.set(`${m[1]} ${route}`, source.slice(m.index, end));
  });
  if (/export const (GET|POST|PUT|PATCH|DELETE)\b/.test(source)) {
    out.set(`UNPARSEABLE ${route}`, source);
  }
  return out;
}

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory()
      ? walk(join(dir, e.name))
      : e.name === "route.ts"
        ? [join(dir, e.name)]
        : [],
  );
}

function allHandlers(): Map<string, string> {
  const out = new Map<string, string>();
  for (const file of walk(API_DIR)) {
    const rel = relative(API_DIR, file).split(sep).slice(0, -1).join("/");
    const route = rel ? `/api/${rel}` : "/api";
    for (const [k, v] of handlersIn(route, readFileSync(file, "utf8"))) {
      out.set(k, v);
    }
  }
  return out;
}

/** Problems with ``handlers`` against ``roles``; empty when all is declared. */
export function routeRoleProblems(
  handlers: Map<string, string>,
  roles: Record<string, string>,
): string[] {
  const problems: string[] = [];
  for (const [key, body] of handlers) {
    const role = roles[key] as Role | undefined;
    if (!role || !(role in ROLE_CHECKS)) {
      problems.push(`${key}: no role in route-roles.json`);
      continue;
    }
    const checks = ROLE_CHECKS[role];
    if (checks.length && !checks.some((c) => body.includes(c))) {
      problems.push(`${key}: labelled ${role} but calls none of ${checks.join(", ")}`);
    }
  }
  for (const key of Object.keys(roles)) {
    if (!handlers.has(key) && !PENDING_SIBLING_ROUTES.has(key)) problems.push(`${key}: in route-roles.json but no such route`);
  }
  return problems;
}

const roles = table as Record<string, string>;

describe("agent-home BFF route roles", () => {
  it("gates every Skills route by its Skills permission", () => {
    // Mirrors the Python gates (`route_roles.SKILLS_*`); browsing the hub is sign-in only.
    for (const [key, role] of Object.entries(roles)) {
      if (!key.includes(" /api/skills")) continue;
      const lab = /\/api\/skills\/(usage|versions|improve|create)/.test(key);
      const view = /^GET \/api\/skills(\/content|\/library)?$/.test(key);
      const browse = /^GET \/api\/skills\/hub\/(sources|search|browse|preview|scan)$/.test(key);
      // Which skills an Agent Profile has is owner/admin-only, like Agent Profiles.
      const profileSkills = /^POST \/api\/skills\/library\//.test(key);
      expect(role, key).toBe(
        profileSkills ? "admin" : browse ? "signed-in" : lab ? "skill:lab" : view ? "skill:view" : "skill:manage",
      );
    }
  });

  it("fails when a Skills route checks a different permission", () => {
    const handlers = new Map([
      ["PUT /api/skills/toggle", 'export async function PUT() { await requireSkillPermission("view", p); }'],
    ]);
    expect(routeRoleProblems(handlers, { "PUT /api/skills/toggle": "skill:manage" })).toEqual([
      'PUT /api/skills/toggle: labelled skill:manage but calls none of requireSkillPermission("manage",',
    ]);
  });

  it("every route.ts handler declares who may call it", () => {
    expect(routeRoleProblems(allHandlers(), roles)).toEqual([]);
  });

  it("fails for a new route with no role (proof the check is fail-closed)", () => {
    const handlers = allHandlers();
    handlers.set(
      "POST /api/brand-new-setting",
      "export async function POST() { return client.setEnvVar('K', 'V'); }",
    );
    expect(routeRoleProblems(handlers, roles)).toEqual([
      "POST /api/brand-new-setting: no role in route-roles.json",
    ]);
  });

  it("fails when an admin route loses its role check", () => {
    const handlers = new Map([
      [
        "POST /api/models/provider-key",
        "export async function POST() { const p = await getPrincipal(); }",
      ],
    ]);
    expect(
      routeRoleProblems(handlers, { "POST /api/models/provider-key": "admin" }),
    ).toEqual([
      "POST /api/models/provider-key: labelled admin but calls none of canAdminister(, canManageTools(, requireMemberAdmin(",
    ]);
  });

  it("tolerates only the listed sibling routes being absent", () => {
    expect(
      routeRoleProblems(new Map(), {
        "PUT /api/tools/apps/[name]/secrets": "signed-in",
        "PUT /api/tools/apps/[name]/nope": "signed-in",
      }),
    ).toEqual(["PUT /api/tools/apps/[name]/nope: in route-roles.json but no such route"]);
  });

  it("keeps the FG-33 Settings → apps routes owner/admin only", () => {
    for (const key of PENDING_SIBLING_ROUTES) {
      if (key.includes("/api/settings/apps/")) expect(roles[key], key).toBe("admin");
    }
  });

  it("keeps the settings that change the whole profile owner/admin only", () => {
    for (const key of [
      "POST /api/models/provider-key",
      "DELETE /api/models/provider-key",
      "POST /api/models/set",
      "POST /api/models/test",
      "DELETE /api/tools/mcp/[name]",
      "PUT /api/access/roles/[role]",
      "GET /api/access/skills",
      "PUT /api/access/skills/[role]",
    ]) {
      expect(roles[key], key).toBe("admin");
    }
  });
});
