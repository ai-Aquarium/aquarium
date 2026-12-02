"use client";

import { useT } from "@/i18n/client";
import type { GoalAtlasTreeNode } from "@/types";

import {
  sidLabel,
  suggestionTarget,
  suggestionTone,
  type AtlasSuggestion,
} from "./atlas-model";

/**
 * NEEDS YOUR DECISION — the pending suggestion rows (empty until PR5's
 * generator lands). Typed chips: purple = structural (NEW SUB-GOAL /
 * NEW METRIC), amber = edge (LINK PROJECT / BIND PLAYBOOK / ADOPT INPUT /
 * ASSIGN AGENT). `GO ▸` re-scopes the atlas to where the row attaches;
 * Activate/Decline stay disabled until PR6's endpoints exist.
 */

const TYPE_CHIP_CLASS: Record<"structural" | "edge", string> = {
  structural: "bg-violet-500/15 text-violet-300",
  edge: "bg-amber-500/15 text-[var(--color-warn-text)]",
};

function DecisionRow({
  suggestion,
  target,
  onGo,
}: {
  suggestion: AtlasSuggestion;
  target: string;
  onGo: (goalId: string) => void;
}) {
  const t = useT("goalAtlas");
  const tone = suggestionTone(suggestion);
  const attachGoalId = suggestion.attach_goal_id;
  const typeKey = `decisions.types.${suggestion.type}`;
  const typeLabel = t.has(typeKey) ? t(typeKey) : t("decisions.types.unknown");
  return (
    <li
      data-component="AtlasDecisionRow"
      data-sid={suggestion.sid}
      data-suggestion-type={suggestion.type}
      className="flex flex-col gap-1.5 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2.5"
    >
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span
          className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
            tone === "structural" ? "bg-violet-500/15 text-violet-300" : "bg-amber-500/15 text-[var(--color-warn-text)]"
          }`}
        >
          {sidLabel(suggestion.sid)}
        </span>
        <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${TYPE_CHIP_CLASS[tone]}`}>
          {typeLabel}
        </span>
        <span className="min-w-0 font-medium text-[var(--color-fg)] [overflow-wrap:anywhere]">
          {suggestion.label}
        </span>
        {target ? (
          <span className="text-xs text-[var(--color-muted)]">
            {t("decisions.at", { target })}
          </span>
        ) : null}
        {suggestion.confidence !== null ? (
          <span className="text-xs text-[var(--color-muted)]">
            {t("decisions.confidence", { pct: Math.round(suggestion.confidence * 100) })}
          </span>
        ) : null}
        <span className="flex-1" />
        {attachGoalId ? (
          <button
            type="button"
            data-appmcp-hint={`Re-scope the atlas to ${target || attachGoalId}, where ${sidLabel(suggestion.sid)} attaches`}
            title={t("decisions.goHint")}
            onClick={() => onGo(attachGoalId)}
            className="inline-flex min-h-8 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-xs font-semibold text-[var(--color-accent)]"
          >
            {t("decisions.go")}
          </button>
        ) : null}
        <button
          type="button"
          disabled
          title={t("decisions.stubHint")}
          data-appmcp-hint={`Activate suggestion ${sidLabel(suggestion.sid)} — available when suggestions ship (PR6)`}
          className="inline-flex min-h-8 items-center rounded-[var(--radius-md)] bg-[var(--color-accent)] px-2.5 text-xs font-semibold text-[var(--color-accent-fg)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t("decisions.activate")}
        </button>
        <button
          type="button"
          disabled
          title={t("decisions.stubHint")}
          data-appmcp-hint={`Decline suggestion ${sidLabel(suggestion.sid)} — available when suggestions ship (PR6)`}
          className="inline-flex min-h-8 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2.5 text-xs font-semibold text-[var(--color-muted)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t("decisions.decline")}
        </button>
      </div>
      {suggestion.evidence ? (
        <p className="text-xs text-[var(--color-muted)] [overflow-wrap:anywhere]">
          {suggestion.evidence}
        </p>
      ) : null}
    </li>
  );
}

export function DecisionList({
  suggestions,
  treeById,
  onGo,
}: {
  suggestions: AtlasSuggestion[];
  treeById: Map<string, GoalAtlasTreeNode>;
  onGo: (goalId: string) => void;
}) {
  const t = useT("goalAtlas");
  return (
    <section
      data-component="AtlasDecisionList"
      aria-label={t("decisions.title")}
      className="flex flex-col gap-2 rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3 sm:p-4"
    >
      <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
        {t("decisions.title")}
      </h2>
      {suggestions.length === 0 ? (
        <p className="rounded-[var(--radius-lg)] border border-dashed border-[var(--color-border)] p-4 text-sm text-[var(--color-muted)]">
          {t("decisions.empty")}
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {suggestions.map((s) => (
            <DecisionRow
              key={s.sid}
              suggestion={s}
              target={suggestionTarget(s, treeById)}
              onGo={onGo}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
