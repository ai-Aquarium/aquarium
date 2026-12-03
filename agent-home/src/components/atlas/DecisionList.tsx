"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { useConfirm } from "@/components/ui/useConfirm";
import { useT } from "@/i18n/client";
import type { GoalAtlasTreeNode, GoalSuggestionActivateInput } from "@/types";

import {
  sidLabel,
  suggestionTarget,
  suggestionTone,
  type AtlasSuggestion,
} from "./atlas-model";

/**
 * NEEDS YOUR DECISION — the pending suggestion rows. Typed chips: purple =
 * structural (NEW SUB-GOAL / NEW METRIC), amber = edge (LINK PROJECT /
 * BIND PLAYBOOK / ADOPT INPUT / ASSIGN AGENT). `GO ▸` re-scopes the atlas to
 * where the row attaches; Activate runs the row's mechanism server-side
 * (PR6) and Decline tombstones it — both remove the row optimistically.
 */

const TYPE_CHIP_CLASS: Record<"structural" | "edge", string> = {
  structural: "bg-violet-500/15 text-violet-300",
  edge: "bg-amber-500/15 text-[var(--color-warn-text)]",
};

async function decide(
  goalId: string,
  sid: string,
  action: "activate" | "decline",
  input?: GoalSuggestionActivateInput,
): Promise<void> {
  const res = await fetch(
    `/api/goals/${encodeURIComponent(goalId)}/atlas/suggestions/${encodeURIComponent(sid)}/${action}`,
    {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(input ?? {}),
    },
  );
  if (!res.ok) {
    const body: { detail?: unknown } = await res.json().catch(() => ({}));
    throw new Error(
      typeof body?.detail === "string" ? body.detail : `HTTP ${res.status}`,
    );
  }
}

