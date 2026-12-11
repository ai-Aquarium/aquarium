/** Shared proxy for `/api/uploads/approvals*` → Python `/api/upload-approvals*`. */
import { NextResponse } from "next/server";

import { HermesApiError } from "@/lib/api/client";
import { apiClientForRequest } from "@/lib/auth/principal";

export const NO_STORE = { "Cache-Control": "no-store" };

function upstreamDetail(err: HermesApiError): string {
  const body = err.body as { detail?: unknown } | undefined;
  return typeof body?.detail === "string" ? body.detail : err.message;
}

export async function proxy(path: string, init: { method: "GET" | "POST"; json?: unknown }): Promise<NextResponse> {
  try {
    const client = await apiClientForRequest();
    const data = await client.request<unknown>(path, init);
    return NextResponse.json(data, { headers: NO_STORE });
  } catch (err) {
    if (err instanceof HermesApiError) {
      return NextResponse.json(
        { error: "api_error", detail: upstreamDetail(err) },
        { status: err.status, headers: NO_STORE },
      );
    }
    return NextResponse.json(
      { error: "api_unreachable", detail: "The AI layer could not be reached." },
      { status: 502, headers: NO_STORE },
    );
  }
}
