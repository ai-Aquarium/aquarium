import type { ReadinessItem } from "@/components/projects/readiness";
import type { ProjectTab } from "@/components/projects/tabs/types";
import {
  agentTriageCards,
  allOutputsAccepted,
  awaitingAcceptance,
  blockedCards,
  clarifyOf,
  firstUnmet,
  heldAtCheckpoint,
  isUserStoppedBlockCard,
  isUserStoppedRun,
  latestRun,
  nowSeconds,
  openRun,
  plural,
  quoteTitles,
  runProgressFromBoard,
  runsNewestFirst,
  runStalled,
  spanLabel,
  stoppedRunStepCounts,
  suggestScopeFirst,
  type RunProgressInfo,
} from "@/components/projects/dashboard/derive";
import { durationLabel } from "@/components/projects/format";
import { awaitingByRun, outputsNoun, outputsPhrase } from "@/components/projects/live/runLabels";
import enExecution from "@/i18n/messages/en/execution.json";
import { createTranslator, type Translator } from "@/i18n/translate";
import type {
  PlaybookStep,
  ProjectBoardTask,
  ProjectBoardView,
  ProjectDetail,
  ProjectPlaybookResponse,
  ProjectRunBrief,
} from "@/types";

/**
 * What one Dashboard button does. Mutations (`continue_run`, `resume_run`,
 * `approve_cards`, `start_run`, `unblock_card`, `activate`, `mark_done`) are
 * fired through `useProjectAction`; the rest only move the person somewhere.
 */
export type DashIntent =
  | { kind: "continue_run"; runNo: number }
  | { kind: "resume_run"; runNo: number }
  | { kind: "retry_task" }
  | { kind: "approve_cards"; taskIds: string[]; startRun: boolean }
  | { kind: "start_run" }
  | { kind: "first_run"; rev: number }
  | { kind: "unblock_card"; taskId: string }
  | { kind: "activate" }
  | { kind: "mark_done" }
  | { kind: "navigate"; tab: ProjectTab }
  | { kind: "open_run"; runNo: number }
  | { kind: "open_card"; taskId: string }
  | { kind: "change_request" };

export interface DashAction {
  label: string;
  /** What the button says while in flight (mutations only). */
  pendingLabel?: string;
  /** One line saying exactly what clicking it does. */
  effect: string;
  intent: DashIntent;
}

const MUTATIONS = new Set<DashIntent["kind"]>([
  "continue_run",
  "resume_run",
  "retry_task",
  "approve_cards",
  "start_run",
  "first_run",
  "unblock_card",
  "activate",
  "mark_done",
]);

export function isMutation(intent: DashIntent): boolean {
  return MUTATIONS.has(intent.kind);
}

export type NeedsYouGroup =
  | "run"
  | "triage"
  | "scope"
  | "blocked"
  | "outputs"
  | "readiness";

/** Rank order of the groups — optional inputs never take the primary action. */
export const NEEDS_YOU_ORDER: NeedsYouGroup[] = [
  "run",
  "triage",
  "scope",
  "blocked",
  "outputs",
  "readiness",
];

export type DashTone = "danger" | "warning" | "accent" | "info" | "calm";

export interface NeedsYouItem {
  key: string;
  group: NeedsYouGroup;
  tone: DashTone;
  title: string;
  detail: string;
  action: DashAction;
  secondary?: DashAction;
}

export type NextActionState =
  | "waiting"
  | "stalled"
  | "failed"
  | "stopped"
  | "needs_you"
  | "working"
  | "idle"
  | "ready"
  | "done"
  | "archived";

export interface NextAction {
  key: string;
  state: NextActionState;
  tone: DashTone;
  headline: string;
  why: string;
  primary: DashAction;
  secondary: DashAction | null;
  /** True whenever a person has to do something for work to move. */
  needsPerson: boolean;
  /** Present during a live working run so the status bar can render progress. */
  progress?: RunProgressInfo;
}

