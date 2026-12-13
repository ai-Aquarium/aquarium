"use client";

import { useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import {
  answerProgress,
  answersPayload,
  effectiveDraft,
  latestRound,
  roundQuestions,
  type AnswerDrafts,
} from "@/components/projects/scope/clarify";
import { QuestionCard } from "@/components/projects/scope/QuestionCard";
import { LINK, PRIMARY, SECONDARY } from "@/components/projects/scope/ui";
import type { ScopeActions } from "@/components/projects/scope/useScopeActions";
import type { ProjectTab } from "@/components/projects/tabs/types";
import { useT } from "@/i18n";
import type { ClarifyState } from "@/types";

/**
 * Scope questions in the wide middle Project chat panel: numbered questions
 * with answer chips, free-text answers, Skip, an "x of N answered" counter
 * with progress bar, and one button that saves the answers and drafts the plan
 * without a separate "Here's what I understood" confirm step.
 */
export function ChatQuestionsCard({
  state,
  actions,
  readOnly,
  onNavigate,
}: {
  state: ClarifyState;
  actions: ScopeActions;
  readOnly: boolean;
  onNavigate: (tab: ProjectTab) => void;
}) {
  const t = useT("projects");
  const [drafts, setDrafts] = useState<AnswerDrafts>({});
  const [refusal, setRefusal] = useState<string | null>(null);

  const round = latestRound(state);
  if (!round) return null;

  const questions = roundQuestions(state, round.round_no);
  const payload = answersPayload(questions, drafts);
  const progress = answerProgress(questions, drafts);
  const unanswered = questions.filter((q) => {
    const d = effectiveDraft(q, drafts);
    return !d.skip && !d.answer.trim();
  });
  const disabled = actions.anyBusy;
  const drafting = actions.save.busy || actions.confirmDraft.busy;
  const pct =
    progress.total > 0
      ? Math.round((progress.answered / progress.total) * 100)
      : 100;

  const heading =
    questions.length === 0
      ? t("scopeChat.readyTitle")
      : round.round_no > 1
        ? t("scopeChat.followUpTitle")
        : questions.length === 1
          ? t("scopeChat.titleOne")
          : t("scopeChat.title", { count: questions.length });

  const counterText =
    progress.skipped > 0
      ? t("scopeChat.progressSkipped", {
          answered: progress.answered,
          total: progress.total,
          skipped: progress.skipped,
        })
      : t("scopeChat.progress", {
          answered: progress.answered,
          total: progress.total,
        });

  const handleDoneAndDraft = () => {
    setRefusal(null);
    actions.saveAndDraft(
      payload,
      () => setDrafts({}),
      (result) => {
        if (result.plan_draft?.status === "refused") {
          setRefusal(result.plan_draft.detail || t("scopeChat.draftRefusedFallback"));
        } else {
          onNavigate("plan");
        }
      },
    );
  };

  return (
    <section
      data-component="ChatQuestionsCard"
      className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-1 py-2"
    >
      <header className="sticky top-0 z-10 rounded-2xl border border-[var(--color-accent)]/40 bg-[var(--color-surface)] p-3.5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold text-[var(--color-fg)]">{heading}</h2>
            {questions.length > 0 ? (
              <p
                data-component="ClarifyProgress"
                className="mt-0.5 text-xs text-[var(--color-muted)]"
              >
                {counterText}
                {!readOnly && unanswered.length > 0
                  ? ` · ${t("scopeChat.progressHint")}`
                  : ""}
              </p>
            ) : (
              <p className="mt-0.5 text-xs text-[var(--color-muted)]">
                {readOnly ? t("scopeChat.readOnlyBody") : t("scopeChat.readyBody")}
              </p>
            )}
            {round.focus ? (
              <p className="mt-1 text-xs text-[var(--color-muted)]">
                {t("scopeChat.focus", { focus: round.focus })}
              </p>
            ) : null}
          </div>
          {!readOnly ? (
            <div className="flex flex-wrap items-center gap-2">
              {unanswered.length > 0 ? (
                <button
                  type="button"
                  className={SECONDARY}
                  disabled={disabled}
                  data-appmcp-hint="Skip all remaining unanswered questions"
                  onClick={() => {
                    actions.save.clearError();
                    setDrafts((prev) => {
                      const next = { ...prev };
                      for (const q of unanswered) next[q.id] = { answer: "", skip: true };
                      return next;
                    });
                  }}
                >
                  {t("scopeChat.skipRest")}
                </button>
              ) : null}
              <ActionButton
                busy={drafting}
                disabled={disabled}
                pendingLabel={t("scopeChat.draftingPlan")}
                data-appmcp-hint="Save your answers and draft the project plan"
                className={PRIMARY}
                onClick={handleDoneAndDraft}
              >
                {t("scopeChat.doneDraft")}
              </ActionButton>
            </div>
          ) : null}
        </div>
        {questions.length > 0 ? (
          <div
            role="progressbar"
            aria-label={counterText}
            aria-valuenow={progress.answered}
            aria-valuemin={0}
            aria-valuemax={progress.total}
            className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--color-surface)]"
          >
            <div
              className="h-full rounded-full bg-[var(--color-accent)] transition-[width]"
              style={{ width: `${pct}%` }}
            />
          </div>
        ) : null}
      </header>

      {refusal ? (
        <div
          data-component="ClarifyDraftRefused"
          className="flex flex-wrap items-center gap-2 rounded-2xl border border-[var(--color-warn)]/40 bg-[var(--color-warn)]/10 p-3 text-sm text-[var(--color-warn-text)]"
        >
          <span role="alert" className="min-w-0 flex-1">
            {t("scopeChat.draftRefused", { detail: refusal })}
          </span>
          <button
            type="button"
            className={LINK}
            disabled={disabled}
            data-appmcp-hint="Open the Plan tab"
            onClick={() => onNavigate("plan")}
          >
            {t("scopeChat.openPlan")}
          </button>
        </div>
      ) : null}

      <ActionError action={actions.save} />
      <ActionError action={actions.confirmDraft} />

      {questions.length > 0 ? (
        <ol data-component="ClarifyQuestions" className="flex flex-col gap-3">
          {questions.map((q, i) => (
            <QuestionCard
              key={q.id}
              index={i + 1}
              question={q}
              draft={effectiveDraft(q, drafts)}
              readOnly={readOnly}
              disabled={disabled}
              onChange={(draft) => {
                actions.save.clearError();
                setDrafts((prev) => ({ ...prev, [q.id]: draft }));
              }}
            />
          ))}
        </ol>
      ) : null}

      {round.understanding && (questions.length === 0 || readOnly) ? (
        <p className="whitespace-pre-wrap rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/40 p-3.5 text-sm">
          {round.understanding}
        </p>
      ) : null}

      {!readOnly ? (
        <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--color-border)] pt-3">
          <button
            type="button"
            className={LINK}
            disabled={disabled}
            data-appmcp-hint="Skip the scope questions and open the plan"
            onClick={() => onNavigate("plan")}
          >
            {t("scopeChat.skipToPlan")}
          </button>
        </footer>
      ) : null}
    </section>
  );
}
