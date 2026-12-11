"use client";

import Link from "next/link";

import { DashActionButton } from "@/components/projects/dashboard/DashActionButton";
import { RunBadge } from "@/components/projects/live/RunBadge";
import {
  olderAwaiting,
  openRunNo,
  outputsNoun,
  outputsPhrase,
  runChips,
  type RunChipTone,
} from "@/components/projects/live/runLabels";
import type { ProjectTab } from "@/components/projects/tabs/types";
import type { ProjectDetail } from "@/types";

const CHIP: Record<RunChipTone, string> = {
  live: "border-emerald-500/60 bg-emerald-500/10",
  attention: "border-amber-500/60 bg-amber-500/10",
  danger: "border-red-500/60 bg-red-500/10",
  muted: "border-[var(--color-border)] text-[var(--color-muted)]",
};

/** Recent runs, oldest first, each saying what became of it. */
export function RunsStrip({
  project,
  onNavigate,
  className = "mt-2",
}: {
  project: ProjectDetail;
  onNavigate: (tab: ProjectTab) => void;
  className?: string;
}) {
  const chips = runChips(project);
  if (chips.length === 0) return null;
  const base = `/projects/${encodeURIComponent(project.slug)}/runs`;
  return (
    <nav data-component="RunsStrip" aria-label="Recent runs" className={`${className} flex flex-wrap items-center gap-1.5 text-xs`}>
      {chips.map((chip) => (
        <Link
          key={chip.runNo}
          href={`${base}/${chip.runNo}`}
          data-run={chip.runNo}
          data-tone={chip.tone}
          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 ${CHIP[chip.tone]}`}
        >
          <b className="text-[var(--color-fg)]">Run {chip.runNo}</b>
          <span>· {chip.text}</span>
        </Link>
      ))}
      <button
        type="button"
        onClick={() => onNavigate("runs")}
        className="ml-auto text-[var(--color-accent)] underline-offset-2 hover:underline"
      >
        All runs ›
      </button>
    </nav>
  );
}

/**
 * The slim amber line for an older run's output nobody accepted while a
 * newer run works: named by its run, so it is never read as the open run's.
 */
export function OlderRunOutputs({
  project,
  onNavigate,
  onChangeRequest,
}: {
  project: ProjectDetail;
  onNavigate: (tab: ProjectTab) => void;
  onChangeRequest: (initialText?: string) => void;
}) {
  const groups = olderAwaiting(project);
  const open = openRunNo(project);
  if (groups.length === 0 || open == null) return null;
  return (
    <>
      {groups.map((g) => {
        const verb = g.outputs.length === 1 ? "isn't" : "aren't";
        return (
          <div
            key={g.runNo}
            data-component="OlderRunOutputs"
            data-run={g.runNo}
            className="mt-2 flex flex-wrap items-center gap-2 rounded-xl border border-amber-500/50 bg-amber-500/10 px-2.5 py-1.5 text-sm"
          >
            <RunBadge runNo={g.runNo} tone="attention" size="sm" />
            <p className="min-w-0 flex-1 basis-48">
              <b>
                Run {g.runNo}&apos;s {outputsPhrase(g.outputs)} {verb} accepted yet.
              </b>{" "}
              <span className="text-[var(--color-muted)]">
                Run {open} is making a newer one — you can wait for it.
              </span>
            </p>
            <DashActionButton
              slug={project.slug}
              action={{
                label: `Review Run ${g.runNo}'s ${outputsNoun(g.outputs)}`,
                effect: "Opens the Outputs tab.",
                intent: { kind: "navigate", tab: "outputs" },
              }}
              variant="row"
              onNavigate={onNavigate}
              onChangeRequest={onChangeRequest}
            />
          </div>
        );
      })}
    </>
  );
}
