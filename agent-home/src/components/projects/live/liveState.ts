/**
 * The live status bar's derivations, kept pure so every state is testable
 * without a DOM: which one word the project is in, what is running, how far
 * the run has got, and what the person should do next.
 */
import type {
  ProjectBoardTask,
  ProjectBoardView,
  ProjectDetail,
  ProjectParkedReplan,
  ProjectRun,
  ProjectRunBrief,
} from "@/types";

export type LiveStateKind =
  | "working"
  | "needs_you"
  | "stalled"
  | "idle"
  | "stopping"
  | "stopped";

export const LIVE_STATE_LABEL: Record<LiveStateKind, string> = {
  working: "Working",
  needs_you: "Needs you",
  stalled: "Stalled",
  idle: "Idle",
  stopping: "Stopping…",
  stopped: "Stopped",
};

export type StopMode = "now" | "finish";

/** A Stop all the person asked for, as the bar remembers it. */
export interface StopRequest {
  runNo: number;
  mode: StopMode;
  /** `pending` until the server confirms; then `done`. */
  phase: "pending" | "done";
}

export interface LiveTask {
  id: string;
  title: string;
  /** The worker profile on it (the card's assignee). */
  profile: string | null;
  startedAt: number | null;
  /** 1-based position among the run's steps, when the run lists it. */
  stepIndex: number | null;
  stepTotal: number | null;
  /** The run the card belongs to, when the board says. */
  runNo?: number | null;
}

export type LivePrimary =
  | { kind: "stop_all"; runNo: number }
  | { kind: "continue"; runNo: number }
  | { kind: "close"; runNo: number }
  | { kind: "start" };

/**
 * A block-loop-parked card's state, e.g. "parked after 3 blocks —
 * re-planning". The card is never restarted automatically; the server
 * drafts a revised plan once per parking (an autonomous project then
 * activates it unless it repeats the stuck step).
 */
export function parkedText(wait: {
  block_recurrences?: number;
  replan?: ProjectParkedReplan;
}): string {
  const n = wait.block_recurrences;
  const head = n ? `parked after ${n} blocks` : "parked after repeated blocks";
  const replan = wait.replan;
  if (replan?.status === "proposed") {
    return `${head} — a revised plan${replan.rev ? ` (revision ${replan.rev})` : ""} is ready for review in the Plan panel`;
  }
  if (replan?.status === "held") {
    return `${head} — a revised plan${replan.rev ? ` (revision ${replan.rev})` : ""} is waiting for your review${replan.detail ? ` (not activated automatically: ${replan.detail})` : ""}`;
  }
  if (replan?.status === "activated") {
    return `${head} — re-planned automatically${replan.rev ? ` (plan revision ${replan.rev})` : ""}`;
  }
  if (replan?.status === "failed") return `${head} — the re-plan failed`;
  return `${head} — re-planning`;
}

export interface LiveState {
  kind: LiveStateKind;
  label: string;
  /** The open run (or the last one, when idle). */
  runNo: number | null;
  runStartedAt: number | null;
  /** Board cards a worker is on right now. */
  running: LiveTask[];
  /** The run's inline steps are streaming in the web server's process. */
  inlineRunning: boolean;
  done: number;
  inProgress: number;
  total: number;
  /** Whether done/total count the open run's steps or the whole board. */
  countScope: "run" | "board";
  triage: number;
  blocked: number;
  /** "Next for you: …" — never empty. */
  nextForYou: string;
  primary: LivePrimary | null;
  /** Stop all is offered (an open run that is not already stopping). */
  canStopAll: boolean;
}

export interface LiveInputs {
  /** The open run's full row (cards, `stalled`, checkpoint), when loaded. */
  run?: ProjectRun | null;
  /** Inline steps are currently streaming (from `useRunActivity`). */
  inlineActive?: boolean;
  stop?: StopRequest | null;
  /** The open run to follow when several are live. */
  runNo?: number | null;
}

const OPEN = new Set(["running", "waiting", "blocked"]);
const ACTIVE = new Set(["running", "waiting"]);

export const DEFAULT_MAX_ACTIVE_RUNS = 3;

/** The open run to follow: `runNo` when it is still open, else the first. */
export function openRunOf(
  project: ProjectDetail,
  runNo?: number | null,
): ProjectRunBrief | undefined {
  const picked =
    runNo != null
      ? project.runs.find((run) => run.run_no === runNo && OPEN.has(run.status))
      : undefined;
  return picked ?? project.runs.find((run) => OPEN.has(run.status));
}

/** Runs holding an active-run slot (`running`/`waiting`), oldest first. */
export function activeRunsOf(project: ProjectDetail): ProjectRunBrief[] {
  return project.runs
    .filter((run) => ACTIVE.has(run.status))
    .sort((a, b) => a.run_no - b.run_no);
}

