import type {
  WorkQueueKind,
  WorkQueueRef,
  WorkQueueRole,
  WorkQueueWaitingUnit,
} from "@/types";

export const PRIORITY_LEVELS = [1, 2, 3, 4, 5] as const;
export const AGING_OPTIONS = [1, 2, 5, 10, 15, 30] as const;
export const WORK_QUEUE_ROLES: readonly WorkQueueRole[] = [
  "owner",
  "admin",
  "member",
  "viewer",
];

/** Format a duration in whole seconds as `"12s"`, `"3m 45s"`, or `"1h 12m"`. */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s`;
  const mins = Math.floor(s / 60);
  const remS = s % 60;
  if (mins < 60) return remS > 0 ? `${mins}m ${remS}s` : `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const remM = mins % 60;
  return remM > 0 ? `${hrs}h ${remM}m` : `${hrs}h`;
}

/** Whole minutes waited, clamped to at least 1 for aging copy. */
export function waitedMinutes(seconds: number): number {
  return Math.max(1, Math.floor(Math.max(0, seconds) / 60));
}

/** Deep link for a queue item when the work has a navigable surface. */
export function unitHref(ref: WorkQueueRef | undefined, profile: string): string | null {
  if (!ref || typeof ref !== "object") return null;
  const r = ref as Record<string, unknown>;
  if (
    r.type === "chat" &&
    typeof r.session_id === "string" &&
    r.session_id &&
    !r.session_id.includes(":")
  ) {
    const params = new URLSearchParams({ session: r.session_id });
    if (profile && profile !== "default") params.set("profile", profile);
    return `/chat?${params.toString()}`;
  }
  if (
    r.type === "card" &&
    typeof r.project_id === "string" &&
    r.project_id &&
    typeof r.card_id === "string" &&
    r.card_id
  ) {
    return `/projects/${encodeURIComponent(r.project_id)}/cards/${encodeURIComponent(r.card_id)}`;
  }
  if (r.type === "cron" && typeof r.job_id === "string" && r.job_id) {
    const params = new URLSearchParams({ schedule: "set", job: r.job_id });
    if (profile && profile !== "default") params.set("profile", profile);
    return `/projects?${params.toString()}`;
  }
  return null;
}

/**
 * Predict 1-based queue position for `unitId` if its base priority is changed
 * to `nextPriority`, matching the backend ordering:
 *   1. effective_priority asc (changing priority resets aging to 0)
 *   2. watched chat ahead of non-watched at equal priority
 *   3. enqueued_at asc (FIFO)
 */
export function predictPosition(
  waiting: readonly WorkQueueWaitingUnit[],
  unitId: string,
  nextPriority: number,
): number {
  const target = waiting.find((u) => u.id === unitId);
  if (!target) return 1;
  const simulated = waiting.map((u) =>
    u.id === unitId
      ? { ...u, priority: nextPriority, effective_priority: nextPriority, aged_levels: 0 }
      : u,
  );
  simulated.sort((a, b) => {
    if (a.effective_priority !== b.effective_priority) {
      return a.effective_priority - b.effective_priority;
    }
    const aw = a.kind === "chat" && a.watched ? 0 : 1;
    const bw = b.kind === "chat" && b.watched ? 0 : 1;
    if (aw !== bw) return aw - bw;
    return a.enqueued_at.localeCompare(b.enqueued_at);
  });
  const idx = simulated.findIndex((u) => u.id === unitId);
  return idx >= 0 ? idx + 1 : 1;
}

/** Visual pill styling for priority level 1 (highest) through 5 (lowest). */
export function priorityBadgeClass(level: number): string {
  switch (level) {
    case 1:
      return "border-[var(--color-danger)]/35 bg-[var(--color-danger)]/15 text-[var(--color-danger)]";
    case 2:
      return "border-[var(--color-warn)]/35 bg-[var(--color-attention-bg)] text-[var(--color-warn-text)]";
    case 3:
      return "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-text)]";
    case 4:
      return "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-muted)]";
    default:
      return "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)]";
  }
}

/** Visual pill styling for work kind badges. */
export function kindBadgeClass(kind: WorkQueueKind): string {
  switch (kind) {
    case "chat":
      return "bg-[var(--color-accent)]/15 text-[var(--color-accent)]";
    case "card":
      return "bg-[var(--color-surface-2)] text-[var(--color-text)]";
    case "cron":
      return "bg-[var(--color-attention-bg)] text-[var(--color-warn-text)]";
    case "triage":
      return "bg-[var(--color-surface-2)] text-[var(--color-muted)]";
    default:
      return "bg-[var(--color-surface-2)] text-[var(--color-muted)]";
  }
}

/** Default priority for a waiting unit's role (or system work). */
export function defaultPriorityForUnit(
  unit: Pick<WorkQueueWaitingUnit, "role">,
  rolePriority: Record<WorkQueueRole, number>,
  systemPriority: number,
): number {
  return unit.role ? rolePriority[unit.role] : systemPriority;
}
