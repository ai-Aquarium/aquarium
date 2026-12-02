"use client";

import { useMemo } from "react";

import { useT } from "@/i18n/client";
import type { GoalAtlasPayload } from "@/types";

import type { AtlasSuggestion, EdgeDelta, FilteredEdges } from "./atlas-model";
import { FlowCanvas } from "./FlowCanvas";
import { buildFlowElements, type FlowColumn } from "./flow-model";

/**
 * The ATLAS panel's graph slot — the PR4 React Flow + ELK canvas. The v7
 * columns `FOCUSED GOAL → PROJECTS → SKILLS → DATA` (+ PLAYBOOKS when the
 * payload carries them) are mapped to node/edge specs by `buildFlowElements`
 * and laid out by ELK's layered algorithm (partition per column) — nothing is
 * hand-placed.
 *
 * FILTER placeholders render as dashed nodes that keep their slot, suggested
 * suggestions become ghost nodes or `S#` badges on matched nodes, and
 * clicking a ghost emits `onGo(goalId)` — the decision list's GO ▸ contract.
 */
export function CorrelationGraph({
  goal,
  edges,
  filtered,
  suggestions,
  suggestedOn,
  delta,
  onGo,
}: {
  goal: GoalAtlasPayload["goal"];
  /** Raw payload edges — agent edges feed the chips on resource nodes. */
  edges: GoalAtlasPayload["edges"];
  filtered: FilteredEdges;
  /** Pending edge suggestions — ghost nodes or `S#` badges under their column. */
  suggestions: AtlasSuggestion[];
  suggestedOn: boolean;
  /** PR7 ⇄ compare overlay — baseline→live edge delta annotations. */
  delta?: EdgeDelta | null;
  /** Re-scope the atlas to a goal id (suggestion ghosts carry `attach_goal_id`). */
  onGo?: (goalId: string) => void;
}) {
  const t = useT("goalAtlas");
  const spec = useMemo(
    () =>
      buildFlowElements({ goal, edges, filtered, suggestions, suggestedOn, delta }),
    [goal, edges, filtered, suggestions, suggestedOn, delta],
  );
  const captions = useMemo<Partial<Record<FlowColumn, string>>>(
    () => ({
      goal: t("panel.columns.goal"),
      projects: t("panel.columns.projects"),
      skills: t("panel.columns.skills"),
      data: t("panel.columns.data"),
      playbooks: t("panel.columns.playbooks"),
    }),
    [t],
  );
  return (
    <div data-component="CorrelationGraph" className="flex flex-col gap-2">
      <FlowCanvas
        spec={spec}
        direction="RIGHT"
        captions={captions}
        onGo={onGo}
        loadingText={t("panel.graphLoading")}
        emptyText={t("panel.graphEmpty")}
        className="h-[26rem]"
      />
    </div>
  );
}
