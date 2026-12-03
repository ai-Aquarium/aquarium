"use client";

import type { ReactNode } from "react";

import { useT } from "@/i18n/client";
import type { GoalAtlasPayload, GoalAtlasVersionDetail } from "@/types";

import {
  agentOptions,
  filterAtlasEdges,
  isLockedEdge,
  isSuggestedEdge,
  parentCrumb,
  versionsOf,
  type AtlasFilters,
  type AtlasSuggestion,
  type EdgeDelta,
  type FilterKind,
} from "./atlas-model";
import { CorrelationGraph } from "./CorrelationGraph";

/**
 * Centre panel — the ATLAS surface: toolbar (breadcrumb, `↑ parent`,
 * `Agent: all ▾`, version picker, `⇄ compare`), the FILTER strip, and the
 * React Flow canvas. All controls carry `data-appmcp-hint` for the semantic
 * layer.
 *
 * PR7 modes: `view` swaps the live edge set for a version's snapshot
 * (read-only banner, decisions suppressed upstream); `compare` overlays the
 * baseline→live delta on the current canvas (NEW / strike-through / Δ tags).
 */

const KIND_KEYS: FilterKind[] = ["projects", "skills", "data", "locked", "suggested"];

/** View mode shows the snapshot exactly as recorded — every column on. */
const VIEW_FILTERS: AtlasFilters = {
  projects: true,
  skills: true,
  data: true,
  locked: true,
  suggested: true,
};