export interface DashboardInput {
  project: ProjectDetail;
  board: ProjectBoardView | null;
  readiness: ReadinessItem[];
  playbook: ProjectPlaybookResponse | null;
  /** Owner, lead or box admin — who may steer the project. Defaults to true. */
  canLead?: boolean;
  /** Epoch seconds; injectable for tests. */
  now?: number;
  /** Optional `execution` translator for localised stopped-run copy. */
  tExecution?: Translator;
}

const defaultExecutionT = createTranslator({ execution: enExecution }, "execution");

const CHANGE: DashAction = {
  label: "Tell the agent what to change",
  effect: "Opens the change box. Nothing runs until you confirm.",
  intent: { kind: "change_request" },
};

function openRunAction(runNo: number, label: string): DashAction {
  return {
    label,
    effect: `Opens run ${runNo}'s page.`,
    intent: { kind: "open_run", runNo },
  };
}

function startRunAction(project: ProjectDetail, playbook: ProjectPlaybookResponse | null): DashAction {
  const next = (latestRun(project)?.run_no ?? 0) + 1;
  const rev = playbook?.active?.rev;
  return {
    label: "Start run",
    pendingLabel: "Starting…",
    effect: `Starts run ${next}${rev != null ? ` with plan rev ${rev}` : ""}.`,
    intent: { kind: "start_run" },
  };
}

const READINESS_FIX: Record<
  ReadinessItem["key"],
  { title: string; label: string }
> = {
  outputs: { title: "Say what this project delivers", label: "Add an output" },
  profile: { title: "Pick a profile to run on", label: "Open Settings" },
  plan: { title: "The project has no plan to follow", label: "Open the plan" },
  status: { title: "Activate the project", label: "Activate" },
};

const OPEN_SCOPE: DashAction = {
  label: "Open Scope",
  effect: "Opens the Scope tab.",
  intent: { kind: "navigate", tab: "scope" },
};

/**
 * The scope conversation, when it waits on a person: questions to answer,
 * an understanding to confirm, or — before any plan or run exists — the
 * suggestion to let the agent ask first. A soft gate: drafting the plan
 * directly is always offered beside it.
 */
function scopeItem(
  project: ProjectDetail,
  playbook: ProjectPlaybookResponse | null,
  canLead: boolean,
): NeedsYouItem | null {
  const clarify = clarifyOf(project);
  if (clarify.status === "open") {
    const n = Math.max(1, clarify.open_count);
    return {
      key: "scope:open",
      group: "scope",
      tone: "accent",
      title: `The agent has ${plural(n, "question")} about scope`,
      detail: "Answer or skip them; the plan is drafted from what you say.",
      action: { ...OPEN_SCOPE, label: n === 1 ? "Answer it" : "Answer them" },
    };
  }
  if (clarify.status === "answered") {
    if (playbook && (playbook.active || playbook.revisions.length > 0)) return null;
    return {
      key: "scope:answered",
      group: "scope",
      tone: "accent",
      title: "Answers saved — draft the plan",
      detail: "Your answers are ready. Draft the plan from what you said.",
      action: { ...OPEN_SCOPE, label: "Draft the plan" },
    };
  }
  if (canLead && suggestScopeFirst(project, playbook)) {
    return {
      key: "scope:start",
      group: "scope",
      tone: "accent",
      title: "Let the agent ask about scope first",
      detail: "It reads the brief and your inputs, then checks the goal, audience and format with you before it plans.",
      action: {
        label: "Let the agent ask",
        effect: "Opens Scope, where the agent asks 3–7 questions about the goal and scope. Nothing runs.",
        intent: { kind: "navigate", tab: "scope" },
      },
      secondary: {
        label: "Draft the plan directly",
        effect: "Opens the Plan tab.",
        intent: { kind: "navigate", tab: "plan" },
      },
    };
  }
  return null;
}

function firstRunPlanRev(
  project: ProjectDetail,
  playbook: ProjectPlaybookResponse | null,
  item: ReadinessItem,
): number | null {
  if (latestRun(project) !== null) return null;
  if (project.status !== "planning" && project.status !== "active") return null;
  if (item.key === "plan") {
    if (playbook?.active) return null;
    const proposed = (playbook?.revisions ?? []).filter((r) => !r.active);
    if (proposed.length === 0) return null;
    return proposed.reduce((a, b) => (b.rev > a.rev ? b : a)).rev;
  }
  if (item.key === "status" && project.status === "planning") {
    return playbook?.active?.rev ?? null;
  }
  return null;
}

