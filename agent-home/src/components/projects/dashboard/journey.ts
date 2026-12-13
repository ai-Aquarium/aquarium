import type { DashIntent, NextAction } from "@/components/projects/dashboard/nextAction";
import { latestRun, openRun } from "@/components/projects/dashboard/derive";
import type { ReadinessItem } from "@/components/projects/readiness";
import type { ProjectDetail } from "@/types";

/** The five stops every project passes through, in order. */
export type JourneyPhase = "setup" | "ready" | "running" | "review" | "done";

export const JOURNEY_STEPS: { phase: JourneyPhase; label: string }[] = [
  { phase: "setup", label: "Set up" },
  { phase: "ready", label: "Ready" },
  { phase: "running", label: "Running" },
  { phase: "review", label: "Review" },
  { phase: "done", label: "Done" },
];

/** The five-stop track shown in the status bar: Brief → Questions → Plan → Run N → Review. */
export type TrackStop = "brief" | "questions" | "plan" | "run" | "review";

export const TRACK_STOPS: { stop: TrackStop; label: string }[] = [
  { stop: "brief", label: "Brief" },
  { stop: "questions", label: "Questions" },
  { stop: "plan", label: "Plan" },
  { stop: "run", label: "Run 1" },
  { stop: "review", label: "Review" },
];

/** Which run number the "Run N" track stop refers to (1 before any run). */
export function trackRunNo(project: ProjectDetail): number {
  return openRun(project)?.run_no ?? latestRun(project)?.run_no ?? 1;
}

/**
 * Where the project stands on Brief → Questions → Plan → Run N → Review.
 * Returns `allDone: true` once the project itself is done or archived so all
 * five stops render checked off.
 */
export function trackStop(
  project: ProjectDetail,
  readiness: ReadinessItem[],
  action: NextAction,
): { stop: TrackStop; allDone: boolean } {
  if (action.state === "archived" || action.state === "done" || project.status === "done") {
    return { stop: "review", allDone: true };
  }
  if (
    action.state === "waiting" ||
    action.state === "stalled" ||
    action.state === "failed" ||
    action.state === "stopped" ||
    action.state === "working"
  ) {
    return { stop: "run", allDone: false };
  }
  if (action.state === "ready") {
    return { stop: "run", allDone: false };
  }
  if (action.state === "idle") {
    if (
      action.key === "mark_done" ||
      project.outputs.some((o) => o.status === "delivered" || o.status === "accepted")
    ) {
      return { stop: "review", allDone: false };
    }
    return { stop: "run", allDone: false };
  }
  // needs_you
  if (action.key === "outputs") {
    return { stop: openRun(project) ? "run" : "review", allDone: false };
  }
  if (action.key === "triage" || action.key.startsWith("blocked:")) {
    return { stop: "run", allDone: false };
  }
  if (action.key.startsWith("scope:")) {
    return { stop: "questions", allDone: false };
  }
  if (
    project.status === "needs_completion" ||
    action.key === "readiness:outputs" ||
    action.key === "readiness:profile"
  ) {
    return { stop: "brief", allDone: false };
  }
  if (action.key === "readiness:plan" || action.key === "readiness:status") {
    return { stop: "plan", allDone: false };
  }
  const runnable = readiness.every((item) => item.ok);
  const everRan = latestRun(project) !== null || project.card_rollup.done > 0;
  if (everRan || runnable) return { stop: "run", allDone: false };
  return { stop: "plan", allDone: false };
}

/**
 * Where the project stands on Set up → Ready → Running → Review → Done,
 * read off the same `nextAction()` the bar's button comes from, so the
 * highlighted step and the button can never disagree.
 */
export function journeyPhase(
  project: ProjectDetail,
  readiness: ReadinessItem[],
  action: NextAction,
): JourneyPhase {
  if (action.state === "archived" || action.state === "done") return "done";
  if (project.status === "done") return "done";
  if (action.state === "ready") return "ready";
  if (
    action.state === "waiting" ||
    action.state === "stalled" ||
    action.state === "failed" ||
    action.state === "stopped" ||
    action.state === "working"
  ) {
    return "running";
  }
  const everRan = latestRun(project) !== null || project.card_rollup.done > 0;
  if (action.state === "idle") {
    if (action.key === "mark_done") return "review";
    return project.outputs.some((o) => o.status === "delivered" || o.status === "accepted")
      ? "review"
      : "running";
  }
  // needs_you: which kind of help is asked for decides the stop.
  // An older run's output waiting while a newer run works: still running.
  if (action.key === "outputs") return openRun(project) ? "running" : "review";
  if (action.key === "triage" || action.key.startsWith("blocked:")) return "running";
  if (project.status === "needs_completion") return "setup";
  const runnable = readiness.every((item) => item.ok);
  if (action.key.startsWith("readiness:") || action.key.startsWith("scope:")) {
    if (!everRan) return "setup";
    // A paused project that already ran is one click from going again.
    return action.key === "readiness:status" ? "ready" : "running";
  }
  if (!everRan) return runnable ? "ready" : "setup";
  return "running";
}

/** The short "next:" phrase per readiness check. */
export const READINESS_NEXT: Record<ReadinessItem["key"], string> = {
  outputs: "declare an output",
  profile: "pick a profile to run on",
  plan: "write the plan",
  status: "activate the project",
};

export interface ReadinessProgress {
  ok: number;
  total: number;
  next: ReadinessItem | null;
}

export function readinessProgress(readiness: ReadinessItem[]): ReadinessProgress {
  return {
    ok: readiness.filter((item) => item.ok).length,
    total: readiness.length,
    next: readiness.find((item) => !item.ok) ?? null,
  };
}

/** "2 of 4 ready — next: declare an output", or null once all are ready. */
export function readinessLine(readiness: ReadinessItem[]): string | null {
  const { ok, total, next } = readinessProgress(readiness);
  if (!next) return null;
  return `${ok} of ${total} ready — next: ${READINESS_NEXT[next.key]}`;
}

/** Mirrors the API gates (`_require_write`, `judgement=True` for member acts). */
const LEAD_ONLY = new Set<DashIntent["kind"]>(["activate", "mark_done", "first_run"]);
const MEMBER_ACTS = new Set<DashIntent["kind"]>([
  "start_run",
  "continue_run",
  "resume_run",
  "retry_task",
  "approve_cards",
  "unblock_card",
]);

/**
 * Why the person in front of the page cannot press the primary button, said
 * before the click instead of as a 403 after it. Null when they can.
 */
export function primaryBlockedReason(
  intent: DashIntent,
  { canLead, canAct }: { canLead: boolean; canAct: boolean },
): string | null {
  if (LEAD_ONLY.has(intent.kind) && !canLead) {
    return "Only the project owner or a lead can do this step.";
  }
  if (MEMBER_ACTS.has(intent.kind) && !canAct) {
    return "Viewers can't do this step — ask a member or the owner.";
  }
  return null;
}
