import { NextResponse } from "next/server";

import { invalidRequest, readBody, withPrincipal } from "../../hermes-bridge";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ slug: string }> },
): Promise<NextResponse> {
  const { slug } = await params;
  const body = await readBody(req);
  const name = String(body.name ?? "").trim();
  const url = String(body.url ?? "").trim();
  if (!name || !url) {
    return invalidRequest("name and https url are required.");
  }
  return withPrincipal((client) => client.linkExternalApp(slug, { name, url }));
}

export async function DELETE(
  req: Request,
  { params }: { params: Promise<{ slug: string }> },
): Promise<NextResponse> {
  const { slug } = await params;
  const body = await readBody(req);
  const url = String(body.url ?? "").trim();
  if (!url) {
    return invalidRequest("url is required.");
  }
  return withPrincipal((client) => client.unlinkExternalApp(slug, { url }));
}
