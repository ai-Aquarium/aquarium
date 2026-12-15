"use client";

import { useEffect, useState } from "react";

import {
  fetchProjectPins,
  getProjectPinsCache,
  setProjectPinsCache,
  subscribeProjectPins,
  type PinnedProject,
  type ProjectPinsResponse,
} from "@/lib/projects/pins";

const PINS_STALE_MS = 15_000;

export interface ProjectPinsState {
  pins: string[];
  projects: PinnedProject[];
  /** False when `/api/me/project-pins` returned 404 (not deployed yet). */
  available: boolean;
  loaded: boolean;
  refresh: () => Promise<void>;
}

/**
 * The signed-in person's pinned projects (`GET /api/me/project-pins`), the
 * same way `useToolPins` reads app pins: seeded by the server when it can,
 * shared across mounts, re-read on window focus, and `available: false` on 404.
 */
export function useProjectPins(initial?: ProjectPinsResponse | null): ProjectPinsState {
  const seed = initial && Array.isArray(initial.pins) ? initial : null;
  const cached = getProjectPinsCache();
  const [state, setState] = useState(() => ({
    pins: seed?.pins ?? cached?.pins ?? [],
    projects: seed?.projects ?? cached?.projects ?? [],
    available: seed !== null ? true : (cached?.available ?? false),
    loaded: seed !== null || cached !== null,
  }));

  useEffect(() => {
    let mounted = true;
    if (seed !== null && !getProjectPinsCache()) {
      setProjectPinsCache(seed.pins, seed.projects ?? [], true);
    }
    const unsub = subscribeProjectPins((next) => {
      if (mounted) {
        setState({ pins: next.pins, projects: next.projects, available: next.available, loaded: true });
      }
    });
    const current = getProjectPinsCache();
    if (!current || Date.now() - current.at >= PINS_STALE_MS) void fetchProjectPins();
    const wake = () => {
      if (document.visibilityState === "visible") void fetchProjectPins();
    };
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("focus", wake);
    return () => {
      mounted = false;
      unsub();
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("focus", wake);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seed is initial only
  }, []);

  return { ...state, refresh: fetchProjectPins };
}