export function activeRunLimit(project: ProjectDetail): number {
  return project.max_active_runs ?? DEFAULT_MAX_ACTIVE_RUNS;
}

function boardTasks(board: ProjectBoardView | null): ProjectBoardTask[] {
  const seen = new Set<string>();
  const out: ProjectBoardTask[] = [];
  for (const column of board?.columns ?? []) {
    for (const task of column.tasks) {
      if (seen.has(task.id)) continue;
      seen.add(task.id);
      out.push(task);
    }
  }
  return out;
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function liveState(
  project: ProjectDetail,
  board: ProjectBoardView | null,
  inputs: LiveInputs = {},
): LiveState {
  const tasks = boardTasks(board).filter(
    (t) => t.project_id == null || t.project_id === project.id,
  );
  const open = openRunOf(project, inputs.runNo);
  const detail =
    open && inputs.run && inputs.run.run_no === open.run_no ? inputs.run : null;
  const runCards = detail?.cards ?? [];
  const stepOf = new Map(runCards.map((c, i) => [c.task_id, i + 1]));

  // Several runs live: follow the chosen run's cards only.
  const followRun = activeRunsOf(project).length > 1 && open ? open.run_no : null;
  const running: LiveTask[] = tasks
    .filter((t) => t.status === "running")
    .filter((t) => followRun == null || t.run_no === followRun)
    .map((t) => ({
      id: t.id,
      title: t.title,
      profile: t.assignee,
      startedAt: t.started_at,
      stepIndex: stepOf.get(t.id) ?? null,
      stepTotal: stepOf.has(t.id) ? runCards.length : null,
      runNo: t.run_no ?? null,
    }));
  const triageTasks = tasks.filter((t) => t.status === "triage");
  const triage = triageTasks.length;
  // Triage that is a queue, not a wait for a person: Start already approved
  // this run's cards (Task mode), or — outside a manual project — the run
  // moves its own step cards to Ready as the steps before them finish.
  const queued =
    open?.auto_approve === true
      ? triage
      : project.autonomy !== "manual"
        ? triageTasks.filter((t) => stepOf.has(t.id)).length
        : 0;
  const awaiting = triage - queued;
  const blocked = tasks.filter((t) => t.status === "blocked").length;
  const inlineRunning =
    !!open && open.status === "running" && inputs.inlineActive === true;

  let total: number;
  let done: number;
  let inProgress: number;
  let countScope: "run" | "board";
  const openRunTasks = open
    ? tasks.filter((t) => t.run_no === open.run_no && t.status !== "archived")
    : [];
  if (detail && runCards.length > 0) {
    total = runCards.length;
    done = runCards.filter((c) => c.status === "done").length;
    inProgress = runCards.filter((c) => c.status === "running").length;
    countScope = "run";
  } else if (openRunTasks.length > 0) {
    // Before the run row loads: this run's board cards, never the whole
    // board (an earlier run's finished cards would inflate the count).
    total = openRunTasks.length;
    done = openRunTasks.filter((t) => t.status === "done").length;
    inProgress = openRunTasks.filter((t) => t.status === "running").length;
    countScope = "run";
  } else {
    total = project.card_rollup.total;
    done = project.card_rollup.done;
    inProgress = running.length;
    countScope = "board";
  }

  const base = {
    runNo: open?.run_no ?? project.runs[0]?.run_no ?? null,
    runStartedAt: open?.started_at ?? null,
    running,
    inlineRunning,
    done,
    inProgress,
    total,
    countScope,
    triage,
    blocked,
  };
  const make = (
    kind: LiveStateKind,
    nextForYou: string,
    primary: LivePrimary | null,
    canStopAll: boolean,
  ): LiveState => ({
    ...base,
    kind,
    label: LIVE_STATE_LABEL[kind],
    nextForYou,
    primary: project.archived ? null : primary,
    canStopAll: !project.archived && canStopAll,
  });

  const stop = inputs.stop;
  if (stop && (!open || open.run_no === stop.runNo)) {
    if (stop.phase === "pending") {
      return make("stopping", "nothing — the run is stopping. Work already done is kept.", null, false);
    }
    if (stop.mode === "finish" && running.length > 0) {
      return make(
        "stopping",
        `nothing — ${plural(running.length, "running step")} will finish, then run ${stop.runNo} stops.`,
        null,
        false,
      );
    }
    return make(
      "stopped",
      "start the next iteration when you're ready. Work already done is kept.",
      project.status === "active" ? { kind: "start" } : null,
      false,
    );
  }

  if (!open) {
    const last = project.runs[0];
    // Cards waiting in Triage are the actionable thing — mention them
    // before the last run's fate so "failed" doesn't bury the real ask.
    const next =
      project.status !== "active"
        ? "activate the project to start running it."
        : triage > 0
          ? `approve ${plural(triage, "card")} waiting in Triage, then start the next iteration.`
          : last?.status === "failed"
            ? `run ${last.run_no} failed — open it to see why, or start the next iteration.`
            : "start the next iteration when you're ready, or tell the agent what to change below.";
    return make(
      "idle",
      next,
      project.status === "active" ? { kind: "start" } : null,
      false,
    );
  }

  const busy = running.length > 0 || inlineRunning;
  const checkpoint =
    detail?.checkpoint_wait?.gate_name ??
    open.gate_name ??
    detail?.checkpoint_wait?.checkpoint_title ??
    open.checkpoint_title ??
    null;
  const held =
    open.status === "waiting" ||
    open.status === "blocked" ||
    ((detail?.awaiting_continue ?? open.awaiting_continue) === true && !busy);
  if (held) {
    return make(
      "needs_you",
      checkpoint
        ? `review “${checkpoint}”, then continue run ${open.run_no}.`
        : `run ${open.run_no} is waiting on you — check it, then continue.`,
      { kind: "continue", runNo: open.run_no },
      true,
    );
  }

  const humanWait = detail?.waiting_on_you?.[0];
  if (humanWait && !busy) {
    return make(
      "needs_you",
      humanWait.parked
        ? `“${humanWait.title ?? humanWait.task_id}” was ${parkedText(humanWait)}. Review the revised plan, or answer the card and re-run it.`
        : `answer “${humanWait.title ?? humanWait.task_id}” so run ${open.run_no} can continue.`,
      { kind: "stop_all", runNo: open.run_no },
      true,
    );
  }

  if (busy) {
    const next = detail?.awaiting_continue
      ? `review the checkpoint${checkpoint ? ` “${checkpoint}”` : ""}, then continue run ${open.run_no}.`
      : awaiting > 0
        ? `${plural(awaiting, "card")} wait${awaiting === 1 ? "s" : ""} in Triage for your approval.`
        : queued > 0
          ? `nothing right now. ${plural(queued, "step")} queued; ${queued === 1 ? "it starts" : "they start"} on ${queued === 1 ? "its" : "their"} own as work frees up.`
          : "nothing right now. You'll be told when the agent needs you.";
    return make("working", next, { kind: "stop_all", runNo: open.run_no }, true);
  }

  if (detail?.stalled === true) {
    const next =
      // A stalled run moved nothing on its own, so its step cards still
      // sitting in Triage do need a person — unless Start approved them.
      triage > 0 && open.auto_approve !== true
        ? `approve ${plural(triage, "card")} waiting in Triage so work can continue.`
        : blocked > 0
          ? `unblock ${plural(blocked, "card")} so work can continue.`
          : `close run ${open.run_no}, or start it again.`;
    return make("stalled", next, { kind: "close", runNo: open.run_no }, true);
  }

  // Open, nothing running, and the server does not call it stalled: the
  // next step is queued for a worker to pick up.
  return make(
    "working",
    "nothing right now — the next step is waiting for a worker.",
    { kind: "stop_all", runNo: open.run_no },
    true,
  );
}

// ── Time ──────────────────────────────────────────────────────────────────

/** Silence over this many seconds turns the row amber. */
export const QUIET_AFTER_S = 60;
/** …and over this many, red. */
export const SILENT_AFTER_S = 300;

export type SilenceLevel = "ok" | "quiet" | "silent";

export function silenceLevel(seconds: number | null): SilenceLevel {
  if (seconds == null) return "ok";
  if (seconds > SILENT_AFTER_S) return "silent";
  if (seconds > QUIET_AFTER_S) return "quiet";
  return "ok";
}

/** "45s" · "6m 12s" · "1h 4m" — a running task's elapsed time. */
export function elapsedLabel(seconds: number | null): string {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

/** "12 min ago" · "just now" — when the run started. */
export function startedAgo(seconds: number | null): string {
  if (seconds == null) return "";
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return "just now";
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

/** The newest `n` non-empty lines, oldest first (newest at the bottom). */
export function lastLines(text: string, n = 4): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(-n);
}

/** Done and in-progress widths for the progress bar, in percent. */
export function progressSegments(done: number, inProgress: number, total: number) {
  if (total <= 0) return { done: 0, inProgress: 0 };
  const d = Math.min(100, Math.round((done / total) * 100));
  const p = Math.min(100 - d, Math.round((inProgress / total) * 100));
  return { done: d, inProgress: p };
}
