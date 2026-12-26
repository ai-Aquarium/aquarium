"use client";

import { useEffect, useState } from "react";

import type { WorkQueueMyPosition, WorkQueueMyPositionResponse } from "@/types";

const MY_POSITION_POLL_MS = 5_000;

/**
 * Poll `/api/work-queue/my-position` for the signed-in caller's waiting items.
 * Fails silently so embedded surfaces (App cards, Project steps) degrade cleanly
 * when offline or unauthenticated.
 */
export function useMyQueuePositions({
  resource,
  enabled = true,
  pollMs = MY_POSITION_POLL_MS,
}: {
  resource?: string;
  enabled?: boolean;
  pollMs?: number;
} = {}): readonly WorkQueueMyPosition[] {
  const [positions, setPositions] = useState<readonly WorkQueueMyPosition[]>([]);

  useEffect(() => {
    if (!enabled) {
      return;
    }

    let cancelled = false;
    const qs = resource ? `?resource=${encodeURIComponent(resource)}` : "";
    const url = `/api/work-queue/my-position${qs}`;

    const load = async () => {
      try {
        const res = await fetch(url, { cache: "no-store" });
        if (!res.ok || cancelled) return;
        const body = (await res.json()) as Partial<WorkQueueMyPositionResponse>;
        if (!cancelled && Array.isArray(body.waiting)) {
          setPositions(body.waiting);
        }
      } catch {
        // Silent degradation — never disturb host cards.
      }
    };

    void load();
    let timer: number | null = null;
    const start = () => {
      if (timer !== null || pollMs <= 0) return;
      timer = window.setInterval(() => {
        if (document.visibilityState === "visible") void load();
      }, pollMs);
    };
    const stop = () => {
      if (timer !== null) {
        window.clearInterval(timer);
        timer = null;
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        void load();
        start();
      } else {
        stop();
      }
    };
    if (typeof document !== "undefined" && document.visibilityState === "visible") {
      start();
    }
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", onVisibility);
    }
    return () => {
      cancelled = true;
      stop();
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", onVisibility);
      }
    };
  }, [enabled, pollMs, resource]);

  return enabled ? positions : [];
}

/** Find waiting queue entries matching an app by `ref.app_name` / `ref.name`. */
export function matchAppQueuePositions(
  positions: readonly WorkQueueMyPosition[],
  appName: string,
): WorkQueueMyPosition[] {
  const target = appName.trim().toLowerCase();
  if (!target) return [];
  return positions.filter((p) => {
    const ref = p.ref;
    if (!ref || typeof ref !== "object") return false;
    const refName =
      typeof ref.tool === "string"
        ? ref.tool
        : typeof ref.app_name === "string"
          ? ref.app_name
          : typeof ref.name === "string"
            ? ref.name
            : typeof ref.slug === "string"
              ? ref.slug
              : null;
    return refName !== null && refName.trim().toLowerCase() === target;
  });
}

/** Find a waiting queue entry matching a project card by `ref.card_id`. */
export function matchCardQueuePosition(
  positions: readonly WorkQueueMyPosition[],
  cardId: string,
  projectId?: string,
): WorkQueueMyPosition | null {
  for (const p of positions) {
    const ref = p.ref;
    if (!ref || typeof ref !== "object") continue;
    if (ref.card_id !== cardId) continue;
    if (projectId && typeof ref.project_id === "string" && ref.project_id !== projectId) {
      continue;
    }
    return p;
  }
  return null;
}
