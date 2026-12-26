import type { CloneSourceRef, Tool } from "@/types";

/** Extract a clean host label (e.g. `pulseboard.example.com`) from a URL or host string. */
export function siteFromUrl(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  try {
    const u = new URL(trimmed.includes("://") ? trimmed : `https://${trimmed}`);
    return u.hostname || trimmed;
  } catch {
    return trimmed.replace(/^https?:\/\//, "").split("/")[0] || trimmed;
  }
}

/**
 * Resolve clone provenance from a Tool record.
 * Supports both top-level `tool.clone_source` and Phase 2 `tool.config_json.clone_source`.
 */
export function cloneSourceOfTool(
  tool: Pick<Tool, "clone_source" | "config_json">,
): CloneSourceRef | null {
  if (tool.clone_source?.site) {
    return tool.clone_source;
  }
  const raw = tool.config_json?.clone_source;
  if (!raw) return null;
  if (typeof raw === "string") {
    const site = siteFromUrl(raw);
    return site ? { site, url: raw.includes("://") ? raw : null } : null;
  }
  if (typeof raw === "object" && !Array.isArray(raw)) {
    const obj = raw as Record<string, unknown>;
    const firstFromUrls = Array.isArray(obj.urls)
      ? obj.urls.find((u): u is string => typeof u === "string" && u.trim().length > 0) ?? null
      : null;
    const url =
      typeof obj.url === "string"
        ? obj.url
        : typeof obj.source_url === "string"
          ? obj.source_url
          : firstFromUrls;
    const rawSite =
      typeof obj.site === "string"
        ? obj.site
        : typeof obj.source_site === "string"
          ? obj.source_site
          : url ?? "";
    const site = siteFromUrl(rawSite);
    if (!site) return null;
    return {
      site,
      url,
      clone_id: typeof obj.clone_id === "string" ? obj.clone_id : null,
    };
  }
  return null;
}
