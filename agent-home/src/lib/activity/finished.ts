import { signedOut } from "@/lib/auth/expired-session";

export type FinishedKind = "chat" | "project_chat" | "project_run";
export type FinishedOutcome = "done" | "error" | "failed" | "cancelled";

/** One row of `GET /api/activity/finished` — recently finished, not yet viewed. */
export interface FinishedItem {
  kind: FinishedKind | (string & {});
  id: string;
  name: string;
  /** Unix seconds when the work finished. */
  finished_at: number;
  href: string | null;
  profile: string | null;
  outcome: FinishedOutcome | (string & {});
}

export interface ActivityFinishedResponse {
  items: FinishedItem[];
}

interface FinishedCache {
  items: FinishedItem[];
  at: number;
}

type Listener = (items: FinishedItem[]) => void;

let lastGood: FinishedCache | null = null;
const listeners = new Set<Listener>();

function emit(items: FinishedItem[]): void {
  for (const fn of listeners) fn(items);
}

export function getFinishedCache(): FinishedCache | null {
  return lastGood;
}

export function setFinishedCache(items: FinishedItem[], at = Date.now()): void {
  lastGood = { items, at };
  emit(items);
}

export function subscribeFinished(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function resetActivityFinishedCache(): void {
  lastGood = null;
}

export function finishedKey(item: Pick<FinishedItem, "kind" | "id">): string {
  return `${item.kind}:${item.id}`;
}

export function removeFinishedLocal(kind: string, id: string): void {
  if (!lastGood) return;
  const next = lastGood.items.filter((i) => !(i.kind === kind && i.id === id));
  if (next.length === lastGood.items.length) return;
  lastGood = { items: next, at: lastGood.at };
  emit(next);
}

export function clearFinishedLocal(): void {
  if (!lastGood || lastGood.items.length === 0) return;
  lastGood = { items: [], at: lastGood.at };
  emit([]);
}

/**
 * Mark a finished item as seen (`POST /api/activity/finished/seen`, idempotent).
 * Optimistically removes it from the shared cache and ignores 404/network
 * errors so the app degrades gracefully when the route is absent.
 */
export async function markFinishedSeen(kind: string, id: string): Promise<void> {
  if (!kind || !id) return;
  removeFinishedLocal(kind, id);
  try {
    const res = await fetch("/api/activity/finished/seen", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ kind, id }),
      keepalive: true,
    });
    signedOut(res);
  } catch {
    // Best-effort; polling reconciles on the next tick.
  }
}

/** Dismiss a single finished chip (`POST /api/activity/finished/dismiss`). */
export async function dismissFinishedItem(kind: string, id: string): Promise<boolean> {
  try {
    const res = await fetch("/api/activity/finished/dismiss", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ kind, id }),
    });
    if (signedOut(res)) return false;
    if (res.ok || res.status === 404) {
      removeFinishedLocal(kind, id);
      return res.ok;
    }
    return false;
  } catch {
    return false;
  }
}

/** Clear all finished items (`POST /api/activity/finished/clear`). */
export async function clearFinishedItems(): Promise<boolean> {
  try {
    const res = await fetch("/api/activity/finished/clear", {
      method: "POST",
    });
    if (signedOut(res)) return false;
    if (res.ok || res.status === 404) {
      clearFinishedLocal();
      return res.ok;
    }
    return false;
  } catch {
    return false;
  }
}
