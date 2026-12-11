/**
 * /api/activity/finished/clear — clear all finished items for the caller.
 */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";

export async function POST(): Promise<NextResponse> {
  return withPrincipal((client) => client.clearFinished());
}
