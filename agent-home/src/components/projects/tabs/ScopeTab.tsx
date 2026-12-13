"use client";

import { useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import { ChatQuestionsCard } from "@/components/projects/scope/ChatQuestionsCard";
import {
  agreedUnderstanding,
  answerProgress,
  emptyClarifyState,
  formatWhen,
  latestRound,
  progressLine,
  roundQuestions,
  scopeView,
} from "@/components/projects/scope/clarify";
import { FocusInput } from "@/components/projects/scope/FocusInput";
import { ScopeHistory } from "@/components/projects/scope/ScopeHistory";
import {
  ScopeJobFailed,
  ScopeLoadFailed,
  ScopeLoading,
  ScopeRunning,
} from "@/components/projects/scope/ScopeStatus";
import { CARD, LINK, PRIMARY, SECONDARY } from "@/components/projects/scope/ui";
import { useClarifyState } from "@/components/projects/scope/useClarifyState";
import { useScopeActions, type ScopeActions } from "@/components/projects/scope/useScopeActions";
import type { ProjectTab, ProjectTabProps } from "@/components/projects/tabs/types";
import { useT } from "@/i18n";
import type { ClarifyState } from "@/types";
import { useTimeLabel } from "@/components/projects/useTimeLabel";

/**
 * Scope — before implementation the agent reads the brief, goal, outputs and
 * inputs and asks the owner a few clarifying questions. Questions are answered
 * in the middle Project chat panel with one button that saves answers and
 * drafts the plan (no separate "Here's what I understood" confirm step).
 */
export function ScopeTab({ project, canLead, onNavigate, clarify }: ProjectTabProps) {
  if (clarify) {
    return (
      <ScopeTabView
        state={clarify.state}
        loadError={clarify.loadError}
        reload={clarify.reload}
        actions={clarify.actions}
        canEdit={canLead && !project.archived}
        archived={project.archived}
        onNavigate={onNavigate}
        onOpenChat={clarify.openChat}
      />
    );
  }
  return (
    <StandaloneScopeTab
      project={project}
      canLead={canLead}
      onNavigate={onNavigate}
    />
  );
}

function StandaloneScopeTab({
  project,
  canLead,
  onNavigate,
}: Pick<ProjectTabProps, "project" | "canLead" | "onNavigate">) {
  const summary = project.clarify;
  const [initial] = useState<ClarifyState | null>(() =>
    summary?.status === "not_started" ? emptyClarifyState(summary) : null,
  );
  const { state, loadError, apply, reload } = useClarifyState(project.slug, {
    initial,
    version: project,
  });
  const actions = useScopeActions(project.slug, apply);

  return (
    <ScopeTabView
      state={state}
      loadError={loadError}
      reload={reload}
      actions={actions}
      canEdit={canLead && !project.archived}
      archived={project.archived}
      onNavigate={onNavigate}
    />
  );
}

function ScopeTabView({
  state,
  loadError,
  reload,
  actions,
  canEdit,
  archived,
  onNavigate,
  onOpenChat,
}: {
  state: ClarifyState | null;
  loadError: string | null;
  reload: () => void;
  actions: ScopeActions;
  canEdit: boolean;
  archived: boolean;
  onNavigate: (tab: ProjectTab) => void;
  onOpenChat?: () => void;
}) {
  return (
    <div data-component="ScopeTab" className="flex flex-col gap-4">
      {state ? (
        <ScopeBody
          state={state}
          actions={actions}
          canEdit={canEdit}
          archived={archived}
          onNavigate={onNavigate}
          onOpenChat={onOpenChat}
        />
      ) : loadError ? (
        <ScopeLoadFailed message={loadError} onRetry={reload} />
      ) : (
        <ScopeLoading />
      )}
    </div>
  );
}

function ScopeBody({
  state,
  actions,
  canEdit,
  archived,
  onNavigate,
  onOpenChat,
}: {
  state: ClarifyState;
  actions: ScopeActions;
  canEdit: boolean;
  archived: boolean;
  onNavigate: (tab: ProjectTab) => void;
  onOpenChat?: () => void;
}) {
  const t = useT("projects");
  const timeLabel = useTimeLabel();
  const [focus, setFocus] = useState("");

  const round = latestRound(state);
  const questions = round ? roundQuestions(state, round.round_no) : [];
  const running = state.job.status === "running";
  const view = scopeView(state);
  const readOnly = !canEdit;
  const disabled = actions.anyBusy;

  const ask = () => {
    actions.askQuestions(focus);
  };

  const toPlan = (label: string) => (
    <button
      type="button"
      className={LINK}
      disabled={disabled}
      data-appmcp-hint="Open the Plan tab"
      onClick={() => onNavigate("plan")}
    >
      {label}
    </button>
  );

  return (
    <>
      {state.job.status === "failed" ? (
        <ScopeJobFailed
          detail={state.job.detail}
          canRetry={canEdit}
          busy={actions.ask.busy}
          onRetry={ask}
        />
      ) : null}

      {running ? (
        <>
          <ScopeRunning />
          <ScopeHistory state={state} />
        </>
      ) : view === "not_started" ? (
        <section data-component="ClarifyHero" className={CARD}>
          {readOnly ? (
            <p className="text-sm text-[var(--color-muted)]">
              {archived
                ? "This project is archived. The agent never asked about its scope."
                : "The agent hasn't asked about scope yet."}
            </p>
          ) : (
            <>
              <h2 className="text-base font-semibold">
                Before the agent plans, let it ask about scope
              </h2>
              <p className="mt-1 text-sm text-[var(--color-muted)]">
                It reads the brief, goal, outputs and inputs, then asks a few
                questions about goal, audience, success and constraints, so the
                plan starts from what you actually mean.
              </p>
              <div className="mt-3">
                <FocusInput
                  id="clarify-focus"
                  label="Anything it should focus on?"
                  value={focus}
                  onChange={setFocus}
                  disabled={disabled}
                />
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <ActionButton
                  busy={actions.ask.busy}
                  disabled={disabled}
                  pendingLabel="Asking…"
                  className={PRIMARY}
                  onClick={ask}
                >
                  Ask me questions
                </ActionButton>
                {toPlan("Skip — go to the plan")}
              </div>
              <ActionError action={actions.ask} />
            </>
          )}
        </section>
      ) : (view === "open" || view === "answered") && round ? (
        <>
          {onOpenChat ? (
            <section data-component="ClarifyInChat" className={CARD}>
              <h2 className="text-sm font-semibold">{t("scopeChat.inChatHeading")}</h2>
              {questions.length > 0 ? (
                <p className="mt-1 text-xs text-[var(--color-muted)]">
                  {progressLine(answerProgress(questions, {}))}
                </p>
              ) : null}
              <p className="mt-1 text-xs text-[var(--color-muted)]">
                {t("scopeChat.inChatBody")}
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  className={PRIMARY}
                  disabled={disabled}
                  data-appmcp-hint="Focus Project chat to answer the agent's scope questions"
                  onClick={onOpenChat}
                >
                  {t("scopeChat.answerInChat")}
                </button>
              </div>
            </section>
          ) : (
            <ChatQuestionsCard
              state={state}
              actions={actions}
              readOnly={readOnly}
              onNavigate={onNavigate}
            />
          )}
          <ScopeHistory state={state} excludeRound={round.round_no} title="Earlier rounds" />
        </>
      ) : (
        <>
          {actions.draftRefusal ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-200"
            >
              <span>{t("scopeChat.draftRefused", { detail: actions.draftRefusal })}</span>
              <button type="button" className={LINK} onClick={() => onNavigate("plan")}>
                {t("scopeChat.openPlan")}
              </button>
            </div>
          ) : null}
          <section data-component="ClarifyConfirmed" className={CARD}>
            <div className="flex items-center gap-2">
              <h2 className="text-base font-semibold">Agreed scope</h2>
              <span className="rounded-full bg-emerald-500/20 px-2 py-0.5 text-xs text-emerald-300">
                Confirmed
              </span>
            </div>
            <p className="mt-2 whitespace-pre-wrap text-sm">
              {agreedUnderstanding(state) ?? "Confirmed without a written summary."}
            </p>
            {formatWhen(state.confirmed_at ?? round?.confirmed_at) ? (
              <p className="mt-2 text-xs text-[var(--color-muted)]">
                Confirmed {timeLabel(state.confirmed_at ?? round?.confirmed_at, "date")}. The plan and
                every run follow this scope.
              </p>
            ) : null}
            {readOnly ? null : (
              <div className="mt-4 border-t border-[var(--color-border)] pt-3">
                <FocusInput
                  id="clarify-more-focus"
                  label="Has the direction changed? Tell the agent what's new"
                  value={focus}
                  onChange={setFocus}
                  disabled={disabled}
                />
                <div className="mt-2 flex flex-wrap items-center gap-3">
                  <ActionButton
                    busy={actions.ask.busy}
                    disabled={disabled}
                    pendingLabel="Asking…"
                    className={SECONDARY}
                    onClick={ask}
                  >
                    Ask more questions
                  </ActionButton>
                  {toPlan("Go to the plan")}
                </div>
                <ActionError action={actions.ask} />
              </div>
            )}
          </section>
          <ScopeHistory state={state} />
        </>
      )}
    </>
  );
}
