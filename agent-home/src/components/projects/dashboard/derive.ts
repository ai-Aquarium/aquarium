import type { ReadinessItem } from "@/components/projects/readiness";
import type {
  ClarifyStatus,
  ClarifySummary,
  ProjectBoardTask,
  ProjectBoardView,
  ProjectDetail,
  ProjectLinkKind,
  ProjectPlaybookResponse,
  ProjectRunBrief,
} from "@/types";

/**
 * Small, pure reads over the project detail + board that every Dashboard
 * card shares, so the hero, the "Needs you" list and the stepper can never
 * disagree about what is open, stalled or waiting.
 */

export function nowSeconds(): number {
  return Math.floor(Date.now() / 1000);
}

/** Every card on the board, archived ones dropped. */
export function boardTasks(board: ProjectBoardView | null): ProjectBoardTask[] {
  if (!board) return [];
  return board.columns
    .flatMap((column) => column.tasks)
    .filter((task) => task.status !== "archived");
}

/** Runs newest first. */
export function runsNewestFirst(project: ProjectDetail): ProjectRunBrief[] {
  return [...project.runs].sort((a, b) => b.run_no - a.run_no);
}

export function latestRun(project: ProjectDetail): ProjectRunBrief | null {
  return runsNewestFirst(project)[0] ?? null;
}

/** True when a run is paused for a person to pass its checkpoint. */
export function heldAtCheckpoint(
  run: Pick<ProjectRunBrief, "status" | "awaiting_continue"> | null | undefined,
): boolean {
  if (!run) return false;
  return run.status === "waiting" || (run.status === "running" && run.awaiting_continue === true);
}

/** The run the card counts describe: the open one, else the latest. */
export function currentRun(project: ProjectDetail): ProjectRunBrief | null {
  return openRun(project) ?? latestRun(project);
}

/**
 * The current run's cards, plus cards added by hand since it started.
 * Every card when no run exists or no card carries a run number.
 */
export function currentRunTasks(
  project: ProjectDetail,
  board: ProjectBoardView | null,
): ProjectBoardTask[] {
  const tasks = boardTasks(board).filter(
    (t) => t.project_id == null || t.project_id === project.id,
  );
  const run = currentRun(project);
  if (!run || !tasks.some((t) => t.run_no != null)) return tasks;
  return tasks.filter((t) =>
    t.run_no != null ? t.run_no === run.run_no : t.created_at >= run.started_at,
  );
}

/** True when a run was stopped or cancelled by a user (never a real failure). */
export function isUserStoppedRun(
  run: Pick<ProjectRunBrief, "status" | "stopped_by"> | null | undefined,
): boolean {
  if (!run || run.status !== "cancelled") return false;
  return Boolean(run.stopped_by) || run.status === "cancelled";
}

const USER_STOP_BLOCK_REASONS = new Set([
  "run stopped from agent-home",
  "run stopped by user",
]);

/**
 * Legacy stops (before stop_run archived the reclaimed card) left a blocked
 * card with `block_reason: "run stopped from agent-home"` on a cancelled run.
 * Filter those out so they never render as error blocks.
 */
export function isUserStoppedBlockCard(
  card: ProjectBoardTask,
  project: ProjectDetail,
): boolean {
  const reason = card.block_reason?.trim().toLowerCase();
  if (!reason || !USER_STOP_BLOCK_REASONS.has(reason)) return false;
  if (card.run_no == null) return true;
  const run = project.runs.find((r) => r.run_no === card.run_no);
  return run == null || isUserStoppedRun(run);
}

/** Done and total step counts for a stopped run from the board and playbook. */
export function stoppedRunStepCounts(
  run: ProjectRunBrief,
  board: ProjectBoardView | null,
  playbook: ProjectPlaybookResponse | null,
): { done: number; total: number } {
  const tasks = boardTasks(board);
  const forRun = tasks.filter((t) => t.run_no === run.run_no);
  const done = forRun.filter((t) => t.status === "done").length;
  const rev =
    run.playbook_rev != null
      ? playbook?.active?.rev === run.playbook_rev
        ? playbook.active
        : playbook?.revisions?.find((r) => r.rev === run.playbook_rev)
      : playbook?.active;
  const playbookSteps = rev?.steps?.length ?? 0;
  const total = Math.max(playbookSteps, forRun.length);
  return { done, total };
}

/** The run still holding the project's one open slot (running or waiting). */
export function openRun(project: ProjectDetail): ProjectRunBrief | null {
  return (
    runsNewestFirst(project).find(
      (run) => run.status === "running" || run.status === "waiting",
    ) ?? null
  );
}

