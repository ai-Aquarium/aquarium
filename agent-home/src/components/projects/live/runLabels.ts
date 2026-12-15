/**
 * Which run each line of the project's status panel is about: who delivered
 * the outputs still waiting for acceptance, and one short state per recent
 * run for the runs strip. Pure, so every case is testable without a DOM.
 */
import type { ProjectDetail, ProjectOutputWithDeliveries, ProjectRunBrief } from "@/types";
import { heldAtCheckpoint } from "@/components/projects/dashboard/derive";

const OPEN = new Set(["running", "waiting", "blocked"]);

/** The run that delivered this output last, when the server says. */
export function latestDeliveryRun(output: ProjectOutputWithDeliveries): number | null {
  let best: { at: number; runNo: number | null } | null = null;
  for (const d of output.deliveries ?? []) {
    if (!best || d.delivered_at > best.at) best = { at: d.delivered_at, runNo: d.run_no ?? null };
  }
  return best?.runNo ?? null;
}

/** Delivered-but-not-accepted outputs. */
export function awaitingOutputs(project: ProjectDetail): ProjectOutputWithDeliveries[] {
  return (project.outputs ?? []).filter((o) => o.status === "delivered");
}

export interface RunOutputs {
  runNo: number;
  outputs: ProjectOutputWithDeliveries[];
  /** Older runs whose delivery of the same outputs this one replaced. */
  replaces: number[];
}

/**
 * The outputs waiting for acceptance, grouped by the run that delivered
 * them last, newest run first. Null when any of them has no known run
 * (older servers): the caller then keeps its run-less wording.
 */
export function awaitingByRun(project: ProjectDetail): RunOutputs[] | null {
  const groups = new Map<number, RunOutputs>();
  for (const output of awaitingOutputs(project)) {
    const runNo = latestDeliveryRun(output);
    if (runNo == null) return null;
    const group = groups.get(runNo) ?? { runNo, outputs: [], replaces: [] };
    group.outputs.push(output);
    for (const d of output.deliveries ?? []) {
      const older = d.run_no;
      if (older != null && older !== runNo && !group.replaces.includes(older)) group.replaces.push(older);
    }
    groups.set(runNo, group);
  }
  return [...groups.values()]
    .map((g) => ({ ...g, replaces: g.replaces.sort((a, b) => a - b) }))
    .sort((a, b) => b.runNo - a.runNo);
}

/** "“Auction workbook”" for one output, "2 outputs" for more. */
export function outputsPhrase(outputs: { title: string }[]): string {
  return outputs.length === 1 ? `“${outputs[0]!.title}”` : `${outputs.length} outputs`;
}

/** "output" / "outputs" — the noun on a Review button. */
export function outputsNoun(outputs: unknown[]): string {
  return outputs.length === 1 ? "output" : "outputs";
}

export function openRunNo(project: ProjectDetail): number | null {
  return project.runs.find((run) => OPEN.has(run.status))?.run_no ?? null;
}

/** Run N's finished outputs waiting while another run (the open one) works. */
export function olderAwaiting(project: ProjectDetail): RunOutputs[] {
  const open = openRunNo(project);
  if (open == null) return [];
  return (awaitingByRun(project) ?? []).filter((g) => g.runNo !== open);
}

export type RunChipTone = "live" | "attention" | "danger" | "muted";

export interface RunChip {
  runNo: number;
  text: string;
  tone: RunChipTone;
}

/** One chip per recent run, oldest first: "Run 11 · replaced by Run 12". */
export function runChips(project: ProjectDetail, max = 3): RunChip[] {
  const runs: ProjectRunBrief[] = [...project.runs].sort((a, b) => b.run_no - a.run_no).slice(0, max);
  const open = openRunNo(project);
  const awaiting = awaitingByRun(project) ?? [];
  const waitingOn = new Map(awaiting.map((g) => [g.runNo, g]));
  const replacedBy = new Map<number, number>();
  for (const g of awaiting) for (const older of g.replaces) {
    replacedBy.set(older, Math.max(replacedBy.get(older) ?? 0, g.runNo));
  }
  return runs.reverse().map((run) => {
    const n = run.run_no;
    if (heldAtCheckpoint(run)) return { runNo: n, text: "waiting on you", tone: "attention" };
    if (run.status === "running") return { runNo: n, text: "live", tone: "live" };
    if (run.status === "waiting") return { runNo: n, text: "waiting on you", tone: "attention" };
    if (run.status === "blocked") return { runNo: n, text: "blocked", tone: "danger" };
    if (waitingOn.has(n)) {
      return { runNo: n, text: open != null ? "not accepted" : "needs acceptance", tone: "attention" };
    }
    const by = replacedBy.get(n);
    if (by != null) return { runNo: n, text: `replaced by Run ${by}`, tone: "muted" };
    if (run.status === "failed") return { runNo: n, text: "failed", tone: "danger" };
    if (run.status === "done") return { runNo: n, text: "✓ closed", tone: "muted" };
    return { runNo: n, text: run.status, tone: "muted" };
  });
}
