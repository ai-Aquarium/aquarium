"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  getFinishedCache,
  resetActivityFinishedCache,
  setFinishedCache,
  subscribeFinished,
  type ActivityFinishedResponse,
  type FinishedItem,
} from "@/lib/activity/finished";
import { signedOut } from "@/lib/auth/expired-session";
import type { ActivityItem } from "@/types";

export { resetActivityFinishedCache };

export const FINISHED_POLL_MS = 15_000;
const CLOCK_TICK_MS = 15_000;

export interface ActivityFinishedState {
  items: FinishedItem[];
  /** At least one read has succeeded (or 404'd cleanly). */
  loaded: boolean;
  /** The latest read failed; `items` are the last good rows. */
  stale: boolean;
  /** Local clock for relative "done 6m ago" labels. */
  now: number;
  /** Trigger an immediate refetch. */
  refresh: () => Promise<void>;
}

/**
 * `GET /api/activity/finished` polled every 15 s while the tab is visible and
 * re-read on focus/visibility. Strictly personal (ignores `owners=`).
 * A 404 (route not deployed yet) degrades gracefully to an empty list; other
 * failures keep the last good rows and set `stale`. Also refetches right away
 * when a running item disappears from `runningItems`.
 */
export function useActivityFinished(runningItems?: ActivityItem[]): ActivityFinishedState {
  const cached = getFinishedCache();
  const [items, setItems] = useState<FinishedItem[]>(() => cached?.items ?? []);
  const [loaded, setLoaded] = useState(() => cached !== null);
  const [stale, setStale] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const mounted = useRef(true);
  const inFlight = useRef<Promise<void> | null>(null);

  const tick = useCallback((): Promise<void> => {
    if (inFlight.current) return inFlight.current;
    const run = (async () => {
      try {
        const res = await fetch("/api/activity/finished", { cache: "no-store" });
        if (signedOut(res)) throw new Error("401");
        if (res.status === 404) {
          setFinishedCache([]);
          if (mounted.current) {
            setItems([]);
            setLoaded(true);
            setStale(false);
          }
          return;
        }
        if (!res.ok) throw new Error(String(res.status));
        const data = (await res.json()) as ActivityFinishedResponse;
        const next = Array.isArray(data.items) ? data.items : [];
        setFinishedCache(next);
        if (mounted.current) {
          setItems(next);
          setLoaded(true);
          setNow(Date.now());
          setStale(false);
        }
      } catch {
        if (mounted.current) setStale(true);
      } finally {
        inFlight.current = null;
      }
    })();
    inFlight.current = run;
    return run;
  }, []);

  useEffect(() => {
    mounted.current = true;
    const unsub = subscribeFinished((next) => {
      if (mounted.current) setItems(next);
    });
    const current = getFinishedCache();
    if (!current || Date.now() - current.at >= FINISHED_POLL_MS) void tick();
    const interval = setInterval(() => {
      if (document.visibilityState === "visible") void tick();
    }, FINISHED_POLL_MS);
    const wake = () => {
      if (document.visibilityState === "visible") void tick();
    };
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("focus", wake);
    return () => {
      mounted.current = false;
      unsub();
      clearInterval(interval);
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("focus", wake);
    };
  }, [tick]);

  // Refetch right after a running item disappears from RunningView.
  const prevRunningRef = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (!runningItems) return;
    const currentKeys = new Set(runningItems.map((i) => `${i.kind}:${i.id}`));
    const prev = prevRunningRef.current;
    prevRunningRef.current = currentKeys;
    if (!prev || prev.size === 0) return;
    for (const key of prev) {
      if (!currentKeys.has(key)) {
        void tick();
        break;
      }
    }
  }, [runningItems, tick]);

  const hasItems = items.length > 0;
  useEffect(() => {
    if (!hasItems) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") setNow(Date.now());
    }, CLOCK_TICK_MS);
    return () => clearInterval(timer);
  }, [hasItems]);

  return { items, loaded, stale, now, refresh: tick };
}