/** Mirrors `_RUN_STALL_SECONDS` in `hermes_cli/projects_api.py`. */
export const RUN_STALL_SECONDS = 10 * 60;

/**
 * Whether a `running` run has no worker behind it — the same rule as the
 * server's `_run_stalled`, applied to the project board because the detail
 * read's run brief does not carry the per-run cards. A server-sent
 * `stalled` flag wins when present. With no board we cannot tell, so we
 * do not claim a stall.
 */
export function runStalled(
  run: ProjectRunBrief,
  board: ProjectBoardView | null,
  now: number = nowSeconds(),
): boolean {
  if (heldAtCheckpoint(run)) return false;
  if (typeof run.stalled === "boolean") return run.status === "running" && run.stalled;
  if (run.status !== "running" || !board) return false;
  const tasks = boardTasks(board);
  if (tasks.length === 0) return false;
  if (tasks.some((task) => task.status === "running" || task.status === "ready")) {
    return false;
  }
  if (tasks.some((task) => task.status === "blocked")) return true;
  return now - run.started_at > RUN_STALL_SECONDS;
}

/** Who on this box is a person (as opposed to a profile/worker/system). */
export function humanIds(project: ProjectDetail): Set<string> {
  const ids = new Set(project.members.map((member) => member.user_id));
  if (project.owner_user_id) ids.add(project.owner_user_id);
  return ids;
}

/**
 * Cards sitting in Triage that the agent made (a worker's `kanban_create`
 * or a decomposition) — the ones a person must approve before any worker
 * can pick them up. Cards a person filed, and a run's own checkpoint-held
 * successors (created by the run's trigger — a person, or `"projects"` for
 * a scheduled run), are not ours to approve here: Continue releases those.
 * Nor are an open run's own step cards outside a manual project: the run
 * moves each to Ready itself once the step before it is done.
 */
export function agentTriageCards(
  project: ProjectDetail,
  board: ProjectBoardView | null,
): ProjectBoardTask[] {
  const people = humanIds(project);
  const runQueues = project.autonomy !== "manual";
  const openRuns = new Set(
    project.runs.filter((run) => run.ended_at == null).map((run) => run.run_no),
  );
  return boardTasks(board).filter((task) => {
    if (task.status !== "triage") return false;
    if (runQueues && task.run_no != null && openRuns.has(task.run_no)) return false;
    const by = typeof task.created_by === "string" ? task.created_by : null;
    if (by === "projects") return false;
    return by === null || !people.has(by);
  });
}

export function blockedCards(board: ProjectBoardView | null): ProjectBoardTask[] {
  return boardTasks(board)
    .filter((task) => task.status === "blocked")
    .sort((a, b) => b.priority - a.priority || a.created_at - b.created_at);
}

const INPUT_KINDS: ProjectLinkKind[] = ["file", "memory", "reference", "sample"];

/** Any file / memory / reference / sample attached for the agent to read. */
export function hasInputs(project: ProjectDetail): boolean {
  return INPUT_KINDS.some((kind) => (project.links[kind] ?? []).length > 0);
}

export interface OutputCounts {
  /** Non-dropped outputs. */
  total: number;
  required: number;
  accepted: number;
  /** Delivered but not accepted. */
  delivered: number;
  inProgress: number;
  pending: number;
}

export function outputCounts(project: ProjectDetail): OutputCounts {
  const live = project.outputs.filter((output) => output.status !== "dropped");
  const count = (status: string) => live.filter((o) => o.status === status).length;
  return {
    total: live.length,
    required: live.filter((output) => Boolean(output.required)).length,
    accepted: count("accepted"),
    delivered: count("delivered"),
    inProgress: count("in_progress"),
    pending: count("pending"),
  };
}

/** Delivered outputs still waiting on a person's acceptance. */
export function awaitingAcceptance(project: ProjectDetail): number {
  return project.output_rollup?.awaiting_acceptance ?? outputCounts(project).delivered;
}

/** Every required output (or, with none marked required, every output) accepted. */
export function allOutputsAccepted(project: ProjectDetail): boolean {
  const live = project.outputs.filter((output) => output.status !== "dropped");
  if (live.length === 0) return false;
  const required = live.filter((output) => Boolean(output.required));
  const set = required.length > 0 ? required : live;
  return set.every((output) => output.status === "accepted");
}

