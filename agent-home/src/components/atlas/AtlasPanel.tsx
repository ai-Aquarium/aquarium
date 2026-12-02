"use client";

import { useT } from "@/i18n/client";
import type { GoalAtlasPayload } from "@/types";

import {
  agentOptions,
  filterAtlasEdges,
  isLockedEdge,
  isSuggestedEdge,
  parentCrumb,
  versionsOf,
  type AtlasFilters,
  type AtlasSuggestion,
  type FilterKind,
} from "./atlas-model";
import { CorrelationGraph } from "./CorrelationGraph";

/**
 * Centre panel — the ATLAS surface: toolbar (breadcrumb, `↑ parent`,
 * `Agent: all ▾`, `v · latest ▾`, `⇄ compare`), the FILTER strip, and the
 * correlation graph slot (`CorrelationGraph`, a placeholder until PR4).
 * All controls carry `data-appmcp-hint` for the semantic layer.
 */

const KIND_KEYS: FilterKind[] = ["projects", "skills", "data", "locked", "suggested"];

export function AtlasPanel({
  payload,
  agent,
  filters,
  onToggleFilter,
  suggestions,
  onFocus,
  onAgent,
}: {
  payload: GoalAtlasPayload;
  agent: string | null;
  filters: AtlasFilters;
  onToggleFilter: (kind: FilterKind) => void;
  suggestions: AtlasSuggestion[];
  onFocus: (goalId: string) => void;
  onAgent: (profile: string | null) => void;
}) {
  const t = useT("goalAtlas");
  const { edges, goal } = payload;
  const filtered = filterAtlasEdges(edges, filters);
  const allEdges = [...edges.projects, ...edges.skills, ...edges.data];
  const counts: Record<FilterKind, number> = {
    projects: edges.projects.length,
    skills: edges.skills.length,
    data: edges.data.length,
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
        <button
          type="button"
          disabled
          title={t("panel.versionHint")}
          data-appmcp-hint="Pick a graph version — lands with graph versioning (PR7)"
          className="inline-flex min-h-8 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-xs text-[var(--color-muted)] disabled:opacity-40"
        >
          {current
            ? t("panel.versionLatest", { version: current.version })
            : t("panel.versionEmpty")}{" "}
          ▾
        </button>
        <button
          type="button"
          disabled
          title={t("panel.compareHint")}
          data-appmcp-hint="Compare two graph versions — lands with graph versioning (PR7)"
          className="inline-flex min-h-8 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-2 text-xs text-[var(--color-muted)] disabled:opacity-40"
        >
          {t("panel.compare")}
        </button>
      </div>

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
              checked={filters[kind]}
              onChange={() => onToggleFilter(kind)}
              data-appmcp-hint={`Toggle ${kind} nodes in the atlas graph`}
              className="h-3.5 w-3.5 accent-[var(--color-accent)]"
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
        goal={goal}
        edges={edges}
        filtered={filtered}
        suggestions={suggestions}
        suggestedOn={filters.suggested}
        onGo={onFocus}
      />
      <p className="text-right text-[11px] text-[var(--color-muted)]">{t("panel.legend")}</p>
    </section>
  );
}
