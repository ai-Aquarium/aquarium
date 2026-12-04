/**
 * /api/project-templates — the project templates the caller may use (GET,
 * `?agent=` narrows to one agent profile, `?archived=true` adds archived
 * ones for managers) and creating one (POST, owner/admin): blank (`method`)
 * or from a project (`from_project`).
 */
import { NextResponse } from "next/server";

import { refuse } from "@/lib/api/admin-route";
import { getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";

import { readBody, withPrincipal } from "../projects/hermes-bridge";

export async function GET(req: Request): Promise<NextResponse> {
  const url = new URL(req.url);
  const agent = url.searchParams.get("agent") ?? undefined;
  const archived = url.searchParams.get("archived") === "true";
  return withPrincipal((client) => client.projectTemplates({ agent, archived }));
}

export async function POST(req: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const body = await readBody(req);
  return withPrincipal((client) => client.createProjectTemplate(body));
}
