"use client";

import { useT } from "@/i18n/client";
import type { GoalAtlasPayload, GoalAtlasTreeNode } from "@/types";

import {
  sidLabel,
  suggestionTarget,
  versionsOf,
  type AtlasSuggestion,
} from "./atlas-model";

/**
 * The right rails: JUMP TO SUGGESTIONS (each pending row with its level +
 * `GO ▸` re-scope), AGENTS ON THIS GOAL (runs / Δ / share bars from the
 * payload's `agents`), and GRAPH VERSIONS (stub until PR7).
 */

function RailCard({
  title,
  component,
  children,
}: {
  title: string;
  component: string;
  children: React.ReactNode;
}) {
  return (
    <section
      data-component={component}
      aria-label={title}
      className="flex flex-col gap-2 rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3"
    >
      <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
        {title}
      </h2>
      {children}
    </section>
  );
}

function JumpRail({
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
    <RailCard title={t("rails.jump")} component="AtlasJumpRail">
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

function VersionsRail({ payload }: { payload: GoalAtlasPayload }) {
  const t = useT("goalAtlas");
  const versions = versionsOf(payload);
  return (
    <RailCard title={t("rails.versions")} component="AtlasVersionsRail">
      {versions.length === 0 ? (
        <p className="text-sm text-[var(--color-muted)]">{t("rails.versionsStub")}</p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {versions.map((v) => (
            <li
              key={v.version}
              data-component="AtlasVersionRow"
              className="flex items-center gap-2 text-sm text-[var(--color-fg)]"
            >
              <span className="font-medium">{t("rails.versionRow", { version: v.version })}</span>
              {v.score !== null ? (
                <span className="text-[11px] text-[var(--color-muted)]">{Math.round(v.score)}</span>
              ) : null}
              {v.current ? (
                <span className="rounded-full bg-[var(--color-accent)] px-2 py-0.5 text-[10px] font-semibold text-[var(--color-accent-fg)]">
                  {t("rails.current")}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </RailCard>
  );
}

export function AtlasRails({
  payload,
  suggestions,
  treeById,
  onGo,
}: {
  payload: GoalAtlasPayload;
  suggestions: AtlasSuggestion[];
  treeById: Map<string, GoalAtlasTreeNode>;
  onGo: (goalId: string) => void;
}) {
  return (
    <div data-component="AtlasRails" className="flex flex-col gap-4">
      <JumpRail suggestions={suggestions} treeById={treeById} onGo={onGo} />
      <AgentsRail payload={payload} />
      <VersionsRail payload={payload} />
    </div>
  );
}
