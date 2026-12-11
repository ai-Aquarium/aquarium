"use client";

import { useEffect, useState } from "react";

import { SUGGESTED_TASKS_CHANGED } from "@/components/suggested-tasks/useSuggestedTasks";
import { landingApi } from "./api";
import { NEEDS_YOU_POLL_MS, NEEDS_YOU_REFRESH_MESSAGE } from "./needsYou";

/**
 * Count-only Needs-you tallies per enrolled profile, for the right-panel
 * agent picker's per-tile badges. Polls only when 2+ profiles are passed.
 */
export function useNeedsYouCountsByProfile(
  profileNames: readonly string[],
): Record<string, number> {
  const [counts, setCounts] = useState<Record<string, number>>({});
  const key = profileNames.join("\0");

  useEffect(() => {
    if (profileNames.length < 2) return;
    let alive = true;
    const names = [...profileNames];

    const read = async () => {
      const entries = await Promise.all(
        names.map(async (name) => {
          const res = await landingApi.needsYou({ countOnly: true, profile: name });
          if (!res || typeof res.count !== "number") return null;
          const total =
            res.count + (typeof res.suggested_count === "number" ? res.suggested_count : 0);
          return [name, total] as const;
        }),
      );
      if (!alive) return;
      setCounts((prev) => {
        const next = { ...prev };
        for (const entry of entries) {
          if (entry) next[entry[0]] = entry[1];
        }
        return next;
      });
    };

    const visible = () => document.visibilityState === "visible";
    void read();
    const timer = window.setInterval(() => {
      if (visible()) void read();
    }, NEEDS_YOU_POLL_MS);
    const onFocus = () => void read();
    const onVisibility = () => {
      if (visible()) void read();
    };
    const onMessage = (event: MessageEvent) => {
      const type = (event.data as { type?: unknown } | null)?.type;
      if (type === NEEDS_YOU_REFRESH_MESSAGE) void read();
    };
    window.addEventListener("focus", onFocus);
    window.addEventListener(SUGGESTED_TASKS_CHANGED, onFocus);
    document.addEventListener("visibilitychange", onVisibility);
    const sw = typeof navigator !== "undefined" ? navigator.serviceWorker : undefined;
    sw?.addEventListener("message", onMessage);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
      window.removeEventListener(SUGGESTED_TASKS_CHANGED, onFocus);
      document.removeEventListener("visibilitychange", onVisibility);
      sw?.removeEventListener("message", onMessage);
    };
    // `key` captures the exact ordered profile list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  return counts;
}