function readinessItem(
  item: ReadinessItem,
  project: ProjectDetail,
  playbook: ProjectPlaybookResponse | null,
): NeedsYouItem {
  const firstRev = firstRunPlanRev(project, playbook, item);
  if (firstRev != null) {
    const activatesProject = project.status === "planning";
    const activatesPlan = !playbook?.active;
    return {
      key: `readiness:${item.key}`,
      group: "readiness",
      tone: "accent",
      title: activatesPlan
        ? `Plan v${firstRev} is ready for your approval`
        : "Ready to start Run 1",
      detail: item.hint,
      action: {
        label: "Approve plan & start Run 1",
        pendingLabel: "Starting Run 1…",
        effect: `Makes plan v${firstRev} active${activatesProject ? ", activates the project," : ""} and starts Run 1.`,
        intent: { kind: "first_run", rev: firstRev },
      },
      secondary: activatesPlan
        ? {
            label: "Review the plan",
            effect: "Opens the Plan tab.",
            intent: { kind: "navigate", tab: "plan" },
          }
        : undefined,
    };
  }
  const fix = READINESS_FIX[item.key];
  if (item.key === "status") {
    return {
      key: "readiness:status",
      group: "readiness",
      tone: "accent",
      title: fix.title,
      detail: "Runs can only start once it is active.",
      action: {
        label: fix.label,
        pendingLabel: "Activating…",
        effect: "Sets the project to Active so runs can start.",
        intent: { kind: "activate" },
      },
    };
  }
  const tab: ProjectTab = item.tab ?? "settings";
  const title =
    item.key === "plan" && /waiting/.test(item.hint)
      ? "A plan revision is waiting for you"
      : fix.title;
  return {
    key: `readiness:${item.key}`,
    group: "readiness",
    tone: "accent",
    title,
    detail: item.hint,
    action: {
      label: item.key === "plan" && /waiting/.test(item.hint) ? "Review the plan" : fix.label,
      effect: `Opens the ${tab[0].toUpperCase()}${tab.slice(1)} tab.`,
      intent: { kind: "navigate", tab },
    },
  };
}

function stallWhy(
  project: ProjectDetail,
  board: ProjectBoardView | null,
  startedAt: number,
  now: number,
): string {
  const blocked = blockedCards(board);
  const triage = agentTriageCards(project, board);
  if (triage.length > 0) {
    return `${quoteTitles(triage.map((t) => t.title))} ${triage.length === 1 ? "is" : "are"} waiting in Triage, so no worker can pick ${triage.length === 1 ? "it" : "them"} up.`;
  }
  if (blocked.length > 0) {
    return `${plural(blocked.length, "blocked card")} ${blocked.length === 1 ? "is" : "are"} holding it up, and no worker is active.`;
  }
  return `No worker is active on it. It started ${spanLabel(now - startedAt)} ago.`;
}

/**
 * Everything a person must act on right now, ranked (a) a waiting, stalled
 * or failed run → (b) the agent's cards waiting in Triage → scope questions
 * or the understanding to confirm → (c) blocked cards → (d) delivered
 * outputs to accept → (e) no inputs → (f) the first unmet readiness item.
 */
