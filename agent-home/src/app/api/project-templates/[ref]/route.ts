/**
 * /api/project-templates/:ref — one template with its method, versions and
 * the projects started from it (GET); rename or change the method (PATCH,
 * owner/admin — a changed method becomes a new version).
 */
import { NextResponse } from "next/server";

import { refuse } from "@/lib/api/admin-route";
import { getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

import { readBody, withPrincipal } from "../../projects/hermes-bridge";

type Ctx = { params: Promise<{ ref: string }> };

export async function GET(_req: Request, { params }: Ctx): Promise<NextResponse> {
  const { ref } = await params;
  return withPrincipal((client) => client.projectTemplate(ref));
}

export async function PATCH(req: Request, { params }: Ctx): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { ref } = await params;
  const body = await readBody(req);
  return withPrincipal((client) => client.updateProjectTemplate(ref, body));
}