function DecisionRow({
  suggestion,
  target,
  busy,
  error,
  onGo,
  onActivate,
  onDecline,
}: {
  suggestion: AtlasSuggestion;
  target: string;
  busy: boolean;
  error: string | null;
  onGo: (goalId: string) => void;
  onActivate: (suggestion: AtlasSuggestion) => unknown;
  onDecline: (suggestion: AtlasSuggestion) => unknown;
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
        <ActionButton
          busy={busy}
          title={t("decisions.activateHint", { sid: sidLabel(suggestion.sid) })}
          data-appmcp-hint={`Activate suggestion ${sidLabel(suggestion.sid)} — run what it proposes`}
          onAction={() => onActivate(suggestion)}
          className="inline-flex min-h-8 items-center rounded-[var(--radius-md)] bg-[var(--color-accent)] px-2.5 text-xs font-semibold text-[var(--color-accent-fg)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t("decisions.activate")}
        </ActionButton>
        <ActionButton
          busy={busy}
          title={t("decisions.declineHint", { sid: sidLabel(suggestion.sid) })}
          data-appmcp-hint={`Decline suggestion ${sidLabel(suggestion.sid)} — it will not be offered again`}
          onAction={() => onDecline(suggestion)}
          className="inline-flex min-h-8 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2.5 text-xs font-semibold text-[var(--color-muted)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t("decisions.decline")}
        </ActionButton>
      </div>
      {suggestion.evidence ? (
        <p className="text-xs text-[var(--color-muted)] [overflow-wrap:anywhere]">
          {suggestion.evidence}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-xs text-[var(--color-danger,#f87171)]">
          {error}
        </p>
      ) : null}
    </li>
  );
}

export function DecisionList({
  goalId,
  suggestions,
  treeById,
  onGo,
}: {
  /** The focused goal — the suggestions all belong to it. */
  goalId: string;
  suggestions: AtlasSuggestion[];
  treeById: Map<string, GoalAtlasTreeNode>;
  onGo: (goalId: string) => void;
}) {
  const t = useT("goalAtlas");
  const { ask, askText, dialog } = useConfirm();
  const router = useRouter();
  // Sids whose decision landed — removed optimistically; a refetch rebuilds.
  const [decided, setDecided] = useState<ReadonlySet<string>>(new Set());
  const [busySid, setBusySid] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  // "Evaluate now" — spawns the suggestion pass, polls it, then refreshes.
  const [passBusy, setPassBusy] = useState(false);
  const [passMsg, setPassMsg] = useState<string | null>(null);

  const visible = suggestions.filter((s) => !decided.has(s.sid));

  async function run(
    s: AtlasSuggestion,
    action: "activate" | "decline",
    input?: GoalSuggestionActivateInput,
  ): Promise<void> {
    setBusySid(s.sid);
    try {
      await decide(goalId, s.sid, action, input);
      setDecided((prev) => new Set(prev).add(s.sid));
      setErrors((prev) => {
        const next = { ...prev };
        delete next[s.sid];
        return next;
      });
    } catch (err) {
      setErrors((prev) => ({
        ...prev,
        [s.sid]: t("decisions.failed", {
          sid: sidLabel(s.sid),
          action: t(`decisions.${action}`),
          detail: err instanceof Error ? err.message : String(err),
        }),
      }));
    } finally {
      setBusySid(null);
    }
  }

  async function evaluateNow(): Promise<void> {
    setPassBusy(true);
    setPassMsg(null);
    try {
      const res = await fetch("/api/goals/atlas/suggest-run", {
        method: "POST",
      });
      if (!res.ok) {
        const body: { detail?: unknown } = await res.json().catch(() => ({}));
        throw new Error(
          typeof body?.detail === "string" ? body.detail : `HTTP ${res.status}`,
        );
      }
      const deadline = Date.now() + 10 * 60 * 1000;
      for (;;) {
        await new Promise((r) => setTimeout(r, 2500));
        const sres = await fetch("/api/goals/atlas/suggest-run/status");
        if (!sres.ok) throw new Error(`HTTP ${sres.status}`);
        const st: { running: boolean; exit_code: number | null } =
          await sres.json();
        if (!st.running) {
          if (st.exit_code === 0) {
            setPassMsg(t("decisions.evalDone"));
            router.refresh();
          } else {
            setPassMsg(
              t("decisions.evalFailed", {
                code: String(st.exit_code ?? "?"),
              }),
            );
          }
          break;
        }
        if (Date.now() > deadline) {
          setPassMsg(t("decisions.evalTimeout"));
          break;
        }
      }
    } catch (err) {
      setPassMsg(
        t("decisions.evalError", {
          detail: err instanceof Error ? err.message : String(err),
        }),
      );
    } finally {
      setPassBusy(false);
    }
  }

  async function handleActivate(s: AtlasSuggestion): Promise<void> {
    const input: GoalSuggestionActivateInput = {};
    // Edge-decisions that move real wiring get a confirm; a new metric
    // needs the name the suggestion's payload does not carry.
    if (s.type === "bind_playbook") {
      const ok = await ask({
        title: t("decisions.confirmBindPlaybookTitle", {
          ref: s.attach_ref ?? s.label,
        }),
        body: t("decisions.confirmBindPlaybookBody"),
        confirmLabel: t("decisions.activate"),
        tone: "accent",
      });
      if (!ok) return;
    } else if (s.type === "adopt_input") {
      const ok = await ask({
        title: t("decisions.confirmAdoptInputTitle", {
          ref: s.attach_ref ?? s.label,
        }),
        body: t("decisions.confirmAdoptInputBody"),
        confirmLabel: t("decisions.activate"),
        tone: "accent",
      });
      if (!ok) return;
    } else if (s.type === "new_metric") {
      const name = await askText({
        title: t("decisions.metricNameTitle"),
        body: t("decisions.metricNameBody"),
        confirmLabel: t("decisions.activate"),
        label: t("decisions.metricNameLabel"),
        placeholder: t("decisions.metricNamePlaceholder"),
        tone: "accent",
      });
      if (!name) return;
      input.name = name;
    }
    await run(s, "activate", input);
  }

  return (
    <section
      data-component="AtlasDecisionList"
      aria-label={t("decisions.title")}
      className="flex flex-col gap-2 rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3 sm:p-4"
    >
      <div className="flex items-center gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
          {t("decisions.title")}
        </h2>
        <span className="flex-1" />
        <ActionButton
          busy={passBusy}
          title={t("decisions.evalNowHint")}
          data-appmcp-hint="Run the goal suggestion pass now — the same pass the nightly timer runs — then refresh this list"
          onAction={evaluateNow}
          className="inline-flex min-h-7 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-[11px] font-semibold text-[var(--color-accent)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {passBusy ? t("decisions.evalRunning") : t("decisions.evalNow")}
        </ActionButton>
      </div>
      {passMsg ? (
        <p className="text-xs text-[var(--color-muted)]">{passMsg}</p>
      ) : null}
      {visible.length === 0 ? (
        <p className="rounded-[var(--radius-lg)] border border-dashed border-[var(--color-border)] p-4 text-sm text-[var(--color-muted)]">
          {t("decisions.empty")}
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {visible.map((s) => (
            <DecisionRow
              key={s.sid}
              suggestion={s}
              target={suggestionTarget(s, treeById)}
              busy={busySid === s.sid}
              error={errors[s.sid] ?? null}
              onGo={onGo}
              onActivate={handleActivate}
              onDecline={(row) => run(row, "decline")}
            />
          ))}
        </ul>
      )}
      {dialog}
    </section>
  );
}