export function needsYouItems({
  project,
  board,
  readiness,
  playbook,
  canLead = true,
  now = nowSeconds(),
  tExecution = defaultExecutionT,
}: DashboardInput): NeedsYouItem[] {
  if (project.archived) return [];
  const items: NeedsYouItem[] = [];
  const open = openRun(project);
  const runs = runsNewestFirst(project);

  // (a) runs
  for (const run of runs.filter(heldAtCheckpoint)) {
    const gateLabel = run.gate_name || run.checkpoint_title;
    const baseDetail = gateLabel
      ? `Review “${gateLabel}”, then continue. Nothing has failed.`
      : "The agent paused for your review before going on.";
    const detail = run.gate_criteria
      ? `${baseDetail} Criteria: ${run.gate_criteria}`
      : baseDetail;
    items.push({
      key: `run:waiting:${run.run_no}`,
      group: "run",
      tone: "warning",
      title: run.gate_name
        ? `Run ${run.run_no} is waiting for you at phase gate “${run.gate_name}”`
        : `Run ${run.run_no} is waiting for you at a checkpoint`,
      detail,
      action: {
        label: `Continue run ${run.run_no}`,
        pendingLabel: "Continuing…",
        effect: `Lets run ${run.run_no} go on past its checkpoint.`,
        intent: { kind: "continue_run", runNo: run.run_no },
      },
      secondary: openRunAction(run.run_no, "Review it first"),
    });
  }
  const stalled = runs.filter((r) => runStalled(r, board, now));
  for (const run of stalled) {
    items.push({
      key: `run:stalled:${run.run_no}`,
      group: "run",
      tone: "danger",
      title: `Run ${run.run_no} has stalled`,
      detail: stallWhy(project, board, run.started_at, now),
      action: openRunAction(run.run_no, `See why run ${run.run_no} stalled`),
      secondary: CHANGE,
    });
  }
  const latest = runs[0];
  if (
    !open &&
    latest &&
    (latest.status === "failed" || latest.status === "blocked")
  ) {
    items.push({
      key: `run:failed:${latest.run_no}`,
      group: "run",
      tone: "danger",
      title: `Run ${latest.run_no} ${latest.status === "failed" ? "failed" : "is blocked"}`,
      detail: latest.outcome?.trim() || "It stopped before finishing its plan.",
      // A one-off retries through the task route, which also reopens the
      // to-do the failed run closed.
      action:
        project.cadence === "one_off"
          ? {
              label: "Retry",
              pendingLabel: "Retrying…",
              effect: "Runs the plan again and reopens its to-do.",
              intent: { kind: "retry_task" },
            }
          : {
              label: `Resume run ${latest.run_no}`,
              pendingLabel: "Resuming…",
              effect: `Picks run ${latest.run_no} up from where its cards stopped.`,
              intent: { kind: "resume_run", runNo: latest.run_no },
            },
      secondary: openRunAction(latest.run_no, "See what went wrong"),
    });
  } else if (!open && latest && isUserStoppedRun(latest)) {
    const { done, total } = stoppedRunStepCounts(latest, board, playbook);
    const title =
      total > 0
        ? tExecution("stopped.headlineSteps", { n: latest.run_no, done, total })
        : tExecution("stopped.headline", { n: latest.run_no });
    const detail =
      total > 0 && done < total
        ? tExecution("stopped.whyAtStep", { next: done + 1 })
        : tExecution("stopped.whyGeneric");
    items.push({
      key: `run:stopped:${latest.run_no}`,
      group: "run",
      tone: "info",
      title,
      detail,
      action: {
        label: tExecution("workspace.resumeRun", { n: latest.run_no }),
        pendingLabel: tExecution("workspace.resuming"),
        effect: tExecution("stopped.resumeEffect", { n: latest.run_no }),
        intent: { kind: "resume_run", runNo: latest.run_no },
      },
      secondary: {
        label: tExecution("workspace.startOver"),
        pendingLabel: tExecution("workspace.startingOver"),
        effect: tExecution("stopped.startOverEffect"),
        intent: { kind: "start_run" },
      },
    });
  }

  // (b) the agent's triage cards
  const triage = agentTriageCards(project, board);
  if (triage.length > 0) {
    const runnable = readiness.every((item) => item.ok);
    const startRun = !open && runnable && project.status === "active";
    const resumes = startRun || open !== null;
    const nextRun = (latest?.run_no ?? 0) + 1;
    const n = triage.length;
    items.push({
      key: "triage",
      group: "triage",
      tone: "warning",
      title: `Approve ${plural(n, "new card")} so work can continue`,
      detail: `The agent created ${quoteTitles(triage.map((t) => t.title))}, but ${n === 1 ? "it is" : "they are"} waiting in Triage, so no worker can pick ${n === 1 ? "it" : "them"} up.`,
      action: {
        label: `Approve ${plural(n, "card")}${resumes ? " & resume work" : ""}`,
        pendingLabel: "Approving…",
        effect: startRun
          ? `Moves ${plural(n, "card")} to Ready, then starts run ${nextRun}.`
          : `Moves ${plural(n, "card")} to Ready${open ? ` so run ${open.run_no} can pick ${n === 1 ? "it" : "them"} up` : ""}.`,
        intent: {
          kind: "approve_cards",
          taskIds: triage.map((t) => t.id),
          startRun,
        },
      },
      secondary: {
        label: "Review them first",
        effect: "Opens the Board tab.",
        intent: { kind: "navigate", tab: "board" },
      },
    });
  }

  // scope: questions to answer, an understanding to confirm, or ask first
  const scope = scopeItem(project, playbook, canLead);
  if (scope) items.push(scope);

  // (c) blocked cards — the open run's own cards first; an old board-level
  // block must not outrank the ask that is actually stalling this run.
  // Legacy user-stopped cards (blocked with "run stopped from agent-home")
  // are excluded so a user stop is never shown as an error block.
  const blocked = blockedCards(board).filter(
    (card) => !isUserStoppedBlockCard(card, project),
  );
  const inOpenRun = (card: ProjectBoardTask) =>
    open != null && card.run_no === open.run_no;
  for (const card of [...blocked.filter(inOpenRun), ...blocked.filter((c) => !inOpenRun(c))])
    items.push(blockedItem(card, open, now));

  if (project.status !== "done") {
    // (d) outputs to accept
    const awaiting = awaitingAcceptance(project);
    if (awaiting > 0) items.push(outputsItem(project, awaiting, open?.run_no ?? null));

    // (e) first unmet readiness item (optional inputs never take the primary action)
    const unmet = firstUnmet(readiness);
    if (unmet) items.push(readinessItem(unmet, project, playbook));
  }

  return items;
}

