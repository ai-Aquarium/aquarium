/** Shared bits of the `/api/browse/*` BFF routes (Files → Browse). */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import type { BrowseSource } from "@/types";

const SOURCES: readonly BrowseSource[] = ["auto", "live", "copy"];

export function browseFail(err: unknown): NextResponse {
  if (err instanceof HermesApiError) {
    return NextResponse.json(
      { error: "api_error", detail: err.message },
      { status: err.status },
    );
  }
  return NextResponse.json(
    { error: "api_unreachable", detail: "The AI layer could not be reached." },
    { status: 502 },
  );
}

/** `{place, path, source}` from a query string or JSON body; `null` when
 *  malformed. A missing `source` is `auto` (the local copy when usable). */
export function placeAndPath(
  raw: { place?: unknown; path?: unknown; source?: unknown } | null,
  { pathRequired }: { pathRequired: boolean },
): { place: string; path: string; source: BrowseSource } | null {
  if (!raw || typeof raw.place !== "string" || !raw.place) return null;
  const path = raw.path ?? "";
  if (typeof path !== "string" || (pathRequired && !path)) return null;
  const source = raw.source ?? "auto";
  if (!SOURCES.includes(source as BrowseSource)) return null;
  return { place: raw.place, path, source: source as BrowseSource };
}

export function badRequest(): NextResponse {
  return NextResponse.json(
    { error: "bad_request", detail: "place and path are required; source is auto, live or copy" },
    { status: 400 },
  );
}

export function unauthenticated(): NextResponse {
  return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
}

/** Last segment of a place-relative path. */
export function baseName(path: string): string {
  return path.split("/").filter(Boolean).pop() || "file";
}
