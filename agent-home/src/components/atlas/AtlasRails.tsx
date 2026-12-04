"use client";

import { useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { useConfirm } from "@/components/ui/useConfirm";
import { useT } from "@/i18n/client";
import type { GoalAtlasPayload, GoalAtlasTreeNode } from "@/types";

import {
  sidLabel,
  suggestionTarget,
  versionsOf,
  type AtlasSuggestion,
  type AtlasVersion,
} from "./atlas-model";

/**
 * The right rails: JUMP TO SUGGESTIONS (each pending row with its level +
 * `GO ▸` re-scope), AGENTS ON THIS GOAL (runs / Δ / share bars from the
 * payload's `agents`), and GRAPH VERSIONS — each recorded version with its
 * delta summary, a `view` (read-only snapshot) / `⇄` (compare overlay) /
 * `restore` (copy-forward, human-confirmed) affordance.
 */

function RailCard({
  title,
  component,
  action,
  children,
}: {
  title: string;
  component: string;
  /** Trailing control in the card header — the rail's maximize toggle. */
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section
      data-component={component}
      aria-label={title}
      className="flex flex-col gap-2 rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
          {title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function JumpRail({
  suggestions,
  treeById,
  onGo,
  action,
}: {
  suggestions: AtlasSuggestion[];
  treeById: Map<string, GoalAtlasTreeNode>;
  onGo: (goalId: string) => void;
  /** Trailing control in the card header — the rail's maximize toggle. */
  action?: React.ReactNode;
}) {
  const t = useT("goalAtlas");
  return (
    <RailCard title={t("rails.jump")} component="AtlasJumpRail" action={action}>
      {suggestions.length === 0 ? (
        <p className="text-sm text-[var(--color-muted)]">{t("rails.jumpEmpty")}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {suggestions.map((s) => {
            const target = suggestionTarget(s, treeById);
            return (
              <li
                key={s.sid}
                data-component="AtlasJumpRow"
                data-sid={s.sid}
                className="flex items-center gap-2 text-sm"
              >
                <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-[var(--color-warn-text)]">
                  {sidLabel(s.sid)}
                </span>
                <span className="min-w-0 flex-1 truncate text-[var(--color-fg)]">{s.label}</span>
                {s.level !== null ? (
                  <span className="shrink-0 text-[11px] text-[var(--color-muted)]">
                    {t("rails.level", { level: s.level })}
                  </span>
                ) : null}
                {s.attach_goal_id ? (
                  <button
                    type="button"
                    data-appmcp-hint={`Jump the atlas to ${target || s.attach_goal_id}, where ${sidLabel(s.sid)} lives`}
                    title={t("decisions.goHint")}
                    onClick={() => s.attach_goal_id && onGo(s.attach_goal_id)}
                    className="inline-flex min-h-7 shrink-0 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-[11px] font-semibold text-[var(--color-accent)]"
                  >
                    {t("decisions.go")}
                  </button>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </RailCard>
  );
}

function AgentsRail({ payload }: { payload: GoalAtlasPayload }) {
  const t = useT("goalAtlas");
  return (
    <RailCard title={t("rails.agents")} component="AtlasAgentsRail">
      {payload.agents.length === 0 ? (
        <p className="text-sm text-[var(--color-muted)]">{t("rails.agentsEmpty")}</p>
      ) : (
        <ul className="flex flex-col gap-2.5">
          {payload.agents.map((a) => {
            const pct = Math.round(a.share * 100);
            return (
              <li key={a.profile} data-component="AtlasAgentRow" className="flex flex-col gap-1">
                <div className="flex items-center gap-2 text-sm">
                  <span
                    aria-hidden
                    className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-[var(--color-accent)] text-[10px] font-bold text-[var(--color-accent-fg)]"
                  >
                    {a.profile.slice(0, 1).toUpperCase()}
                  </span>
                  <span className="min-w-0 flex-1 truncate font-medium text-[var(--color-fg)]">
                    {a.profile}
                  </span>
                  <span className="text-[11px] text-[var(--color-muted)]">
                    {t("rails.runs", { count: a.runs })}
                  </span>
                  {a.delta !== null ? (
                    <span className="text-[11px] text-[var(--color-muted)]">
                      {a.delta >= 0
                        ? t("rails.deltaUp", { delta: a.delta })
                        : t("rails.deltaDown", { delta: a.delta })}
                    </span>
                  ) : null}
                </div>
                <div
                  role="presentation"
                  className="h-1.5 overflow-hidden rounded-full bg-[var(--color-surface-2)]"
                >
                  <div
                    className="h-full rounded-full bg-[var(--color-accent)]"
                    style={{ width: `${Math.min(100, pct)}%` }}
                    title={t("rails.share", { pct })}
                  />
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </RailCard>
  );
}

/** `+2 −1` (+ `· Δ3` when fields moved) — the row's stepwise delta summary. */
function DeltaSummary({ v }: { v: AtlasVersion }) {
  const t = useT("goalAtlas");
  return (
    <span
      data-component="AtlasDeltaSummary"
      className="shrink-0 text-[11px] text-[var(--color-muted)]"
      title={t("rails.deltaSummaryHint", {
        added: v.added,
        removed: v.removed,
        changed: v.changed,
      })}
    >
      {t("rails.deltaSummary", {
        added: v.added,
        removed: v.removed,
        changed: v.changed,
      })}
    </span>
  );
}

function VersionsRail({
  payload,
  viewing,
  comparing,
  onView,
  onCompare,
  onRestore,
  restoring,
}: {
  payload: GoalAtlasPayload;
  /** Version number open in the read-only view, or null. */
  viewing: number | null;
  /** Baseline version of the ⇄ overlay, or null. */
  comparing: number | null;
  onView: (version: number | null) => unknown;
  onCompare: (version: number) => unknown;
  onRestore: (version: number) => unknown;
  /** A restore is in flight, so no other version can be restored yet. */
  restoring: boolean;
}) {
  const t = useT("goalAtlas");
  const { ask, dialog } = useConfirm();
  const [error, setError] = useState<string | null>(null);
  const versions = versionsOf(payload);

  async function run(fn: () => unknown): Promise<void> {
    try {
      setError(null);
      await fn();
    } catch (err) {
      setError(
        t("rails.versionFailed", {
          detail: err instanceof Error ? err.message : String(err),
        }),
      );
    }
  }

  async function handleRestore(v: AtlasVersion): Promise<void> {
    const ok = await ask({
      title: t("rails.restoreTitle", { version: v.version }),
      body: t("rails.restoreBody", { version: v.version }),
      confirmLabel: t("rails.restore"),
      tone: "accent",
    });
    if (!ok) return;
    await run(() => onRestore(v.version));
  }

  return (
    <RailCard title={t("rails.versions")} component="AtlasVersionsRail">
      {versions.length === 0 ? (
        <p className="text-sm text-[var(--color-muted)]">{t("rails.versionsEmpty")}</p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {versions.map((v) => {
            const isViewing = viewing === v.version;
            const isComparing = comparing === v.version;
            return (
              <li
                key={v.version}
                data-component="AtlasVersionRow"
                data-version={v.version}
                className="flex flex-wrap items-center gap-2 text-sm text-[var(--color-fg)]"
              >
                <span className="font-medium">
                  {t("rails.versionRow", { version: v.version })}
                </span>
                {v.score !== null ? (
                  <span className="text-[11px] text-[var(--color-muted)]">
                    {Math.round(v.score)}
                  </span>
                ) : null}
                <DeltaSummary v={v} />
                {v.at ? (
                  <span className="text-[11px] text-[var(--color-muted)]">
                    {v.at.slice(0, 10)}
                  </span>
                ) : null}
                {v.actor ? (
                  <span className="truncate text-[11px] text-[var(--color-muted)]">
                    {v.actor}
                  </span>
                ) : null}
                {v.current ? (
                  <span className="rounded-full bg-[var(--color-accent)] px-2 py-0.5 text-[10px] font-semibold text-[var(--color-accent-fg)]">
                    {t("rails.current")}
                  </span>
                ) : null}
                {v.restoredFrom !== null ? (
                  <span className="text-[11px] text-[var(--color-muted)]">
                    {t("rails.restoredFrom", { version: v.restoredFrom })}
                  </span>
                ) : null}
                <span className="flex-1" />
                <button
                  type="button"
                  data-appmcp-hint={`Open graph version v${v.version} read-only`}
                  title={t("rails.viewHint")}
                  onClick={() =>
                    void run(() => onView(isViewing ? null : v.version))
                  }
                  className={`inline-flex min-h-7 items-center rounded-[var(--radius-md)] border px-2 text-[11px] font-semibold ${
                    isViewing
                      ? "border-[var(--color-accent)] text-[var(--color-accent)]"
                      : "border-[var(--color-border)] text-[var(--color-fg)]"
                  }`}
                >
                  {isViewing ? t("rails.viewing") : t("rails.view")}
                </button>
                <button
                  type="button"
                  data-appmcp-hint={`Overlay what changed since v${v.version} on the live canvas`}
                  title={t("rails.compareHint")}
                  onClick={() => void run(() => onCompare(v.version))}
                  className={`inline-flex min-h-7 items-center rounded-[var(--radius-md)] border px-2 text-[11px] font-semibold ${
                    isComparing
                      ? "border-[var(--color-accent)] text-[var(--color-accent)]"
                      : "border-[var(--color-border)] text-[var(--color-fg)]"
                  }`}
                >
                  {t("rails.compare")}
                </button>
                {!v.current ? (
                  <ActionButton
                    title={t("rails.restoreHint")}
                    data-appmcp-hint={`Copy version v${v.version} forward as a new version — history is never rewritten`}
                    onAction={() => handleRestore(v)}
                    disabled={restoring}
                    className="inline-flex min-h-7 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-[11px] font-semibold text-[var(--color-muted)] disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {t("rails.restore")}
                  </ActionButton>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      {error ? (
        <p role="alert" className="text-xs text-[var(--color-danger,#f87171)]">
          {error}
        </p>
      ) : null}
      {dialog}
    </RailCard>
  );
}

export function AtlasRails({
  payload,
  suggestions,
  treeById,
  onGo,
  viewing = null,
  comparing = null,
  onView,
  onCompare,
  onRestore,
  restoring = false,
  headerAction,
}: {
  payload: GoalAtlasPayload;
  suggestions: AtlasSuggestion[];
  treeById: Map<string, GoalAtlasTreeNode>;
  onGo: (goalId: string) => void;
  /** Version number open in the read-only view, or null. */
  viewing?: number | null;
  /** Baseline version of the ⇄ overlay, or null. */
  comparing?: number | null;
  onView?: (version: number | null) => unknown;
  onCompare?: (version: number) => unknown;
  onRestore?: (version: number) => unknown;
  restoring?: boolean;
  /** Trailing control on the top rail card — the rail's maximize toggle. */
  headerAction?: React.ReactNode;
}) {
  return (
    <div data-component="AtlasRails" className="flex flex-col gap-4">
      <JumpRail
        suggestions={suggestions}
        treeById={treeById}
        onGo={onGo}
        action={headerAction}
      />
      <AgentsRail payload={payload} />
      <VersionsRail
        payload={payload}
        viewing={viewing}
        comparing={comparing}
        onView={onView ?? (() => {})}
        onCompare={onCompare ?? (() => {})}
        onRestore={onRestore ?? (() => {})}
        restoring={restoring}
      />
    </div>
  );
}
