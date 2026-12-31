const APP_FILE_ROUTE_RE =
  /^(\/api\/files\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/content|\/view\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i;

/**
 * Strip the origin from an absolute URL pointing at this app's own UUID-keyed
 * `/api/files/<uuid>/content` or `/view/<uuid>` routes so mistyped agent
 * hostnames (e.g. `leolai` vs `leolau`) or domain changes still open on the
 * current origin. Unrelated URLs are returned unchanged.
 */
export function normalizeAppFileHref(href: string | null | undefined): string | null | undefined {
  if (!href || !/^https?:\/\//i.test(href)) return href;
  try {
    const parsed = new URL(href);
    if (APP_FILE_ROUTE_RE.test(parsed.pathname)) {
      return `${parsed.pathname}${parsed.search}`;
    }
  } catch {
    // leave malformed hrefs alone
  }
  return href;
}

/**
 * `rel` for a link that opens in a new tab.
 *
 * Same-origin links must keep their Referer: agent-home's middleware refuses
 * same-origin `/api/` requests that arrive without one (lib/apps/guard.ts),
 * so `noreferrer` on a file route makes "Open" fail with `missing_referer`.
 * Links to other sites keep `noreferrer` so our URLs don't leak to them.
 */
export function newTabRel(href: string | null | undefined): string {
  if (!href) return "noopener noreferrer";
  if (href.startsWith("/") && !href.startsWith("//")) return "noopener";
  if (typeof window !== "undefined") {
    try {
      if (new URL(href, window.location.href).origin === window.location.origin) {
        return "noopener";
      }
    } catch {
      // not a URL: treat as external
    }
  }
  return "noopener noreferrer";
}
