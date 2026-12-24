/**
 * GET /api/apps/auth — Caddy `forward_auth` target for local apps
 * (FG-33 P8-1 1.5, decision 4: `/apps/<slug>/` prod, `/apps-dev/<slug>/` dev).
 *
 * Caddy calls this for every request to an app instance, forwarding the
 * browser's headers plus `X-Forwarded-Uri` and `X-Aquarium-App:
 * <slug>/<mode>` (set by the instance block, so the slug checked here is the
 * one Caddy routes to). A 2xx answer carries `X-Aquarium-Principal`, which
 * Caddy copies onto the proxied request; any other answer goes back to the
 * browser as-is. Caddy refuses this path from the outside, so only the
 * forward_auth subrequest reaches it.
 *
 *   404 not an app path / no such local app the visitor may read
 *   403 a request one app's page made to another app (guard.ts)
 *   401 / 302 → /login when signed out (302 for page navigations)
 *   503 front door not configured, or the registry is unreachable; or, on a
 *       dev page visit, a "Starting…" page that reloads until the preview
 *       answers (an idle stop is undone on the next visit, decision 7)
 */
import { resolveAppAccess } from "@/lib/apps/access";
import { guardAppRequest } from "@/lib/apps/guard";
import { parseAppPath } from "@/lib/apps/paths";
import {
  APP_TICKET_HEADER,
  appAudience,
  appsTicketSecret,
  mintAppTicket,
} from "@/lib/apps/ticket";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { getT } from "@/i18n/server";
import { HermesApiError, type HermesApiClient } from "@/lib/api/client";

export const dynamic = "force-dynamic";

function reply(status: number, body: string, headers: Record<string, string> = {}): Response {
  return new Response(body, {
    status,
    headers: {
      "content-type": "text/plain; charset=utf-8",
      "cache-control": "no-store",
      ...headers,
    },
  });
}

function isNavigation(request: Request): boolean {
  return request.headers.get("sec-fetch-mode") === "navigate";
}

function signedOut(request: Request): Response {
  if (isNavigation(request)) return reply(302, "", { location: "/login" });
  return reply(401, "Sign in to continue.");
}

const RELOAD_SECONDS = 2;

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

async function waitPage(
  kind: "starting" | "held" | "failed" | "full" | "unbuilt",
  name?: string,
): Promise<Response> {
  const t = await getT("tools");
  const reload = kind === "starting";
  const title = escapeHtml(t(`preview.${kind}.title`));
  const body = escapeHtml(t(`preview.${kind}.body`));
  // The preview's own page in Tools: its actions act on the dev copy.
  const manage = name
    ? `<p><a href="/tools/${encodeURIComponent(name)}?mode=dev">${escapeHtml(t("preview.manage"))}</a></p>`
    : "";
  const html =
    `<!doctype html><html><head><meta charset="utf-8">` +
    `<meta name="viewport" content="width=device-width, initial-scale=1">` +
    (reload ? `<meta http-equiv="refresh" content="${RELOAD_SECONDS}">` : "") +
    `<title>${title}</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;` +
    `font:16px/1.5 system-ui,sans-serif;background:#f7f7f8;color:#1f2328}` +
    `main{max-width:28rem;padding:2rem;text-align:center}h1{font-size:1.25rem;margin:0 0 .5rem}` +
    `p{margin:0;color:#57606a}</style></head>` +
    `<body><main role="status" aria-live="polite"><h1>${title}</h1><p>${body}</p>${manage}</main></body></html>`;
  return reply(503, html, {
    "content-type": "text/html; charset=utf-8",
    ...(reload ? { refresh: String(RELOAD_SECONDS), "retry-after": String(RELOAD_SECONDS) } : {}),
  });
}

/** A page visit to a dev preview wakes it; null lets the visit through. */
async function wakePreview(client: HermesApiClient, name: string): Promise<Response | null> {
  try {
    const { state } = await client.wakeTool(name);
    if (state === "starting") return waitPage("starting");
    if (state === "stopped") return waitPage("held", name);
    if (state === "failed") return waitPage("failed", name);
    if (state === "no_release") return waitPage("unbuilt");
    return null;
  } catch (error) {
    if (error instanceof HermesApiError && error.status === 409) return waitPage("full");
    return null;
  }
}

export async function GET(request: Request): Promise<Response> {
  const target = parseAppPath(request.headers.get("x-forwarded-uri") ?? "");
  if (!target || request.headers.get("x-aquarium-app") !== appAudience(target.slug, target.mode)) {
    return reply(404, "Not found.");
  }
  const verdict = guardAppRequest(target, request.headers);
  if (!verdict.ok) return reply(403, "Forbidden.");

  const principal = await getPrincipal();
  if (!principal) return signedOut(request);
  const master = appsTicketSecret();
  if (!master) return reply(503, "Local apps are not configured on this box.");

  const client = await apiClientForRequest();
  const access = await resolveAppAccess(
    client,
    principal,
    target.slug,
    target.mode,
  );
  if (access.status === "unauthenticated") return signedOut(request);
  if (access.status === "not_found") return reply(404, "Not found.");
  if (access.status === "unavailable") return reply(503, "The app registry is unavailable.");
  if (target.mode === "dev" && isNavigation(request)) {
    const waiting = await wakePreview(client, access.tool.name);
    if (waiting) return waiting;
    try {
      await client.recordToolOpened(access.tool.name);
    } catch {
      // Best-effort: never block opening the preview if recording fails.
    }
  }

  return reply(200, "", {
    [APP_TICKET_HEADER]: mintAppTicket(principal, target.slug, target.mode, master),
  });
}
