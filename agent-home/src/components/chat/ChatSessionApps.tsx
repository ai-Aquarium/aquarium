"use client";

import { useEffect, useState } from "react";

import { AppCard, itemFromTool } from "@/components/tools/AppCard";
import type { Tool, ToolsResponse } from "@/types";

/**
 * Compact App Cards rendered in a chat thread for apps whose
 * `origin_session_id` matches the active chat session.
 */
export function ChatSessionApps({
  sessionId,
  messageCount = 0,
  busy = false,
  initialApps,
  fetchImpl = fetch,
}: {
  sessionId: string | null | undefined;
  /** Re-checks when new turns land so an app built mid-chat appears promptly. */
  messageCount?: number;
  /** While the assistant is streaming a reply, defer refetch until the turn completes. */
  busy?: boolean;
  /** Optional preloaded tools (skips the client fetch; used in tests/fixtures). */
  initialApps?: Tool[];
  fetchImpl?: typeof fetch;
}) {
  const [fetched, setFetched] = useState<{ sessionId: string; tools: Tool[] } | null>(null);

  useEffect(() => {
    if (initialApps !== undefined || !sessionId || busy) return;
    let cancelled = false;
    void (async () => {
      try {
        const res = await fetchImpl("/api/tools/apps", { cache: "no-store" });
        if (!res.ok || cancelled) return;
        const data = (await res.json()) as ToolsResponse;
        if (cancelled || !Array.isArray(data.tools)) return;
        setFetched({
          sessionId,
          tools: data.tools.filter((t) => t.origin_session_id === sessionId),
        });
      } catch {
        // Silent fallback: never disrupt the chat transcript if tools list is unavailable.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [sessionId, messageCount, busy, initialApps, fetchImpl]);

  const apps =
    initialApps !== undefined
      ? sessionId
        ? initialApps.filter((t) => t.origin_session_id === sessionId)
        : []
      : fetched && fetched.sessionId === sessionId
        ? fetched.tools
        : [];

  if (!apps.length) return null;

  return (
    <div data-component="ChatSessionApps" className="my-2 flex flex-col gap-2">
      {apps.map((tool) => (
        <AppCard
          key={tool.id || tool.name}
          item={itemFromTool(tool)}
          variant="compact"
          skipRefresh
          fetchImpl={fetchImpl}
        />
      ))}
    </div>
  );
}
