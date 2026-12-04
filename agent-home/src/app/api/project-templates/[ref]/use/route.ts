/**
 * POST /api/project-templates/:ref/use — start a fresh project from the
 * template: `name`, `host_profile` and the `{field}` `values`. Anyone who
 * can use one of the template's agents may; the new row comes back so the
 * UI can open it.
 */
import { NextResponse } from "next/server";

import { readBody, withPrincipal } from "../../../projects/hermes-bridge";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ ref: string }> },
): Promise<NextResponse> {
  const { ref } = await params;
  const body = await readBody(req);
  const values: Record<string, string> = {};
  if (body.values && typeof body.values === "object" && !Array.isArray(body.values)) {
    for (const [k, v] of Object.entries(body.values as Record<string, unknown>)) {
      values[k] = String(v ?? "");
    }
  }
  const name = String(body.name ?? "").trim();
  const host = String(body.host_profile ?? "").trim();
  return withPrincipal((client) =>
    client.useProjectTemplate(ref, {
      name: name || undefined,
      host_profile: host || undefined,
      values,
    }),
  );
}
