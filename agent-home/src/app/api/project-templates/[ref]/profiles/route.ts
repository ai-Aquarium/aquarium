/**
 * PUT /api/project-templates/:ref/profiles — replace the agents (besides
 * its owner) the template is shared with (owner/admin).
 */
import { NextResponse } from "next/server";

import { refuse } from "@/lib/api/admin-route";
import { getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

import { readBody, withPrincipal } from "../../../projects/hermes-bridge";

export async function PUT(
  req: Request,
  { params }: { params: Promise<{ ref: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { ref } = await params;
  const body = await readBody(req);
  const profiles = Array.isArray(body.profiles) ? body.profiles.map(String) : [];
  return withPrincipal((client) => client.shareProjectTemplate(ref, profiles));
}
