import type {
  WorkQueueKind,
  WorkQueueRef,
  WorkQueueResourceSnapshot,
  WorkQueueRole,
  WorkQueueRunningUnit,
  WorkQueueSnapshot,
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

type TranslateFn = ((key: string, params?: Record<string, string | number>) => string) & {
  has?: (key: string) => boolean;
};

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

/**
 * Resolve a resource's display label from i18n (`label_key`) or backend `label`.
 * Works for built-in resources (`model`, `app-build`, `web-capture`) and any
 * dynamically registered resource without hard-coding a resource list.
 */
export function resolveResourceLabel(
  resource: { name: string; label_key?: string; label?: string },
  t: TranslateFn,
): string {
  const rawKey = resource.label_key;
  if (rawKey) {
    const localKey = rawKey.startsWith("queue.") ? rawKey.slice("queue.".length) : rawKey;
    if (t.has ? t.has(localKey) : false) {
      return t(localKey);
    }
  }
  const byNameKey =
    resource.name === "model"
      ? "resource.model"
      : resource.name === "app-build"
        ? "resource.appBuild"
        : resource.name === "web-capture"
          ? "resource.webCapture"
          : `resource.${resource.name}`;
  if (t.has ? t.has(byNameKey) : false) {
    return t(byNameKey);
  }
  return resource.label?.trim() || resource.name;
}

/**
 * Resolve the ordered list of resource sections from a `WorkQueueSnapshot`.
 * Always renders whatever `snapshot.resources` returns from the API; falls back
 * to a single `model` section only for legacy single-resource payloads.
 */
export function resolveResources(snapshot: WorkQueueSnapshot): WorkQueueResourceSnapshot[] {
  if (Array.isArray(snapshot.resources) && snapshot.resources.length > 0) {
    return snapshot.resources;
  }
  return [
    {
      name: "model",
      label_key: "queue.resource.model",
      label: "Model work",
      capacity: snapshot.capacity,
      counts: snapshot.counts,
      running: snapshot.running,
      waiting: snapshot.waiting,
    },
  ];
}

/** Translate a work kind (`chat`, `card`, `cron`, `build`, `capture`, …) safely. */
export function resolveKindLabel(kind: WorkQueueKind, t: TranslateFn): string {
  const key = `kind.${kind}`;
  if (t.has ? t.has(key) : false) {
    return t(key);
  }
  return String(kind).replace(/[-_]/g, " ");
}

/**
 * Display title for a running/waiting unit. When the backend redacted `title`
 * to `null` (member/viewer viewing someone else's work), renders e.g.
 * `"Leo's chat"` / `"Yan's app build"`.
 */
export function displayUnitTitle(
  unit: Pick<WorkQueueRunningUnit | WorkQueueWaitingUnit, "title" | "user" | "kind">,
  t: TranslateFn,
): { text: string; redacted: boolean } {
  if (typeof unit.title === "string" && unit.title.trim() !== "") {
    return { text: unit.title, redacted: false };
  }
  const kindLabel = resolveKindLabel(unit.kind, t).toLowerCase();
  if (unit.user?.name) {
    const firstName = unit.user.name.trim().split(/\s+/)[0] || unit.user.name;
    return { text: t("redacted.userWork", { name: firstName, kind: kindLabel }), redacted: true };
  }
  return { text: t("redacted.systemWork", { kind: kindLabel }), redacted: true };
}

/** Deep link for a queue item when the work has a navigable surface. */
export function unitHref(ref: WorkQueueRef | null | undefined, profile: string): string | null {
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
  if (r.type === "build") {
    const app =
      typeof r.tool === "string" && r.tool
        ? r.tool
        : typeof r.app_name === "string" && r.app_name
          ? r.app_name
          : null;
    if (app) return `/tools?app=${encodeURIComponent(app)}`;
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
    case "build":
      return "bg-[var(--color-accent)]/15 text-[var(--color-accent)]";
    case "capture":
      return "bg-[var(--color-success)]/15 text-[var(--color-success)]";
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