export function firstUnmet(readiness: ReadinessItem[]): ReadinessItem | null {
  return readiness.find((item) => !item.ok) ?? null;
}

/** "“A”, “B” and “C”" — up to three titles, then "and N more". */
export function quoteTitles(titles: string[], max = 3): string {
  const quoted = titles.slice(0, max).map((title) => `“${title}”`);
  const rest = titles.length - quoted.length;
  if (rest > 0) return `${quoted.join(", ")} and ${rest} more`;
  if (quoted.length <= 1) return quoted.join("");
  return `${quoted.slice(0, -1).join(", ")} and ${quoted[quoted.length - 1]}`;
}

export function plural(n: number, one: string, many: string = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** "5 min" / "2 h" / "3 d" — how long something has been quiet. */
export function spanLabel(seconds: number): string {
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min`;
  if (seconds < 86_400) return `${Math.round(seconds / 3600)} h`;
  return `${Math.round(seconds / 86_400)} d`;
}

/** An active plan revision with at least one step. */
export function hasActivePlan(playbook: ProjectPlaybookResponse | null): boolean {
  return (playbook?.active?.steps ?? []).length > 0;
}

/**
 * The project's scope clarification summary. Older servers send no
 * `clarify` at all; that reads as "not started".
 */
export function clarifyOf(project: ProjectDetail): ClarifySummary {
  return (
    project.clarify ?? {
      status: "not_started",
      round: 0,
      open_count: 0,
      answered_count: 0,
      understanding: null,
      confirmed_at: null,
    }
  );
}

export function clarifyStatus(project: ProjectDetail): ClarifyStatus {
  return clarifyOf(project).status;
}

/**
 * Scope was never discussed, but the project is already past it — it has
 * an active plan or has run — so asking about scope now would only nag.
 */
export function scopeSkipped(
  project: ProjectDetail,
  playbook: ProjectPlaybookResponse | null,
): boolean {
  return (
    clarifyStatus(project) === "not_started" &&
    (hasActivePlan(playbook) || project.runs.length > 0)
  );
}

/**
 * Whether the Dashboard should suggest letting the agent ask about scope
 * before a plan exists: never discussed, no active plan, no plan revision
 * waiting, no runs. An unloaded plan (`null`) is unknown, so we stay quiet.
 */
export function suggestScopeFirst(
  project: ProjectDetail,
  playbook: ProjectPlaybookResponse | null,
): boolean {
  if (project.archived || project.status === "done") return false;
  if (playbook === null) return false;
  if (clarifyStatus(project) !== "not_started") return false;
  if (scopeSkipped(project, playbook)) return false;
  return (playbook.revisions ?? []).length === 0;
}

export interface RunProgressInfo {
  runNo: number;
  done: number;
  running: number;
  total: number;
  percent: number;
  currentStep: string | null;
  etaSeconds: number | null;
}

/**
 * Live progress for one run from the board's cards. Prefers cards tagged
 * with `run_no === runNo`; when none carry `run_no`, falls back to all
 * board cards if `fallbackToAll` is true. Uses the same 0.5-credit formula
 * as `RunView.completionOf`.
 */
export function runProgressFromBoard(
  runNo: number,
  board: ProjectBoardView | null,
  fallbackToAll = true,
): RunProgressInfo {
  const all = boardTasks(board);
  const scoped = all.filter((t) => t.run_no === runNo);
  const hasAnyRunTag = all.some((t) => t.run_no != null);
  const tasks =
    scoped.length > 0 ? scoped : fallbackToAll && !hasAnyRunTag ? all : [];
  const total = tasks.length;
  const done = tasks.filter((t) => t.status === "done").length;
  const runningCards = tasks.filter((t) => t.status === "running");
  const running = runningCards.length;
  const weighted = tasks.reduce(
    (sum, t) => sum + (t.status === "done" ? 1 : t.status === "running" ? 0.5 : 0),
    0,
  );
  const percent = total > 0 ? Math.round((100 * weighted) / total) : 0;
  const currentStep = runningCards[0]?.title ?? null;

  const doneSeconds = tasks
    .filter((t) => t.status === "done" && t.started_at != null && t.completed_at != null)
    .map((t) => Math.max(0, (t.completed_at as number) - (t.started_at as number)));
  const remaining = total - done;
  const etaSeconds =
    doneSeconds.length > 0 && remaining > 0
      ? Math.round((doneSeconds.reduce((a, b) => a + b, 0) / doneSeconds.length) * remaining)
      : null;

  return { runNo, done, running, total, percent, currentStep, etaSeconds };
}
