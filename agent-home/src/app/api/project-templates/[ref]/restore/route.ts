/**
 * POST /api/project-templates/:ref/restore — bring an archived template back (owner/admin).
 */
import { NextResponse } from "next/server";

import { refuse } from "@/lib/api/admin-route";
import { getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

import { withPrincipal } from "../../../projects/hermes-bridge";

export async function POST(
  _req: Request,
  { params }: { params: Promise<{ ref: string }> },
): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const { ref } = await params;
  return withPrincipal((client) => client.archiveProjectTemplate(ref, false));
}
