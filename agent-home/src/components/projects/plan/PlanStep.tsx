"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { planDiff } from "@/components/projects/changes/planDiff";
import { PlanDiffView } from "@/components/projects/changes/PlanDiffView";
import { useChangesHistory } from "@/components/projects/iterations/useChangesHistory";
import { ActivateRevision, PlanPanel } from "@/components/projects/panels/PlanPanel";
import { usePlanDraftState } from "@/components/projects/plan/usePlanDraftState";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { revisionState } from "@/components/projects/playbook/revisions";
import {
  VersionRail,
  type VersionRow,
} from "@/components/projects/steps/VersionRail";
import { StepHint } from "@/components/projects/StepHint";
import type { ProjectTabProps } from "@/components/projects/tabs/types";
import { useT } from "@/i18n";
import type { Translator } from "@/i18n/translate";
import { Pill } from "@/components/ui/Pill";
import { useTimeLabel, type TimeLabelKind } from "@/components/projects/useTimeLabel";
import type { PlaybookRev, PlaybookStep, ProjectStepHints } from "@/types";

/**
 * The Plan step (redesign, frame "Project detail — Plan step"): the active
 * plan version as numbered step rows — profile pill, "Why:" the planner's
 * assignee reason, "Needs approval" on checkpoints — with a Steps⇄Diff
 * toggle, an out-of-date banner when requirements moved on, and the shared
 * versions rail (USED BY groups runs by their pinned `playbook_rev`).
 *
 * Gaps vs the mockup (documented): steps don't record which inputs they
 * use so per-step source chips are skipped; "from Req v{N}" lineage isn't
 * stored so the banner compares change times to `activated_at`; Edit
 * reveals the existing `PlanPanel` rather than a bespoke editor.
 */
