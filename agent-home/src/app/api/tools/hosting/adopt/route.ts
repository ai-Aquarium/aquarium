/**
 * POST /api/tools/hosting/adopt — C6-confirmed adoption of an external solution.
 *
 * Lives under `/api/tools/hosting/` (outside `/api/tools/apps/[name]`) so it
 * never shadows a valid app slug named `adopt`. Proxies to Python
 * `POST /api/tools-hosting/adopt` as the signed-in caller.
 */
import { NextResponse } from "next/server";

import { readBody, withPrincipal } from "@/app/api/projects/hermes-bridge";
import { badRequest } from "@/app/api/tools/apps/bridge";

const SLUG_RE = /^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?$/;

export async function POST(request: Request): Promise<NextResponse> {
  const body = await readBody(request);
  const name = typeof body.name === "string" ? body.name.trim() : "";
  if (!SLUG_RE.test(name)) {
    return badRequest("bad_name", "Solution slug must use lowercase letters, digits, '-' or '_'.");
  }
  if (body.approved !== true) {
    return badRequest(
      "approval_required",
      "Explicit C6 approval confirmation is required to adopt an external solution.",
    );
  }
  if (body.components !== undefined && !Array.isArray(body.components)) {
    return badRequest("bad_components", "components must be a list.");
  }
  return withPrincipal((client) =>
    client.request("/api/tools-hosting/adopt", {
      method: "POST",
      json: { ...body, name },
    }),
  );
}