/** "6d ago" — mirrors `agoLabel` in format.ts but takes `now` so callers
 * (and tests) control the clock. */
function blockedAgo(blockedAt: number | null | undefined, now: number): string | null {
  if (blockedAt == null) return null;
  const seconds = Math.max(0, now - blockedAt);
  if (seconds < 3600) return "just now";
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86_400)}d ago`;
}

/** Where a blocked card sits relative to the open run — the tag that tells
 * "one of this run's cards stopped" apart from "an old board card is still
 * blocked" (a Nov-23 orphan sitting next to a healthy run 4). */
function blockedScope(card: ProjectBoardTask, open: ProjectRunBrief | null): string | null {
  if (open == null) return card.run_no != null ? `run ${card.run_no}` : null;
  if (card.run_no === open.run_no) return `run ${open.run_no}`;
  if (card.run_no != null) return `run ${card.run_no}, not run ${open.run_no}`;
  return `not part of run ${open.run_no}`;
}

function clip(text: string, max = 160): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function blockedItem(
  card: ProjectBoardTask,
  open: ProjectRunBrief | null,
  now: number,
): NeedsYouItem {
  const base = {
    key: `blocked:${card.id}`,
    group: "blocked" as const,
    tone: "danger" as const,
    title: `“${card.title}” is blocked`,
  };
  const reason = card.block_reason?.trim() || null;
  const meta = [
    blockedScope(card, open),
    blockedAgo(card.blocked_at, now) &&
      `${card.block_kind === "needs_input" ? "asked" : "blocked"} ${blockedAgo(card.blocked_at, now)}`,
  ]
    .filter(Boolean)
    .join(" · ");
  const suffix = meta ? ` (${meta}).` : ".";
  if (card.block_kind === "needs_input") {
    return {
      ...base,
      tone: "warning",
      detail: `The agent needs an answer from you${reason ? ` — ${clip(reason)}` : ""}${suffix}`,
      action: {
        label: "Answer",
        effect: "Opens the card so you can reply.",
        intent: { kind: "open_card", taskId: card.id },
      },
    };
  }
  if (card.block_kind === "capability") {
    return {
      ...base,
      detail: `The agent can't do this with the tools it has${reason ? ` — ${clip(reason)}` : ""}${suffix}`,
      action: {
        label: "Open card",
        effect: "Opens the card to see what it needs.",
        intent: { kind: "open_card", taskId: card.id },
      },
    };
  }
  return {
    ...base,
    detail: `It stopped on an error${reason ? `: ${clip(reason)}` : ""}${suffix}`,
    action: {
      label: "Retry",
      pendingLabel: "Retrying…",
      effect: "Moves the card back to Ready so a worker picks it up again.",
      intent: { kind: "unblock_card", taskId: card.id },
    },
    secondary: {
      label: "Open card",
      effect: "Opens the card.",
      intent: { kind: "open_card", taskId: card.id },
    },
  };
}

