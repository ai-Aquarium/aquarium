/**
 * /api/me/tool-pins/tools — the signed-in person's pinned apps as full tool
 * rows, for the pinned Tools bar on inner pages (Home reads them server-side).
 * GET: `{tools, health}` (health decides whether a tile opens the app);
 * `tools: []` when nothing is pinned or the tools list is unavailable.
 */
import { NextResponse } from "next/server";

import { withPrincipal } from "@/app/api/projects/hermes-bridge";
import type { ToolsPageData } from "@/components/tools/ToolsRegistry";
import type { ToolsHealthResponse } from "@/components/tools/toolsModel";
import { datastoreMode } from "@/lib/env";
import type { Tool } from "@/types";

export async function GET(): Promise<NextResponse> {
  return withPrincipal(async (client): Promise<{ tools: Tool[]; health?: ToolsHealthResponse["health"] }> => {
    const res = await client.myToolPins().catch(() => null);
    const pins = new Set(
      Array.isArray(res?.pins) ? res.pins.filter((p): p is string => typeof p === "string") : [],
    );
    if (pins.size === 0) return { tools: [] };
    const page = await client
      .request<ToolsPageData & ToolsHealthResponse>(`/api/tools?mode=${datastoreMode()}&include=health`)
      .catch(() => null);
    const tools = page?.configured && Array.isArray(page.tools) ? page.tools : [];
    return { tools: tools.filter((t) => pins.has(t.id)), health: page?.health };
  });
}