export function PlanStep({
  project,
  playbook,
  canLead,
  callerUserId,
  people,
  onNavigate,
  onDiscussInChat,
  compact = false,
}: ProjectTabProps) {
  const t = useT("projects");
  const timeLabel = useTimeLabel();
  const [mode, setMode] = useState<"steps" | "diff">("steps");
  const [editOpen, setEditOpen] = useState(false);
  // The editor mounts below the steps list — on a plan with long step
  // bodies that is below the fold, so Edit must scroll it into view or it
  // looks like the click did nothing.
  const editorRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (editOpen) {
      editorRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [editOpen]);

  const active = playbook?.active ?? null;
  const knownRevs = useMemo(
    () => (playbook?.revisions ?? []).map((r) => r.rev),
    [playbook],
  );
  const draftJob = usePlanDraftState(project.slug, {
    enabled: !project.archived && playbook != null,
    version: `${knownRevs.length}:${editOpen ? 1 : 0}`,
    knownRevs,
  });
  const drafting = draftJob.status === "running";
  // The newest proposal waiting for Make active. With no active plan it is
  // what the steps list shows, so a drafted plan never reads as "no plan".
  const pending = useMemo<PlaybookRev | null>(() => {
    const proposed = (playbook?.revisions ?? []).filter(
      (r) => revisionState(r, active?.rev) === "proposed",
    );
    return proposed.length ? proposed.reduce((a, b) => (b.rev > a.rev ? b : a)) : null;
  }, [playbook, active]);
  const shown = active ?? pending;
  const steps = shown?.steps ?? [];
  const previous = useMemo<PlaybookRev | null>(() => {
    if (!active) return null;
    const older = (playbook?.revisions ?? [])
      .filter((r) => r.rev < active.rev)
      .sort((a, b) => b.rev - a.rev);
    return older[0] ?? null;
  }, [playbook, active]);
  const diff = useMemo(
    () =>
      active && previous
        ? planDiff(previous.steps ?? [], active.steps ?? [])
        : null,
    [active, previous],
  );

  const history = useChangesHistory(project.slug, project);
  const staleSince = useMemo(() => {
    if (!active?.activated_at) return 0;
    return (history?.changes ?? []).filter(
      (c) => c.created_at > active.activated_at!,
    ).length;
  }, [history, active]);

  const usedByRuns = useMemo(() => {
    const byRev = new Map<number, number[]>();
    for (const r of history?.runs ?? []) {
      if (r.playbook_rev == null) continue;
      const list = byRev.get(r.playbook_rev) ?? [];
      list.push(r.run_no);
      byRev.set(r.playbook_rev, list);
    }
    return byRev;
  }, [history]);

  const versionRows = useMemo<VersionRow[]>(
    () =>
      [...(playbook?.revisions ?? [])]
        .sort((a, b) => b.rev - a.rev)
        .map((r) => ({
          rev: r.rev,
          current: r.rev === active?.rev,
          note:
            (r.requirement_rev
              ? `${t("planStep.fromReq", { rev: r.requirement_rev })} · `
              : "") +
            (r.note?.trim() ||
              `${(r.steps ?? []).length} ${t("planStep.stepsWord")}`),
          author: r.created_by === "agent" ? t("planStep.agent") : personName(r.created_by, people),
          at: r.activated_at ?? r.created_at,
        })),
    [playbook, active, t, people],
  );

  const role =
    project.members.find((m) => m.user_id === callerUserId)?.role ?? null;
  const canEdit = canLead && !project.archived;
  const firstRunApprove =
    !active &&
    pending != null &&
    project.runs.length === 0 &&
    (project.status === "planning" || project.status === "active");

  return (
    <div
      data-component="PlanStep"
      className={
        compact
          ? "flex min-w-0 flex-col gap-3"
          : "grid min-w-0 gap-4 lg:grid-cols-[minmax(0,1fr)_280px]"
      }
    >
      <div className="flex min-w-0 flex-col gap-3">
        {staleSince > 0 ? (
          <div
            data-testid="plan-stale-banner"
            className="flex flex-wrap items-center gap-2 rounded-[var(--radius-lg)] border border-[var(--color-warn)] bg-[var(--color-warn)]/10 px-3 py-2"
          >
            <span className="flex h-4 w-4 items-center justify-center rounded-full bg-[var(--color-warn)] text-[10px] font-bold text-[var(--color-bg)]">
              !
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold">{t("planStep.staleTitle")}</p>
              <p className="text-xs text-[var(--color-muted)]">
                {t("planStep.staleBody", {
                  rev: active?.rev ?? 0,
                  count: staleSince,
                })}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("reqdoc")}
              data-appmcp-hint="See the requirements that changed"
              className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-1.5 text-xs font-semibold"
            >
              {t("planStep.seeChanges")}
            </button>
            <button
              type="button"
              onClick={() => setEditOpen(true)}
              disabled={!canEdit}
              data-appmcp-hint="Update the plan to match the new requirements"
              className="rounded-[var(--radius-md)] bg-[var(--color-accent)] px-3 py-1.5 text-xs font-semibold text-[var(--color-accent-fg)] disabled:opacity-50"
            >
              {t("planStep.updatePlan")}
            </button>
          </div>
        ) : null}

        {pending ? (
          <div
            data-testid="plan-proposal-banner"
            className="flex flex-wrap items-center gap-2 rounded-[var(--radius-lg)] border border-[var(--color-accent)] bg-[var(--color-accent)]/10 px-3 py-2"
          >
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold">
                {active
                  ? t("planStep.proposalTitle", { rev: pending.rev })
                  : t("planStep.proposalTitleNoActive", { rev: pending.rev })}
              </p>
              <p className="text-xs text-[var(--color-muted)]">
                {active
                  ? t("planStep.proposalBody", { active: active.rev })
                  : firstRunApprove
                    ? t("planStep.proposalBodyFirstRun")
                    : t("planStep.proposalBodyNoActive")}
                {canEdit ? "" : ` ${t("planStep.proposalLeadOnly")}`}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setEditOpen(true)}
              data-appmcp-hint={`Review plan v${pending.rev}`}
              className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-1.5 text-xs font-semibold"
            >
              {t("planStep.proposalReview")}
            </button>
            {canEdit ? (
              firstRunApprove ? (
                <ApproveAndStartFirstRun
                  slug={project.slug}
                  rev={pending.rev}
                  onStarted={() => setEditOpen(false)}
                />
              ) : (
                <ActivateRevision
                  slug={project.slug}
                  rev={pending.rev}
                  note=""
                  onActivated={() => setEditOpen(false)}
                />
              )
            ) : null}
          </div>
        ) : null}

        <div className="flex flex-col gap-3 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
          {/* Toolbar */}
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold">{t("planStep.title")}</h2>
            {active ? <Pill tone="accent">v{active.rev}</Pill> : null}
            {!active && pending ? (
              <Pill tone="muted">
                v{pending.rev} · {t("planStep.proposedPill")}
              </Pill>
            ) : null}
            {active ? (
              <span className="text-xs text-[var(--color-muted)]">
                {provenance(active, timeLabel, t, people)}
              </span>
            ) : null}
            <span className="ml-auto flex items-center gap-1.5">
              {previous && active ? (
                <span
                  role="tablist"
                  aria-label={t("planStep.viewToggle")}
                  className="flex rounded-[var(--radius-md)] border border-[var(--color-border)] p-0.5"
                >
                  {(["steps", "diff"] as const).map((m) => (
                    <button
                      key={m}
                      type="button"
                      role="tab"
                      aria-selected={mode === m}
                      onClick={() => setMode(m)}
                      data-appmcp-hint={
                        m === "steps"
                          ? "Show the plan's steps"
                          : `Show the diff v${previous.rev} to v${active.rev}`
                      }
                      className={`rounded-[var(--radius-sm)] px-2.5 py-1 text-xs font-semibold ${
                        mode === m
                          ? "bg-[var(--color-surface-2)] text-[var(--color-fg)]"
                          : "text-[var(--color-muted)]"
                      }`}
                    >
                      {m === "steps"
                        ? t("planStep.steps")
                        : `${t("planStep.diff")} v${previous.rev} → v${active.rev}`}
                    </button>
                  ))}
                </span>
              ) : null}
              <button
                type="button"
                onClick={() => setEditOpen((v) => !v)}
                disabled={!canEdit}
                data-appmcp-hint="Open the plan editor"
                className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-1.5 text-xs font-semibold disabled:opacity-50"
              >
                {t("planStep.edit")}
              </button>
              <button
                type="button"
                onClick={() => onNavigate("board")}
                data-appmcp-hint="Go to the cards this plan produces"
                className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-1.5 text-xs font-semibold"
              >
                {t("planStep.makeCards")}
              </button>
            </span>
          </div>

          {/* Body */}
          {drafting ? (
            <div
              data-component="PlanDrafting"
              aria-busy="true"
              className="flex items-start gap-2.5 rounded-[var(--radius-md)] border border-[var(--color-accent)]/40 bg-[var(--color-accent)]/5 p-3"
            >
              <span
                aria-hidden
                data-component="WritingSpinner"
                className="mt-0.5 inline-block h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-[var(--color-accent)] border-t-transparent"
              />
              <div className="min-w-0">
                <p role="status" className="text-sm font-medium">
                  {t("planStep.draftingTitle")}
                </p>
                <p className="mt-0.5 text-xs text-[var(--color-muted)]">
                  {t("planStep.draftingEta")}
                </p>
              </div>
            </div>
          ) : null}
          {draftJob.status === "failed" ? (
            <p role="alert" className="text-xs text-[var(--color-danger)]">
              {draftJob.detail || t("planStep.draftFailed")}
            </p>
          ) : null}
          {mode === "diff" && diff ? (
            <PlanDiffView diff={diff} />
          ) : steps.length ? (
            <ol className="flex flex-col gap-2" data-testid="plan-steps">
              {steps.map((s, i) => (
                <PlanStepRow key={s.key || i} step={s} n={i + 1} hints={project.step_hints} />
              ))}
            </ol>
          ) : drafting ? null : (
            <p className="text-sm text-[var(--color-muted)]">
              {t("planStep.empty")}
            </p>
          )}
        </div>

        {editOpen ? (
          <div
            ref={editorRef}
            data-testid="plan-editor"
            className="scroll-mt-4 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)]"
          >
            <PlanPanel
              slug={project.slug}
              playbook={playbook}
              profiles={project.profiles.map((row) => row.profile)}
              hostProfile={project.host_profile}
              stepHints={project.step_hints}
              canActivate={canLead}
              canPropose={canLead || role === "member"}
              callerUserId={callerUserId}
              onAsk={onDiscussInChat}
              archived={project.archived}
              latestRunNo={
                project.runs.length > 0
                  ? Math.max(...project.runs.map((r) => r.run_no))
                  : null
              }
            />
          </div>
        ) : null}
      </div>

      <VersionRail
        rows={versionRows}
        usedBy={
          usedByRuns.size ? (
            <div className="flex flex-col gap-0.5">
              {[...usedByRuns.entries()]
                .sort((a, b) => b[0] - a[0])
                .slice(0, 3)
                .map(([rev, runs]) => (
                  <p key={rev}>
                    {t("planStep.usedByRuns", {
                      rev,
                      runs: runs.map((n) => `R${n}`).join(", "),
                    })}
                  </p>
                ))}
            </div>
          ) : null
        }
      />
    </div>
  );
}

