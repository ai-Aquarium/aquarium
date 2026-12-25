import { NextResponse } from "next/server";

import { invalidRequest, readBody, withPrincipal } from "../projects/hermes-bridge";

export async function POST(req: Request): Promise<NextResponse> {
  const body = await readBody(req);
  const app = String(body.app ?? "").trim();
  const itemId = String(body.item_id ?? "").trim();
  const returnUrl = String(body.return_url ?? "").trim();
  if (!app || !itemId || !returnUrl) {
    return invalidRequest("app, item_id, and return_url are required.");
  }
  return withPrincipal((client) => client.commitAppLink(body));
}

export async function DELETE(req: Request): Promise<NextResponse> {
  const body = await readBody(req);
  const app = String(body.app ?? "").trim();
  const itemId = String(body.item_id ?? "").trim();
  const projectSlug = String(body.project_slug ?? "").trim();
  const projectId = String(body.project_id ?? "").trim();
  if (!app || !itemId || (!projectSlug && !projectId)) {
    return invalidRequest("app, item_id, and project_slug (or project_id) are required.");
  }
  return withPrincipal((client) =>
    client.unlinkAppItem({
      app,
      item_id: itemId,
      project_slug: projectSlug || undefined,
      project_id: projectId || undefined,
    }),
  );
}
