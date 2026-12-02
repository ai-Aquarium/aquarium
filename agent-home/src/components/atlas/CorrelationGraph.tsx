"use client";

import { useT } from "@/i18n/client";
import type { GoalAtlasEdge, GoalAtlasPayload } from "@/types";

import {
  isLockedEdge,
  isSuggestedEdge,
  sidLabel,
  type AtlasSuggestion,
  type EdgeColumn,
  type FilteredEdges,
} from "./atlas-model";

/**
 * The ATLAS panel's graph slot — **a placeholder until PR4** swaps the body
 * for the React Flow + ELK canvas (the props below are already the mapped
 * node/edge inputs that canvas consumes). It still honours the FILTER strip:
 * visible edges render as cards, filtered ones stay as dashed placeholders so
 * nothing vanishes silently, and suggested edges draw dashed amber with their
 * S# badge.
 *
 * v7 columns: `FOCUSED GOAL → PROJECTS → SKILLS → DATA` (the focused goal is
 * the only goal node). Playbook edges, when the payload carries them, ride an
 * extra trailing column — there is no filter toggle for them yet.
 */

/** Which column a suggested edge attaches under (v7: suggested edges attach in the graph). */
const GHOST_COLUMN: Record<string, "projects" | "skills" | "data" | "playbooks"> = {
  link_project: "projects",
  bind_playbook: "playbooks",
  adopt_input: "data",
};

function EdgeCard({ edge }: { edge: GoalAtlasEdge }) {
  const t = useT("goalAtlas");
  const suggested = isSuggestedEdge(edge);
  return (
    <div
      data-component="AtlasEdgeCard"
      data-kind={edge.kind}
      data-source={edge.edge_source}
      className={`flex flex-col gap-1 rounded-[var(--radius-lg)] border px-2.5 py-2 text-sm ${
        suggested
          ? "border-dashed border-amber-400/60 text-[var(--color-warn-text)]"
          : "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-fg)]"
      }`}
    >
      <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{edge.ref}</span>
      <span className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--color-muted)]">
        {edge.run_count > 0 ? <span>{t("panel.runs", { count: edge.run_count })}</span> : null}
        {isLockedEdge(edge) ? <span>{t("panel.lockedTag")}</span> : null}
        {suggested ? <span>{t("panel.suggestedTag")}</span> : null}
      </span>
    </div>
  );
}

function GhostCard({ suggestion }: { suggestion: AtlasSuggestion }) {
  const t = useT("goalAtlas");
  return (
    <div
      data-component="AtlasGhostEdge"
      data-sid={suggestion.sid}
      className="flex flex-col gap-1 rounded-[var(--radius-lg)] border border-dashed border-amber-400/60 px-2.5 py-2 text-sm text-[var(--color-warn-text)]"
    >
      <span className="flex min-w-0 items-center gap-2">
        <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold">
          {sidLabel(suggestion.sid)}
        </span>
        <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{suggestion.label}</span>
      </span>
      <span className="text-[11px] text-[var(--color-muted)]">{t("panel.suggestedTag")} ←</span>
    </div>
  );
}