function PlanStepRow({
  step,
  n,
  hints,
}: {
  step: PlaybookStep;
  n: number;
  hints: ProjectStepHints | undefined;
}) {
  const t = useT("projects");
  return (
    <li
      className="flex gap-3 rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-2.5"
      data-step-key={step.key}
    >
      <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-surface-2)] text-xs font-bold">
        {n}
      </span>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
          {step.title}
          {step.checkpoint ? (
            <Pill tone="warning">
              {step.gate_name
                ? `${t("planStep.needsApproval")} · ${step.gate_name}`
                : t("planStep.needsApproval")}
            </Pill>
          ) : null}
        </p>
        {step.body ? (
          <p className="mt-0.5 text-xs text-[var(--color-muted)]">
            {step.body}
          </p>
        ) : null}
        {step.checkpoint && step.gate_criteria ? (
          <p className="mt-0.5 whitespace-pre-wrap text-xs text-[var(--color-muted)]">
            Criteria: {step.gate_criteria}
          </p>
        ) : null}
        <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-[var(--color-muted)]">
          {step.assignee ? <Pill tone="muted">{step.assignee}</Pill> : null}
          {step.model_override ? (
            <Pill tone="muted">{step.model_override}</Pill>
          ) : step.model_tier && step.model_tier !== "default" ? (
            <Pill tone="muted">{step.model_tier}</Pill>
          ) : null}
          {step.assignee_reason ? <span>Why: {step.assignee_reason}</span> : null}
          <StepHint hints={hints} stepKey={step.key} />
        </p>
      </div>
    </li>
  );
}

