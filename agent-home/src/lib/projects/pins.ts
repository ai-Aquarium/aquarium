import { signedOut } from "@/lib/auth/expired-session";
import type { PinnedProject, ProjectPinsResponse } from "@/types";

export type { PinnedProject, ProjectPinsResponse };

/** The signed-in person's pinned projects, shared by the Home bar and every
 * pin button so one fetch serves a whole page of project cards. */
export interface ProjectPinsCache {
  pins: string[];
  projects: PinnedProject[];
  /** False when `/api/me/project-pins` returned 404 (not deployed yet). */
  available: boolean;
  at: number;
}

type Listener = (state: ProjectPinsCache) => void;

let cache: ProjectPinsCache | null = null;
let inFlight: Promise<void> | null = null;
const listeners = new Set<Listener>();

export function getProjectPinsCache(): ProjectPinsCache | null {
  return cache;
}

export function setProjectPinsCache(
  pins: string[],
  projects: PinnedProject[],
  available: boolean,
  at = Date.now(),
): void {
  cache = { pins, projects, available, at };
  for (const fn of listeners) fn(cache);
}

export function subscribeProjectPins(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function resetProjectPinsCache(): void {
  cache = null;
  inFlight = null;
  toggles = Promise.resolve();
}

function parse(data: Partial<ProjectPinsResponse>): { pins: string[]; projects: PinnedProject[] } {
  return {
    pins: Array.isArray(data.pins) ? data.pins.filter((p): p is string => typeof p === "string") : [],
    projects: Array.isArray(data.projects)
      ? data.projects.filter((p): p is PinnedProject => !!p && typeof p.id === "string" && typeof p.slug === "string")
      : [],
  };
}

/** Re-read the pins (`GET /api/me/project-pins`); concurrent callers share one request. */
export function fetchProjectPins(): Promise<void> {
  if (inFlight) return inFlight;
  const run = (async () => {
    try {
      const res = await fetch("/api/me/project-pins", { cache: "no-store" });
      if (signedOut(res)) return;
      if (res.status === 404) {
        setProjectPinsCache([], [], false);
        return;
      }
      if (!res.ok) return;
      const next = parse((await res.json()) as Partial<ProjectPinsResponse>);
      setProjectPinsCache(next.pins, next.projects, true);
    } catch {
      // Keep the last good pins.
    } finally {
      inFlight = null;
    }
  })();
  inFlight = run;
  return run;
}

/** Save the ordered pinned project ids (`PUT /api/me/project-pins`). */
export async function saveProjectPins(pins: string[]): Promise<{ ok: boolean; pins: string[] }> {
  try {
    const res = await fetch("/api/me/project-pins", {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ pins }),
    });
    if (signedOut(res) || !res.ok) return { ok: false, pins: cache?.pins ?? pins };
    const next = parse((await res.json()) as Partial<ProjectPinsResponse>);
    setProjectPinsCache(next.pins, next.projects, true);
    return { ok: true, pins: next.pins };
  } catch {
    return { ok: false, pins: cache?.pins ?? pins };
  }
}

let toggles: Promise<unknown> = Promise.resolve();

/** Pin a project at the end of the list, or unpin it. Toggles run one after
 * another, each from the list the previous save returned, so quick clicks on
 * several projects all stick. */
export function toggleProjectPin(projectId: string): Promise<{ ok: boolean; pins: string[] }> {
  const run = toggles.then(() => {
    const current = cache?.pins ?? [];
    const next = current.includes(projectId)
      ? current.filter((id) => id !== projectId)
      : [...current, projectId];
    return saveProjectPins(next);
  });
  toggles = run.catch(() => undefined);
  return run;
}
