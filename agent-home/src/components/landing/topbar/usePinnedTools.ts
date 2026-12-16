"use client";

import { useEffect, useState } from "react";

import type { Tool } from "@/types";

/**
 * The pinned apps as tool rows (`GET /api/me/tool-pins/tools`) for the pinned
 * Tools bar on inner pages; refetched when the pins change. `[]` while
 * disabled, loading or on error.
 */
export function usePinnedTools(pins: string[], enabled: boolean): Tool[] {
  const key = enabled ? pins.join("\n") : "";
  const [state, setState] = useState<{ key: string; tools: Tool[] }>({ key: "", tools: [] });
  useEffect(() => {
    if (!key) return;
    let live = true;
    void (async () => {
      try {
        const res = await fetch("/api/me/tool-pins/tools", { cache: "no-store" });
        const body = res.ok ? ((await res.json()) as { tools?: unknown }) : null;
        const tools = Array.isArray(body?.tools) ? (body.tools as Tool[]) : [];
        if (live) setState({ key, tools });
      } catch {
        if (live) setState({ key, tools: [] });
      }
    })();
    return () => {
      live = false;
    };
  }, [key]);
  return key && state.key === key ? state.tools : [];
}
