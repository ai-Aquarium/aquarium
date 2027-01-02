/**
 * Shared proxy helpers for `/api/recordings/*` BFF routes — thin forwards of
 * the Python recordings API (the frozen contract in
 * plans/2027-01-02-audio-archive-pipeline.md), bridged under the
 * `hermes_session_at` session like every other BFF route.
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { readSession } from "@/lib/auth/session";
import { hermesApiBaseUrl } from "@/lib/env";

/** `rec_<ulid>` — the id shape the recordings store issues. */
const RECORDING_ID_RE = /^rec_[0-9A-Za-z]{4,64}$/;

export function validRecordingId(id: string): boolean {
  return RECORDING_ID_RE.test(id);
}

export function badRecordingRequest(error: string, detail: string): NextResponse {
  return NextResponse.json({ error, detail }, { status: 400 });
}

/** HermesApiError → the `{error, detail}` shape BFF routes answer with. */
export function recordingApiError(err: unknown): NextResponse {
  if (err instanceof HermesApiError) {
    const body =
      err.body && typeof err.body === "object" && !Array.isArray(err.body)
        ? (err.body as Record<string, unknown>)
        : null;
    const code = typeof body?.error === "string" ? body.error : "api_error";
    const detail =
      typeof body?.detail === "string" && body.detail.trim() !== ""
        ? body.detail
        : err.status >= 500
          ? `The AI layer hit an error (HTTP ${err.status}). Try again shortly.`
          : err.message;
    return NextResponse.json({ error: code, detail }, { status: err.status });
  }
  return NextResponse.json(
    { error: "api_unreachable", detail: "The AI layer could not be reached." },
    { status: 502 },
  );
}

export async function forwardRecording<T>(
  call: () => Promise<T>,
  init: { status?: number } = {},
): Promise<NextResponse> {
  try {
    return NextResponse.json(await call(), { status: init.status ?? 200 });
  } catch (err) {
    return recordingApiError(err);
  }
}

/**
 * Raw upstream call for the routes whose payload isn't JSON on this side —
 * audio chunks, the multipart import, the stored audio stream. Replays the
 * bridged session exactly like `HermesApiClient.request` (cookie + bearer);
 * recordings are a box store, so no `?profile=` is added.
 */
export async function recordingsUpstream(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const session = await readSession();
  const headers = new Headers(init.headers);
  if (session?.hermesToken) {
    headers.set("cookie", `hermes_session_at=${session.hermesToken}`);
    headers.set("authorization", `Bearer ${session.hermesToken}`);
  }
  return fetch(`${hermesApiBaseUrl().replace(/\/+$/, "")}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });
}

/** Upstream fetch failure → the same 502 the JSON forwards produce. */
export function upstreamUnreachable(): NextResponse {
  return NextResponse.json(
    { error: "api_unreachable", detail: "The AI layer could not be reached." },
    { status: 502 },
  );
}

/**
 * Pass an upstream response through verbatim — status + content-type + body.
 * Used where the contract's status codes carry meaning (404 when the session
 * isn't `recording`, 204 on abort) and for non-JSON payloads.
 */
export async function passthrough(res: Response): Promise<NextResponse> {
  const body = res.body ? await res.arrayBuffer() : null;
  return new NextResponse(body, {
    status: res.status,
    headers: {
      "content-type": res.headers.get("content-type") ?? "application/octet-stream",
    },
  });
}