function provenance(
  rev: PlaybookRev,
  timeLabel: (ts: number, kind?: TimeLabelKind) => string,
  t: Translator,
  people?: Record<string, string>,
): string {
  const who =
    rev.created_by === "agent"
      ? t("planStep.generatedByAgent")
      : rev.created_by
        ? t("planStep.createdBy", { who: personName(rev.created_by, people) })
        : "";
  const when = rev.activated_at ? timeLabel(rev.activated_at, "ago") : null;
  return [who, when].filter(Boolean).join(" · ");
}

function personName<T extends string | null>(userId: T, people?: Record<string, string>): T | string {
  return userId ? (people?.[userId] ?? userId) : userId;
}

function ApproveAndStartFirstRun({
  slug,
  rev,
  onStarted,
}: {
  slug: string;
  rev: number;
  onStarted: () => void;
}) {
  const t = useT("projects");
  const action = useProjectAction<{ run?: { run_no?: number } }>();
  return (
    <span className="inline-flex flex-col items-end gap-1">
      <ActionButton
        busy={action.busy}
        pendingLabel={t("planStep.approvingAndStarting")}
        data-action="approve-plan-and-start-run1"
        data-appmcp-hint="Approve plan and start Run 1"
        onClick={() =>
          void action.run(`/api/projects/${encodeURIComponent(slug)}/playbook/${rev}/first-run`, {
            body: {},
            onSuccess: onStarted,
          })
        }
        className="rounded-[var(--radius-md)] bg-[var(--color-accent)] px-3 py-1.5 text-xs font-semibold text-[var(--color-accent-fg)] disabled:opacity-50"
      >
        {t("planStep.approveAndStartRun1")}
      </ActionButton>
      {action.error ? (
        <span role="alert" className="text-[11px] text-[var(--color-danger)]">
          {action.error}
        </span>
      ) : null}
    </span>
  );
}
