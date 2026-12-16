"use client";

import { useEffect, useState } from "react";

import type { ToolsHealthResponse } from "@/components/tools/toolsModel";
import type { Tool } from "@/types";

export interface PinnedTools {
  tools: Tool[];
  health?: ToolsHealthResponse["health"];
}

const NONE: PinnedTools = { tools: [] };

/**
 * The pinned apps as tool rows with their health (`GET /api/me/tool-pins/tools`)
 * for the pinned Tools bar on inner pages; refetched when the pins change.
 * No tools while disabled, loading or on error.
 */
export function usePinnedTools(pins: string[], enabled: boolean): PinnedTools {
  const key = enabled ? pins.join("\n") : "";
  const [state, setState] = useState<{ key: string; data: PinnedTools }>({ key: "", data: NONE });
  useEffect(() => {
    if (!key) return;
    let live = true;
    void (async () => {
      try {
        const res = await fetch("/api/me/tool-pins/tools", { cache: "no-store" });
        const body = res.ok ? ((await res.json()) as { tools?: unknown; health?: unknown }) : null;
        const tools = Array.isArray(body?.tools) ? (body.tools as Tool[]) : [];
        const health =
          body?.health && typeof body.health === "object"
            ? (body.health as ToolsHealthResponse["health"])
            : undefined;
        if (live) setState({ key, data: { tools, health } });
      } catch {
        if (live) setState({ key, data: NONE });
      }
    })();
    return () => {
      live = false;
    };
  }, [key]);
  return key && state.key === key ? state.data : NONE;
}
