"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";

import { DashActionButton } from "@/components/projects/dashboard/DashActionButton";
import {
  TRACK_STOPS,
  journeyPhase,
  primaryBlockedReason,
  readinessProgress,
  trackRunNo,
  trackStop,
} from "@/components/projects/dashboard/journey";
import {
  dismissJourneyHint,
  journeyHintPending,
} from "@/components/projects/dashboard/journeyHint";
import type { DashAction, NextAction } from "@/components/projects/dashboard/nextAction";
import { TONE_DOT } from "@/components/projects/dashboard/tone";
import { RunBadge } from "@/components/projects/live/RunBadge";
import { RunsStrip } from "@/components/projects/live/RunLines";
import { awaitingByRun, olderAwaiting } from "@/components/projects/live/runLabels";
import type { ReadinessItem } from "@/components/projects/readiness";
import type { ProjectTab } from "@/components/projects/tabs/types";
import type { ProjectDetail } from "@/types";

const noSubscribe = () => () => {};

/** Activation when it is the next readiness gap but not the top action. */
const ACTIVATE: DashAction = {
  label: "Activate",
  pendingLabel: "Activating…",
  effect: "Sets the project to Active so runs can start.",
  intent: { kind: "activate" },
};

/** How long the "Project is active." style line stays after an action. */
export const CONFIRMATION_MS = 8000;

/**
 * The project's one place to look for "what do I click next": where it is on
 * Set up → Ready → Running → Review → Done, and the single primary button
 * (`nextAction().primary`, fired through `DashActionButton`). Readiness gaps
 * are a click away from the field that fixes them.
 */
