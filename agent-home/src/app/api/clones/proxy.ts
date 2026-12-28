/**
 * Shared proxy helper for `/api/clones/*` BFF routes.
 */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";

const CLONE_ID_RE = /^clone_[0-9a-f]{12,32}$/;

export function validCloneId(id: string): boolean {
  return CLONE_ID_RE.test(id);
}

export function badCloneRequest(error: string, detail: string): NextResponse {
  return NextResponse.json({ error, detail }, { status: 400 });
}

export async function forwardClone<T>(call: () => Promise<T>): Promise<NextResponse> {
  try {
    return NextResponse.json(await call());
  } catch (err) {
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
}