function nextCheckpoint(playbook: ProjectPlaybookResponse | null): {
  step: PlaybookStep;
  index: number;
  total: number;
} | null {
  const steps = playbook?.active?.steps ?? [];
  const index = steps.findIndex((step) => step.checkpoint === true);
  if (index < 0) return null;
  return { step: steps[index], index, total: steps.length };
}

/** Outputs to accept, named by the run that delivered them. */
function outputsItem(project: ProjectDetail, awaiting: number, openNo: number | null): NeedsYouItem {
  const byRun = awaitingByRun(project);
  const known = byRun != null && byRun.reduce((n, g) => n + g.outputs.length, 0) === awaiting;
  const one = known && byRun.length === 1 ? byRun[0]! : null;
  const verb = awaiting === 1 ? "isn't" : "aren't";
  let title = `${plural(awaiting, "delivered output")} ${verb} accepted yet`;
  let detail = "Accept them, or tell the agent what to change.";
  let label = "Review outputs";
  if (one) {
    title = `Run ${one.runNo}'s ${outputsPhrase(one.outputs)} ${verb} accepted yet`;
    label = `Review Run ${one.runNo}'s ${outputsNoun(one.outputs)}`;
    if (openNo != null && openNo !== one.runNo) {
      detail = `Run ${openNo} is making a newer one — you can wait for it.`;
    } else if (one.replaces.length > 0) {
      detail = `Replaces ${one.replaces.map((n) => `Run ${n}'s`).join(" and ")} unaccepted ${outputsNoun(one.outputs)} — accepting Run ${one.runNo}'s is enough.`;
    }
  } else if (known && byRun.length > 1) {
    const runs = byRun.map((g) => g.runNo).sort((a, b) => a - b);
    title = `${plural(awaiting, "delivered output")} from Runs ${runs.join(", ")} ${verb} accepted yet`;
  }
  return {
    key: "outputs",
    group: "outputs",
    tone: "info",
    title,
    detail,
    action: { label, effect: "Opens the Outputs tab.", intent: { kind: "navigate", tab: "outputs" } },
  };
}

function heroFromItem(item: NeedsYouItem, state: NextActionState): NextAction {
  return {
    key: item.key,
    state,
    tone: item.tone,
    headline: item.title,
    why: item.detail,
    primary: item.action,
    secondary: item.secondary ?? CHANGE,
    needsPerson: true,
  };
}

/**
 * The one thing the Dashboard hero asks of the person. Never `null`: when
 * somebody is needed it is the top "Needs you" item; otherwise it says the
 * agent has it (a working run) or offers the next iteration.
 *
 * Tie-break: a stalled run whose cause is the agent's own Triage cards
 * leads with the approval, because approving is what un-stalls it.
 */
export function nextAction(
  project: ProjectDetail,
  board: ProjectBoardView | null,
  readiness: ReadinessItem[],
  playbook: ProjectPlaybookResponse | null,
  now: number = nowSeconds(),
  canLead: boolean = true,
  tExecution?: Translator,
): NextAction {
  if (project.archived) {
    return {
      key: "archived",
      state: "archived",
      tone: "calm",
      headline: "This project is archived",
      why: "Restore it from the ⋯ menu to run it again.",
      primary: {
        label: "See past iterations",
        effect: "Opens the Iterations tab.",
        intent: { kind: "navigate", tab: "iterations" },
      },
      secondary: null,
      needsPerson: false,
    };
  }

  const items = needsYouItems({ project, board, readiness, playbook, canLead, now, tExecution });
  const top = items[0];
  if (top) {
    if (top.key.startsWith("run:stalled:")) {
      const triage = items.find((item) => item.key === "triage");
      if (triage) {
        const runNo = top.key.split(":")[2];
        return {
          ...heroFromItem(triage, "stalled"),
          tone: "danger",
          why: `Run ${runNo} stalled: ${triage.detail.replace(/^The agent/, "it")}`,
        };
      }
      return heroFromItem(top, "stalled");
    }
    if (top.key.startsWith("run:waiting:")) return heroFromItem(top, "waiting");
    if (top.key.startsWith("run:failed:")) return heroFromItem(top, "failed");
    if (top.key.startsWith("run:stopped:")) return heroFromItem(top, "stopped");
    return heroFromItem(top, "needs_you");
  }

  const open = openRun(project);
  if (open) {
    const progress = runProgressFromBoard(open.run_no, board, true);
    const checkpoint = nextCheckpoint(playbook);
    const headline =
      progress.total > 0
        ? `Run ${open.run_no} · ${progress.percent}% · ${progress.done} of ${plural(progress.total, "step")} done`
        : `Run ${open.run_no} is working · 0%`;
    const parts = [
      progress.currentStep
        ? `Now: ${progress.currentStep}`
        : progress.running > 0
          ? `${plural(progress.running, "task")} running`
          : null,
      progress.etaSeconds != null ? `about ${durationLabel(progress.etaSeconds)} left` : null,
      checkpoint
        ? `next for you: review at “${checkpoint.step.title}” (step ${checkpoint.index + 1} of ${checkpoint.total})`
        : null,
    ].filter(Boolean);
    const why =
      parts.length > 0 ? parts.join(" · ") : "You'll see it here when it needs you.";
    return {
      key: `working:${open.run_no}`,
      state: "working",
      tone: "calm",
      headline,
      why,
      primary: openRunAction(open.run_no, `Watch run ${open.run_no}`),
      secondary: CHANGE,
      needsPerson: false,
      progress,
    };
  }

  if (project.status === "done") {
    return {
      key: "done",
      state: "done",
      tone: "calm",
      headline: "This project is done",
      why: "Its outputs are accepted.",
      primary: {
        label: "See the outputs",
        effect: "Opens the Outputs tab.",
        intent: { kind: "navigate", tab: "outputs" },
      },
      secondary: null,
      needsPerson: false,
    };
  }

  const latest = latestRun(project);
  const workDone = latest !== null || project.card_rollup.done > 0;
  if (!workDone) {
    return {
      key: "ready",
      state: "ready",
      tone: "accent",
      headline: "Ready to start",
      why: "Everything it needs is in place.",
      primary: startRunAction(project, playbook),
      secondary: CHANGE,
      needsPerson: true,
    };
  }

  if (project.cadence === "one_off" && allOutputsAccepted(project)) {
    return {
      key: "mark_done",
      state: "idle",
      tone: "accent",
      headline: "Everything is accepted. Mark the project done?",
      why: "All required outputs have been accepted.",
      primary: {
        label: "Mark done",
        pendingLabel: "Marking done…",
        effect: "Sets the project to Done. You can reopen it later.",
        intent: { kind: "mark_done" },
      },
      secondary: startRunAction(project, playbook),
      needsPerson: true,
    };
  }

  const lastLine = latest
    ? `Run ${latest.run_no} ${latest.status === "done" ? "finished" : latest.status}. Nothing is running.`
    : "Nothing is running.";
  return {
    key: "idle",
    state: "idle",
    tone: "accent",
    headline: "Start the next iteration",
    why: lastLine,
    primary: startRunAction(project, playbook),
    secondary: CHANGE,
    needsPerson: true,
  };
}