export function JourneyBar({
  project,
  action,
  readiness,
  canLead,
  canAct,
  onNavigate,
  onReveal,
  onChangeRequest,
  flat = false,
  showRuns = false,
  compact = false,
  trailing,
  agentWriting = null,
}: {
  project: ProjectDetail;
  action: NextAction;
  readiness: ReadinessItem[];
  /** Owner, lead or box admin. */
  canLead: boolean;
  /** `canLead` or a plain member — who may make judgement calls. */
  canAct: boolean;
  onNavigate: (tab: ProjectTab) => void;
  /** Open a readiness item's tab and scroll to + highlight its field. */
  onReveal: (item: ReadinessItem) => void;
  onChangeRequest: (initialText?: string) => void;
  /** True when the parent card draws the chrome (merged status card). */
  flat?: boolean;
  /** The project page: runs strip, run-named steps, and the run cards. */
  showRuns?: boolean;
  /** Single-band header layout: steps and next step share a row on desktop. */
  compact?: boolean;
  /** Optional control placed at the right end of the action buttons (e.g. Details toggle). */
  trailing?: ReactNode;
  /** Set while the agent is actively writing questions or drafting a plan. */
  agentWriting?: "questions" | "plan" | null;
}) {
  const phase = journeyPhase(project, readiness, action);
  const track = trackStop(project, readiness, action);
  const current = track.allDone
    ? TRACK_STOPS.length
    : TRACK_STOPS.findIndex((s) => s.stop === track.stop);
  const runLabel = `Run ${trackRunNo(project)}`;
  const closed = project.archived || project.status === "done";
  const { next } = readinessProgress(readiness);
  const blocked = primaryBlockedReason(action.primary.intent, { canLead, canAct });
  const delivered = awaitingByRun(project);
  // Outputs to accept: an older run's sit in the slim line under the open
  // run's card; a single run's become that run's card here.
  const outputsHero = showRuns && action.key === "outputs";
  const hideHeadline = outputsHero && olderAwaiting(project).length > 0;
  const deliveredRun = outputsHero && !hideHeadline && delivered?.length === 1 ? delivered[0]!.runNo : null;

  const [confirmation, setConfirmation] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onConfirmed = useCallback((text: string) => {
    setConfirmation(text);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setConfirmation(null), CONFIRMATION_MS);
  }, []);
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);

  // localStorage is not there during the server render: false until hydrated.
  const pending = useSyncExternalStore(
    noSubscribe,
    () => journeyHintPending(project.slug),
    () => false,
  );
  const [dismissed, setDismissed] = useState(false);
  const hint = pending && !dismissed;

  // A readiness fix the button navigates to also reveals its field.
  const navigate = useCallback(
    (tab: ProjectTab) => {
      const key = action.key.startsWith("readiness:") ? action.key.slice(10) : null;
      const item = key ? readiness.find((r) => r.key === key && r.tab === tab) : undefined;
      if (item) onReveal(item);
      else onNavigate(tab);
    },
    [action.key, onNavigate, onReveal, readiness],
  );

  return (
    <section
      id="journey-bar"
      data-component="JourneyBar"
      data-phase={phase}
      data-state={action.state}
      data-tone={action.tone}
      data-needs-person={action.needsPerson ? "true" : undefined}
      aria-label="Project journey"
      className={
        flat
          ? ""
          : "rounded-2xl border-2 border-[var(--color-accent)] bg-[var(--color-surface)] px-3 py-2.5 shadow-lg"
      }
    >
      <div className={compact ? "flex flex-col gap-2 lg:flex-row lg:items-center lg:gap-3" : ""}>
      <ol
        data-component="JourneySteps"
        className={
          compact
            ? "flex flex-wrap items-center gap-0.5 text-[11px] sm:gap-1 sm:text-xs lg:shrink-0"
            : "flex items-center gap-0.5 text-[11px] sm:gap-1 sm:text-xs"
        }
      >
        {TRACK_STOPS.map((step, i) => {
          const state = i < current ? "done" : i === current ? "current" : "todo";
          const label = step.stop === "run" ? runLabel : step.label;
          return (
            <li
              key={step.stop}
              data-step={step.stop}
              data-step-state={state}
              aria-current={state === "current" ? "step" : undefined}
              className={`flex items-center ${compact ? "gap-0.5 sm:gap-1 shrink-0" : `gap-1 ${state === "current" ? "shrink-0" : "min-w-0 flex-1"}`}`}
            >
              <span
                className={`min-w-0 truncate rounded-full ${compact && state !== "current" ? "px-1 py-0.5 sm:px-2" : "px-1.5 py-0.5 sm:px-2"} ${
                  state === "current"
                    ? "bg-[var(--color-accent)] font-semibold text-[var(--color-accent-fg)]"
                    : state === "done"
                      ? "text-[var(--color-muted)]"
                      : "text-[var(--color-muted)] opacity-60"
                }`}
              >
                {state === "done" ? "✓ " : ""}
                {label}
              </span>
              {i < TRACK_STOPS.length - 1 ? (
                <span
                  aria-hidden
                  className={
                    compact
                      ? "text-[var(--color-muted)] opacity-50"
                      : "hidden text-[var(--color-muted)] opacity-50 sm:inline"
                  }
                >
                  →
                </span>
              ) : null}
            </li>
          );
        })}
      </ol>

      {compact && !hideHeadline ? (
        <span aria-hidden className="hidden h-4 w-px shrink-0 bg-[var(--color-border)] lg:inline-block" />
      ) : null}

      {showRuns ? <RunsStrip project={project} onNavigate={onNavigate} /> : null}

      {hideHeadline ? (
        trailing ? <div className="flex justify-end lg:ml-auto">{trailing}</div> : null
      ) : (
      <div
        data-component={deliveredRun != null ? "DeliveredRunCard" : undefined}
        data-run={deliveredRun ?? undefined}
        className={`${compact ? "flex min-w-0 flex-1 flex-wrap items-center gap-x-2.5 gap-y-1.5" : "mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5"} ${
          deliveredRun != null ? "rounded-xl border-2 border-amber-500/60 bg-amber-500/10 p-2.5" : ""
        }`}
      >
        {deliveredRun != null ? <RunBadge runNo={deliveredRun} tone="attention" /> : null}
        <div
          className={
            compact && deliveredRun == null
              ? action.progress
                ? "flex min-w-0 flex-1 flex-col gap-0.5"
                : "flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-0.5"
              : "min-w-0 flex-1 basis-48"
          }
        >
          {deliveredRun != null ? (
            <>
              <p className="text-base font-bold leading-tight">Delivered — waiting for your acceptance</p>
              <p data-component="JourneyHeadline" className="text-sm text-[var(--color-muted)]">
                {action.headline}
              </p>
              <p className="text-xs text-[var(--color-muted)]">{action.why}</p>
            </>
          ) : compact ? (
            <>
              <p className="flex items-center gap-1.5 text-xs font-semibold leading-snug sm:text-sm">
                <span aria-hidden className={`inline-block h-2 w-2 shrink-0 rounded-full ${TONE_DOT[action.tone]}`} />
                <span data-component="JourneyHeadline">{action.headline}</span>
              </p>
              <p className="hidden min-w-0 truncate text-xs text-[var(--color-muted)] sm:block">{action.why}</p>
            </>
          ) : (
            <>
              <p className="flex items-center gap-2 text-sm font-semibold leading-snug">
                <span aria-hidden className={`inline-block h-2 w-2 shrink-0 rounded-full ${TONE_DOT[action.tone]}`} />
                <span data-component="JourneyHeadline">{action.headline}</span>
              </p>
              <p className="hidden text-xs text-[var(--color-muted)] sm:block">{action.why}</p>
              <p data-component="NextActionEffect" className="hidden text-xs text-[var(--color-muted)] sm:block">
                {action.primary.effect}
              </p>
            </>
          )}
          {action.progress ? (
            <div
              data-component="JourneyProgress"
              role="progressbar"
              aria-label={`Run ${action.progress.runNo} progress`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={action.progress.percent}
              className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-[var(--color-surface-2)]"
            >
              <div
                className="h-full rounded-full bg-[var(--color-accent)] transition-[width]"
                style={{ width: `${action.progress.percent}%` }}
              />
            </div>
          ) : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-1.5 sm:gap-2">
          <span id="journey-primary" data-component="JourneyPrimary" className="inline-flex rounded-xl">
            <DashActionButton
              key={action.key}
              slug={project.slug}
              action={action.primary}
              variant="primary"
              onNavigate={navigate}
              onChangeRequest={onChangeRequest}
              disabled={blocked !== null}
              onConfirmed={onConfirmed}
            />
          </span>
          {action.secondary ? (
            <span
              className={
                compact
                  ? "hidden sm:inline-flex"
                  : action.secondary.intent.kind === "start_run"
                    ? "inline-flex"
                    : "hidden sm:inline-flex"
              }
            >
              <DashActionButton
                slug={project.slug}
                action={action.secondary}
                variant="row"
                onNavigate={onNavigate}
                onChangeRequest={onChangeRequest}
                disabled={primaryBlockedReason(action.secondary.intent, { canLead, canAct }) !== null}
              />
            </span>
          ) : null}
          {trailing}
        </div>
      </div>
      )}
      </div>

      {blocked ? (
        <p data-component="JourneyBlockedReason" className="mt-1 text-xs text-[var(--color-warn-text)]">
          {blocked}
        </p>
      ) : null}
      {confirmation ? (
        <p role="status" data-component="JourneyConfirmation" className="mt-1 text-xs text-emerald-400">
          {confirmation}
        </p>
      ) : null}
      {agentWriting ? (
        <p
          role="status"
          data-component="JourneyWriting"
          className="mt-1 flex items-center gap-1.5 text-xs text-[var(--color-muted)]"
        >
          <span
            aria-hidden
            data-component="WritingSpinner"
            className="inline-block h-3 w-3 shrink-0 animate-spin rounded-full border-2 border-[var(--color-accent)] border-t-transparent"
          />
          {agentWriting === "plan"
            ? "The agent is writing the plan · usually 30–60s"
            : "The agent is writing its questions · usually 30–60s"}
        </p>
      ) : null}
      {next?.key === "status" &&
      action.primary.intent.kind !== "activate" &&
      action.primary.intent.kind !== "first_run" &&
      !closed ? (
        <span className="mt-1 inline-flex">
          <DashActionButton
            slug={project.slug}
            action={ACTIVATE}
            variant="row"
            onNavigate={onNavigate}
            onChangeRequest={onChangeRequest}
            disabled={!canLead}
            onConfirmed={onConfirmed}
          />
        </span>
      ) : null}
      {hint ? (
        <div
          data-component="JourneyHint"
          role="note"
          className="mt-2 flex items-start gap-2 rounded-xl bg-[var(--color-surface-2)] px-3 py-2 text-xs"
        >
          <p className="min-w-0 flex-1">
            <b>New here?</b> This bar always shows where the project is and the
            one button to press next. It stays at the top while you scroll.
          </p>
          <button
            type="button"
            onClick={() => {
              dismissJourneyHint();
              setDismissed(true);
            }}
            className="shrink-0 font-medium text-[var(--color-accent)]"
          >
            Got it
          </button>
        </div>
      ) : null}
    </section>
  );
}
