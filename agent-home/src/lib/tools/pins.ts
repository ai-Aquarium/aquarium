import { signedOut } from "@/lib/auth/expired-session";
import type { ToolPinsResponse } from "@/types";

export type { ToolPinsResponse };

export interface ToolPinsCache {
  pins: string[];
  available: boolean;
  at: number;
}

type Listener = (state: ToolPinsCache) => void;

let cache: ToolPinsCache | null = null;
const listeners = new Set<Listener>();

function emit(next: ToolPinsCache): void {
  for (const fn of listeners) fn(next);
}

export function getToolPinsCache(): ToolPinsCache | null {
  return cache;
}

export function setToolPinsCache(pins: string[], available: boolean, at = Date.now()): void {
  cache = { pins, available, at };
  emit(cache);
}

export function subscribeToolPins(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function resetToolPinsCache(): void {
  cache = null;
}

/**
 * Save the caller's ordered list of pinned internal app IDs (`PUT /api/me/tool-pins`).
 */
export async function saveToolPins(pins: string[]): Promise<{ ok: boolean; pins: string[] }> {
  try {
    const res = await fetch("/api/me/tool-pins", {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ pins }),
    });
    if (signedOut(res) || !res.ok) return { ok: false, pins: cache?.pins ?? pins };
    const data = (await res.json()) as Partial<ToolPinsResponse>;
    const saved = Array.isArray(data.pins) ? data.pins.filter((p): p is string => typeof p === "string") : pins;
    setToolPinsCache(saved, true);
    return { ok: true, pins: saved };
  } catch {
    return { ok: false, pins: cache?.pins ?? pins };
  }
}
