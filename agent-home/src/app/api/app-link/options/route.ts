import { NextResponse } from "next/server";

import { invalidRequest, withPrincipal } from "../../projects/hermes-bridge";

export async function GET(req: Request): Promise<NextResponse> {
  const { searchParams } = new URL(req.url);
  const app = (searchParams.get("app") ?? "").trim();
  const item = (searchParams.get("item") ?? "").trim();
  const name = (searchParams.get("name") ?? "").trim();
  const returnUrl = (searchParams.get("return") ?? "").trim();
  const q = (searchParams.get("q") ?? "").trim();
  if (!app || !item || !returnUrl) {
    return invalidRequest("app, item, and return query parameters are required.");
  }
  return withPrincipal((client) =>
    client.appLinkOptions({
      app,
      item,
      name: name || undefined,
      returnUrl,
      q: q || undefined,
    }),
  );
}
