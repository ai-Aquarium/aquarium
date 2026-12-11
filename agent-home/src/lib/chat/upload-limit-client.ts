"use client";

/**
 * The upload limits as the browser sees them (Settings → Uploads via
 * `GET /api/settings/uploads`), fetched once per page load: the largest file
 * without approval and the hard limit with approval. Null when they cannot
 * be read — the server enforces them regardless.
 */
export interface UploadLimits {
  maxBytes: number;
  approvedMaxBytes: number;
}

let cached: Promise<UploadLimits | null> | null = null;

export function uploadLimits(): Promise<UploadLimits | null> {
  cached ??= fetch("/api/settings/uploads")
    .then(async (res) => {
      if (!res.ok) return null;
      const body = (await res.json()) as {
        max_bytes?: unknown;
        approved_max_bytes?: unknown;
        legacy_override_bytes?: unknown;
      };
      const value = body.legacy_override_bytes ?? body.max_bytes;
      if (typeof value !== "number" || value <= 0) return null;
      const hard = typeof body.approved_max_bytes === "number" ? body.approved_max_bytes : value;
      return { maxBytes: value, approvedMaxBytes: Math.max(hard, value) };
    })
    .catch(() => null)
    .then((value) => {
      if (value === null) cached = null;
      return value;
    });
  return cached;
}

/** The no-approval limit alone. */
export function uploadLimitBytes(): Promise<number | null> {
  return uploadLimits().then((l) => l?.maxBytes ?? null);
}

/** Test hook: forget the cached limits. */
export function __resetUploadLimit(): void {
  cached = null;
}