function Column({
  title,
  column,
  ghosts,
  filteredRefs,
}: {
  title: string;
  column: EdgeColumn;
  ghosts: AtlasSuggestion[];
  filteredRefs: string[];
}) {
  const t = useT("goalAtlas");
  return (
    <div data-component="AtlasGraphColumn" className="flex min-w-0 flex-col gap-1.5">
      <h3 className="text-[11px] font-semibold uppercase tracking-wide text-[var(--color-muted)]">
        {title}
      </h3>
      {column.visible.map((edge) => (
        <EdgeCard key={`${edge.kind}:${edge.ref}`} edge={edge} />
      ))}
      {ghosts.map((s) => (
        <GhostCard key={`ghost-${s.sid}`} suggestion={s} />
      ))}
      {column.filtered.map((edge) => (
        <div
          key={`filtered-${edge.kind}:${edge.ref}`}
          data-component="AtlasFilteredNode"
          className="rounded-[var(--radius-lg)] border border-dashed border-[var(--color-border)] px-2.5 py-2 text-xs text-[var(--color-muted)]"
        >
          {t("panel.filteredOut", { ref: edge.ref })}
        </div>
      ))}
      {filteredRefs.map((ref) => (
        <div
          key={`filtered-ghost-${ref}`}
          data-component="AtlasFilteredNode"
          className="rounded-[var(--radius-lg)] border border-dashed border-[var(--color-border)] px-2.5 py-2 text-xs text-[var(--color-muted)]"
        >
          {t("panel.filteredOut", { ref })}
        </div>
      ))}
      {column.visible.length + column.filtered.length + ghosts.length + filteredRefs.length ===
      0 ? (
        <div className="rounded-[var(--radius-lg)] border border-dashed border-[var(--color-border)] px-2.5 py-2 text-xs text-[var(--color-muted)]">
          {t("panel.emptyColumn")}
        </div>
      ) : null}
    </div>
  );
}

export function CorrelationGraph({
  goal,
  filtered,
  suggestions,
  suggestedOn,
}: {
  goal: GoalAtlasPayload["goal"];
  filtered: FilteredEdges;
  /** Pending edge suggestions — ghost nodes under their attach column. */
  suggestions: AtlasSuggestion[];
  suggestedOn: boolean;
}) {
  const t = useT("goalAtlas");
  // Suggested ghosts attach to their column; the `suggested` toggle turns
  // them into the same faint placeholders real filtered nodes get.
  const ghosts: Record<"projects" | "skills" | "data" | "playbooks", AtlasSuggestion[]> = {
    projects: [],
    skills: [],
    data: [],
    playbooks: [],
  };
  const filteredGhostRefs: Record<keyof typeof ghosts, string[]> = {
    projects: [],
    skills: [],
    data: [],
    playbooks: [],
  };
  for (const s of suggestions) {
    const column = GHOST_COLUMN[s.type];
    if (!column) continue;
    if (suggestedOn) ghosts[column].push(s);
    else filteredGhostRefs[column].push(s.label);
  }
  const showPlaybooks = filtered.playbooks.visible.length + ghosts.playbooks.length > 0;
  return (
    <div data-component="CorrelationGraph" className="flex flex-col gap-2">
      <p className="text-[11px] text-[var(--color-muted)]">{t("panel.placeholder")}</p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="flex min-w-0 flex-col gap-1.5">
          <h3 className="text-[11px] font-semibold uppercase tracking-wide text-[var(--color-muted)]">
            {t("panel.columns.goal")}
          </h3>
          <div
            data-component="AtlasGoalNode"
            className="rounded-[var(--radius-lg)] border border-[var(--color-accent)]/60 bg-[var(--color-surface-2)] px-2.5 py-2 text-sm font-semibold text-[var(--color-fg)] [overflow-wrap:anywhere]"
          >
            {goal.title}
            {goal.score !== null ? (
              <span className="ml-2 text-xs font-normal text-[var(--color-muted)]">
                {Math.round(goal.score)}
              </span>
            ) : null}
          </div>
        </div>
        <Column
          title={t("panel.columns.projects")}
          column={filtered.projects}
          ghosts={ghosts.projects}
          filteredRefs={filteredGhostRefs.projects}
        />
        <Column
          title={t("panel.columns.skills")}
          column={filtered.skills}
          ghosts={ghosts.skills}
          filteredRefs={filteredGhostRefs.skills}
        />
        <Column
          title={t("panel.columns.data")}
          column={filtered.data}
          ghosts={ghosts.data}
          filteredRefs={filteredGhostRefs.data}
        />
        {showPlaybooks ? (
          <Column
            title={t("panel.columns.playbooks")}
            column={filtered.playbooks}
            ghosts={ghosts.playbooks}
            filteredRefs={filteredGhostRefs.playbooks}
          />
        ) : null}
      </div>
    </div>
  );
}