export function AtlasPanel({
  payload,
  agent,
  filters,
  onToggleFilter,
  suggestions,
  onFocus,
  onAgent,
  view,
  compare,
  onViewVersion,
  onToggleCompare,
  headerAction,
}: {
  payload: GoalAtlasPayload;
  agent: string | null;
  filters: AtlasFilters;
  onToggleFilter: (kind: FilterKind) => void;
  suggestions: AtlasSuggestion[];
  onFocus: (goalId: string) => void;
  onAgent: (profile: string | null) => void;
  /** The version being viewed read-only, or null on the live graph. */
  view: GoalAtlasVersionDetail | null;
  /** The ⇄ overlay: baseline version → live edges, or null. */
  compare: { base: number; delta: EdgeDelta } | null;
  /** Open a version read-only (`null` = back to the live graph). */
  onViewVersion: (version: number | null) => void;
  /** Toggle the ⇄ overlay (latest version's own stepwise delta). */
  onToggleCompare: () => void;
  /** Trailing control in the toolbar — the panel's maximize toggle. */
  headerAction?: ReactNode;
}) {
  const t = useT("goalAtlas");
  const { edges, goal } = payload;
  const viewing = view !== null;
  const effectiveEdges = viewing ? view.snapshot.edges : edges;
  const filtered = filterAtlasEdges(effectiveEdges, viewing ? VIEW_FILTERS : filters);
  const effectiveGoal: GoalAtlasPayload["goal"] = viewing
    ? { ...goal, title: view.snapshot.goal.title, score: view.snapshot.goal.score }
    : goal;
  const allEdges = [
    ...effectiveEdges.projects,
    ...effectiveEdges.skills,
    ...effectiveEdges.data,
  ];
  const counts: Record<FilterKind, number> = {
    projects: effectiveEdges.projects.length,
    skills: effectiveEdges.skills.length,
    data: effectiveEdges.data.length,
    locked: allEdges.filter(isLockedEdge).length,
    suggested: allEdges.filter(isSuggestedEdge).length,
  };
  const parent = parentCrumb(payload);
  const versions = versionsOf(payload);
  const current = versions.find((v) => v.current) ?? versions[0];
  const agents = agentOptions(payload.agents, agent);
  const crumbs = goal.path;

  return (
    <section
      data-component="AtlasPanel"
      aria-label={t("panel.title")}
      className="flex flex-col gap-3 rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3 sm:p-4"
    >
      {/* Toolbar: breadcrumb · ↑ parent · Agent filter · version · compare */}
      <div className="flex flex-wrap items-center gap-2">
        <nav aria-label={t("panel.breadcrumbLabel")} className="flex min-w-0 flex-wrap items-center gap-1 text-xs text-[var(--color-muted)]">
          <span aria-hidden>⌂</span>
          {crumbs.map((crumb, i) => {
            const last = i === crumbs.length - 1;
            return (
              <span key={crumb.id} className="inline-flex min-w-0 items-center gap-1">
                {i > 0 ? <span aria-hidden>›</span> : null}
                {last ? (
                  <span className="font-semibold text-[var(--color-fg)]">{crumb.title}</span>
                ) : (
                  <button
                    type="button"
                    data-appmcp-hint={`Re-scope the atlas to ancestor goal ${crumb.title}`}
                    onClick={() => onFocus(crumb.id)}
                    className="truncate hover:text-[var(--color-fg)] hover:underline"
                  >
                    {crumb.title}
                  </button>
                )}
              </span>
            );
          })}
        </nav>
        <span className="flex-1" />
        <button
          type="button"
          disabled={!parent}
          title={t("panel.parentHint")}
          data-appmcp-hint="Re-scope the atlas to the parent goal"
          onClick={() => parent && onFocus(parent.id)}
          className="inline-flex min-h-8 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-xs font-medium text-[var(--color-fg)] disabled:opacity-40"
        >
          {t("panel.parent")}
        </button>
        <label className="inline-flex items-center gap-1 text-xs text-[var(--color-muted)]">
          <select
            aria-label={t("panel.agentFilter")}
            title={t("panel.agentHint")}
            data-appmcp-hint="Scope the page's edges and rails to one agent's contribution"
            value={agent ?? ""}
            onChange={(e) => onAgent(e.target.value || null)}
            className="min-h-8 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2 text-xs text-[var(--color-fg)]"
          >
            <option value="">{t("panel.agentAll")}</option>
            {agents.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </label>
        <label className="inline-flex items-center gap-1 text-xs text-[var(--color-muted)]">
          <select
            aria-label={t("panel.versionLabel")}
            title={t("panel.versionHint")}
            data-appmcp-hint="Open a recorded graph version read-only, or stay on the live graph"
            value={view ? String(view.version) : ""}
            onChange={(e) =>
              onViewVersion(e.target.value ? Number(e.target.value) : null)
            }
            className="min-h-8 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2 text-xs text-[var(--color-fg)]"
          >
            <option value="">
              {current
                ? t("panel.versionLatest", { version: current.version })
                : t("panel.versionEmpty")}
            </option>
            {versions.map((v) => (
              <option key={v.version} value={v.version}>
                {t("rails.versionRow", { version: v.version })}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          disabled={versions.length === 0 && !compare}
          title={t("panel.compareHint")}
          data-appmcp-hint="Overlay what changed since the previous graph version on the live canvas"
          onClick={onToggleCompare}
          className={`inline-flex min-h-8 items-center rounded-[var(--radius-md)] border px-2 text-xs font-medium disabled:opacity-40 ${
            compare
              ? "border-[var(--color-accent)] text-[var(--color-accent)]"
              : "border-[var(--color-border)] text-[var(--color-fg)]"
          }`}
        >
          {compare ? t("panel.compareExit") : t("panel.compare")}
        </button>
        {headerAction}
      </div>

      {/* PR7 mode banners */}
      {viewing ? (
        <p
          data-component="AtlasViewBanner"
          role="status"
          className="flex flex-wrap items-center gap-2 rounded-[var(--radius-lg)] border border-[var(--color-accent)]/50 bg-[var(--color-accent)]/10 px-3 py-1.5 text-xs text-[var(--color-fg)]"
        >
          <span className="min-w-0 flex-1">
            {t("panel.viewingVersion", { version: view.version })}
          </span>
          <button
            type="button"
            data-appmcp-hint="Leave the read-only version view and return to the live graph"
            onClick={() => onViewVersion(null)}
            className="inline-flex min-h-7 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-[11px] font-semibold text-[var(--color-fg)]"
          >
            {t("panel.exitView")}
          </button>
        </p>
      ) : null}
      {compare ? (
        <p
          data-component="AtlasCompareBanner"
          role="status"
          className="flex flex-wrap items-center gap-2 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-1.5 text-xs text-[var(--color-muted)]"
        >
          <span className="min-w-0 flex-1">
            {t("panel.comparingVersion", { version: compare.base })}
          </span>
          <button
            type="button"
            data-appmcp-hint="Clear the compare overlay from the canvas"
            onClick={onToggleCompare}
            className="inline-flex min-h-7 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-[11px] font-semibold text-[var(--color-fg)]"
          >
            {t("panel.compareExit")}
          </button>
        </p>
      ) : null}

      {/* FILTER strip */}
      <div
        data-component="AtlasFilterStrip"
        className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-1.5 text-xs"
      >
        <span className="font-semibold uppercase tracking-wide text-[var(--color-muted)]">
          {t("panel.filterLabel")}
        </span>
        {KIND_KEYS.map((kind) => (
          <label key={kind} className="inline-flex cursor-pointer items-center gap-1 text-[var(--color-fg)]">
            <input
              type="checkbox"
              checked={viewing ? VIEW_FILTERS[kind] : filters[kind]}
              onChange={() => onToggleFilter(kind)}
              disabled={viewing}
              data-appmcp-hint={`Toggle ${kind} nodes in the atlas graph`}
              className="h-3.5 w-3.5 accent-[var(--color-accent)] disabled:opacity-40"
            />
            {t(`panel.kind.${kind}`)} {counts[kind]}
          </label>
        ))}
        <span className="ml-auto text-[var(--color-muted)]" data-component="AtlasFilterCount">
          {t("panel.showing", {
            shown: filtered.shown,
            total: filtered.total,
            filtered: filtered.filteredCount,
          })}
        </span>
      </div>

      {/* The graph slot — PR4's React Flow + ELK canvas. */}
      <CorrelationGraph
        goal={effectiveGoal}
        edges={effectiveEdges}
        filtered={filtered}
        suggestions={viewing ? [] : suggestions}
        suggestedOn={viewing || filters.suggested}
        delta={compare?.delta ?? null}
        onGo={onFocus}
      />
      <p className="text-right text-[11px] text-[var(--color-muted)]">{t("panel.legend")}</p>
    </section>
  );
}
