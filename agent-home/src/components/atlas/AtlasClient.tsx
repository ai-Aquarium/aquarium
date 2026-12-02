"use client";

import { useRouter } from "next/navigation";
import { useCallback, useMemo, useState } from "react";

import type { GoalAtlasPayload, GoalAtlasTreeNode } from "@/types";

import { AtlasHero } from "./AtlasHero";
import {
  atlasUrl,
  DEFAULT_ATLAS_FILTERS,
  suggestionsOf,
  type AtlasFilters,
  type FilterKind,
} from "./atlas-model";
import { AtlasPanel } from "./AtlasPanel";
import { AtlasRails } from "./AtlasRails";
import { DecisionList } from "./DecisionList";
import { GoalHierarchyNav } from "./GoalHierarchyNav";

/**
 * The Goal Atlas page shell (v7 — one goal at a time): hero strip, the
 * GOAL HIERARCHY navigator, the centre ATLAS panel, NEEDS YOUR DECISION,
 * and the right rails. Re-scoping navigates to that goal's own atlas URL
 * (`router.replace`, so tree browsing doesn't stack history entries; the
 * server re-fetches the payload). The `?agent=` scope survives re-scopes.
 *
 * Expand/collapse is local: the API emits the parent chain expanded, and
 * collapsing a row hides its emitted descendants. A node whose children
 * were never emitted (`+N deeper`) opens by focusing it — the refetch
 * returns its own expanded subtree.
 */
export function AtlasClient({
  payload,
  agent = null,
}: {
  payload: GoalAtlasPayload;
  /** The `?agent=` scope, or null for all agents. */
  agent?: string | null;
}) {
  const router = useRouter();
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const [filters, setFilters] = useState<AtlasFilters>(DEFAULT_ATLAS_FILTERS);
  const [treeMode, setTreeMode] = useState<"tree" | "graph">("tree");

  const suggestions = useMemo(() => suggestionsOf(payload), [payload]);
  const treeById = useMemo(
    () => new Map<string, GoalAtlasTreeNode>(payload.tree.map((n) => [n.id, n])),
    [payload],
  );

  const focus = useCallback(
    (goalId: string) => router.replace(atlasUrl(goalId, agent)),
    [router, agent],
  );
  const setAgent = useCallback(
    (profile: string | null) => router.replace(atlasUrl(payload.goal.id, profile)),
    [router, payload.goal.id],
  );
  const toggleCollapse = useCallback((id: string) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);
  const toggleFilter = useCallback((kind: FilterKind) => {
    setFilters((prev) => ({ ...prev, [kind]: !prev[kind] }));
  }, []);

  return (
    <div data-component="GoalAtlas" className="flex flex-col gap-4 pb-24 lg:pb-8">
      <AtlasHero payload={payload} suggestions={suggestions} />
      <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[17rem_minmax(0,1fr)_18rem]">
        <GoalHierarchyNav
          payload={payload}
          suggestions={suggestions}
          mode={treeMode}
          onMode={setTreeMode}
          collapsed={collapsed}
          onToggle={toggleCollapse}
          onFocus={focus}
        />
        <div className="flex min-w-0 flex-col gap-4">
          <AtlasPanel
            payload={payload}
            agent={agent}
            filters={filters}
            onToggleFilter={toggleFilter}
            suggestions={suggestions}
            onFocus={focus}
            onAgent={setAgent}
          />
          <DecisionList
            goalId={payload.goal.id}
            suggestions={suggestions}
            treeById={treeById}
            onGo={focus}
          />
        </div>
        <AtlasRails payload={payload} suggestions={suggestions} treeById={treeById} onGo={focus} />
      </div>
    </div>
  );
}
