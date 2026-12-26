/**
 * GET /api/clones  — list clones & feature flag status (signed-in).
 * POST /api/clones — request a new web-app clone approval (signed-in).
 */
import { NextResponse } from "next/server";

import { readBody } from "@/app/api/projects/hermes-bridge";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";

import { badCloneRequest, forwardClone } from "./proxy";

export async function GET(request: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const qs = new URL(request.url).searchParams.toString();
  const client = await apiClientForRequest();
  return forwardClone(() => client.request(`/api/app-clones${qs ? `?${qs}` : ""}`));
}

export async function POST(request: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal) {
    return NextResponse.json({ error: "unauthenticated" }, { status: 401 });
  }
  const body = await readBody(request);
  const rawUrls = Array.isArray(body.source_urls)
    ? body.source_urls.filter((u): u is string => typeof u === "string" && u.trim().length > 0)
    : [];
  if (rawUrls.length === 0) {
    return badCloneRequest("missing_urls", "At least one source URL is required.");
  }
  if (body.permission_confirmed !== true) {
    return badCloneRequest(
      "permission_required",
      "You must confirm you own this app or have permission to copy it.",
    );
  }
  const hosting = body.target_hosting === "external" ? "external" : "internal";
  const client = await apiClientForRequest();
  return forwardClone(() =>
    client.request("/api/app-clones", {
      method: "POST",
      body: JSON.stringify({
        source_urls: rawUrls.map((u) => u.trim()),
        pages_or_flows:
          typeof body.pages_or_flows === "string" ? body.pages_or_flows.trim() : "",
        target_hosting: hosting,
        permission_confirmed: true,
        permission_statement:
          typeof body.permission_statement === "string" && body.permission_statement.trim()
            ? body.permission_statement.trim()
            : "I own this app or have permission to copy it",
        project: typeof body.project === "string" ? body.project.trim() : undefined,
      }),
    }),
  );
}
