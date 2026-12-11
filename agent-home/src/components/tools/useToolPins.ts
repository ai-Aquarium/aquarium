"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { signedOut } from "@/lib/auth/expired-session";
import {
  getToolPinsCache,
  resetToolPinsCache,
  setToolPinsCache,
  subscribeToolPins,
  type ToolPinsResponse,
} from "@/lib/tools/pins";

export { resetToolPinsCache };

const PINS_STALE_MS = 15_000;

export interface ToolPinsState {
  pins: string[];
  /** False when `/api/me/tool-pins` returned 404 (not deployed yet). */
  available: boolean;
  loaded: boolean;
  refresh: () => Promise<void>;
}

/**
 * Reads the signed-in user's pinned internal app IDs (`GET /api/me/tool-pins`).
 * Degrades gracefully on 404 (`available: false`, `pins: []`) and stays in
 * sync across mounts and window focus.
 */
export function useToolPins(initialPins?: string[] | null): ToolPinsState {
  const seed = Array.isArray(initialPins) ? initialPins : null;
  const cached = getToolPinsCache();
  const [pins, setPins] = useState<string[]>(() => seed ?? cached?.pins ?? []);
  const [available, setAvailable] = useState<boolean>(() =>
    seed !== null ? true : (cached?.available ?? false),
  );
  const [loaded, setLoaded] = useState<boolean>(() => seed !== null || cached !== null);
  const mounted = useRef(true);
  const inFlight = useRef<Promise<void> | null>(null);

  const tick = useCallback((): Promise<void> => {
    if (inFlight.current) return inFlight.current;
    const run = (async () => {
      try {
        const res = await fetch("/api/me/tool-pins", { cache: "no-store" });
        if (signedOut(res)) return;
        if (res.status === 404) {
          setToolPinsCache([], false);
          if (mounted.current) {
            setPins([]);
            setAvailable(false);
            setLoaded(true);
          }
          return;
        }
        if (!res.ok) return;
        const data = (await res.json()) as Partial<ToolPinsResponse>;
        const next = Array.isArray(data.pins) ? data.pins.filter((p): p is string => typeof p === "string") : [];
        setToolPinsCache(next, true);
        if (mounted.current) {
          setPins(next);
          setAvailable(true);
          setLoaded(true);
        }
      } catch {
        // Keep last good pins.
      } finally {
        inFlight.current = null;
      }
    })();
    inFlight.current = run;
    return run;
  }, []);

  useEffect(() => {
    mounted.current = true;
    if (seed !== null && !getToolPinsCache()) {
      setToolPinsCache(seed, true);
    }
    const unsub = subscribeToolPins((next) => {
      if (mounted.current) {
        setPins(next.pins);
        setAvailable(next.available);
        setLoaded(true);
      }
    });
    const current = getToolPinsCache();
    if (!current || Date.now() - current.at >= PINS_STALE_MS) void tick();
    const wake = () => {
      if (document.visibilityState === "visible") void tick();
    };
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("focus", wake);
    return () => {
      mounted.current = false;
      unsub();
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("focus", wake);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seed is initial only
  }, [tick]);

  return { pins, available, loaded, refresh: tick };
}
