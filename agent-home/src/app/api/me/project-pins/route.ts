/**
 * /api/me/project-pins — the signed-in person's ordered pinned projects.
 * GET: `{pins, projects}`. PUT `{pins: string[]}`: save and return `{pins, projects}`.
 */
import { NextResponse } from "next/server";

import { readBody, withPrincipal } from "@/app/api/projects/hermes-bridge";

export async function GET(): Promise<NextResponse> {
  return withPrincipal((client) => client.myProjectPins());
}

export async function PUT(req: Request): Promise<NextResponse> {
  const { pins } = await readBody(req);
  if (!Array.isArray(pins) || !pins.every((p) => typeof p === "string")) {
    return NextResponse.json(
      { error: "invalid_body", detail: "pins must be an array of strings" },
      { status: 400 },
    );
  }
  return withPrincipal((client) => client.setMyProjectPins(pins));
}
