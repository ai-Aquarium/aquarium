import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";

/**
 * Forward a work-queue upstream call, preserving structured error codes such as
 * 409 `{"error":"not_waiting"}` so the UI can distinguish stale rows from
 * network failures.
 */
export async function forwardWorkQueue<T>(call: () => Promise<T>): Promise<NextResponse> {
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
          : err.message;
      return NextResponse.json({ error: code, detail }, { status: err.status });
    }
    return NextResponse.json(
      { error: "api_unreachable", detail: "The AI layer could not be reached." },
      { status: 502 },
    );
  }
}
