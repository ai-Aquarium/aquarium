"use client";

import { useRouter } from "next/navigation";
import { useCallback, useMemo, useState } from "react";

import { useAction } from "@/lib/use-action";
import { useT } from "@/i18n/client";

import type {
  GoalAtlasPayload,
  GoalAtlasTreeNode,
  GoalAtlasVersionDetail,
} from "@/types";

import { AtlasHero } from "./AtlasHero";
import {
  atlasUrl,
  DEFAULT_ATLAS_FILTERS,
  diffEdgeSets,
  flattenAtlasEdges,
  suggestionsOf,
  versionsOf,
  type AtlasFilters,
  type EdgeDelta,
  type FilterKind,
} from "./atlas-model";
import { AtlasPanel } from "./AtlasPanel";
import { MaximizeButton } from "./MaximizeButton";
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
 *
 * PR7 modes: `view` fetches `GET …/atlas/versions/{v}` and swaps the canvas
 * to that snapshot read-only (the decision list is suppressed — history
 * takes no decisions); `⇄` overlays the baseline→live edge delta on the
 * current canvas. Both are mutually exclusive, local view state.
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
  const t = useT("goalAtlas");
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const [filters, setFilters] = useState<AtlasFilters>(DEFAULT_ATLAS_FILTERS);
  const [treeMode, setTreeMode] = useState<"tree" | "graph">("tree");
  const [viewVersion, setViewVersion] = useState<GoalAtlasVersionDetail | null>(
    null,
  );
  const [compare, setCompare] = useState<{
    base: number;
    delta: EdgeDelta;
  } | null>(null);
  // One column may take the whole grid row — the others hide until restore.
  const [maximized, setMaximized] = useState<"nav" | "panel" | "rails" | null>(
    null,
  );
  const toggleMaximize = useCallback(
    (col: "nav" | "panel" | "rails") =>
      setMaximized((m) => (m === col ? null : col)),
    [],
  );

  const suggestions = useMemo(() => suggestionsOf(payload), [payload]);
  const versions = useMemo(() => versionsOf(payload), [payload]);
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

  const fetchVersion = useCallback(
    async (v: number): Promise<GoalAtlasVersionDetail> => {
      const res = await fetch(
        `/api/goals/${encodeURIComponent(payload.goal.id)}/atlas/versions/${v}`,
      );
      if (!res.ok) {
        const body: { detail?: unknown } = await res.json().catch(() => ({}));
        throw new Error(
          typeof body?.detail === "string" ? body.detail : `HTTP ${res.status}`,
        );
      }
      return (await res.json()) as GoalAtlasVersionDetail;
    },
    [payload.goal.id],
  );

  // view: snapshot rendered read-only; compare: delta overlaid on live.
  const handleViewVersion = useCallback(
    async (v: number | null) => {
      if (v === null) {
        setViewVersion(null);
        return;
      }
      const detail = await fetchVersion(v);
      setViewVersion(detail);
      setCompare(null);
    },
    [fetchVersion],
  );

  // Rail ⇄ vN — "what changed since vN" on the live canvas: the stored
  // snapshot diffs against the payload's live edges client-side.
  const handleCompareVersion = useCallback(
    async (v: number) => {
      if (compare?.base === v) {
        setCompare(null);
        return;
      }
      const detail = await fetchVersion(v);
      setCompare({
        base: v,
        delta: diffEdgeSets(
          flattenAtlasEdges(detail.snapshot.edges),
          flattenAtlasEdges(payload.edges),
        ),
      });
      setViewVersion(null);
    },
    [compare?.base, fetchVersion, payload.edges],
  );

  // Toolbar ⇄ — the latest version's own stepwise delta (v_latest vs its
  // predecessor), straight from `delta_json`.
  const handleToggleCompare = useCallback(async () => {
    if (compare) {
      setCompare(null);
      return;
    }
    const latest = versions[0];
    if (!latest) return;
    const detail = await fetchVersion(latest.version);
    setCompare({ base: latest.version, delta: detail.delta });
    setViewVersion(null);
  }, [compare, versions, fetchVersion]);

  const restoreVersion = useAction(async (v: number) => {
    const res = await fetch(
      `/api/goals/${encodeURIComponent(payload.goal.id)}/atlas/versions/${v}/restore`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: "{}",
      },
    );
    if (!res.ok) {
      const body: { detail?: unknown } = await res.json().catch(() => ({}));
      throw new Error(
        typeof body?.detail === "string" ? body.detail : `HTTP ${res.status}`,
      );
    }
    // A new "current" exists — refetch the payload so the rail re-numbers.
    setViewVersion(null);
    setCompare(null);
    router.refresh();
  });

  return (
    <div data-component="GoalAtlas" className="flex flex-col gap-4 pb-24 lg:pb-8">
      <AtlasHero payload={payload} suggestions={suggestions} />
      <div
        className={`grid grid-cols-1 items-start gap-4 ${
          maximized
            ? "xl:grid-cols-1"
            : "xl:grid-cols-[17rem_minmax(0,1fr)_18rem]"
        }`}
      >
        <div className={maximized && maximized !== "nav" ? "hidden" : undefined}>
          <GoalHierarchyNav
            payload={payload}
            suggestions={suggestions}
            mode={treeMode}
            onMode={setTreeMode}
            collapsed={collapsed}
            onToggle={toggleCollapse}
            onFocus={focus}
            headerAction={
              <MaximizeButton
                maximized={maximized === "nav"}
                onToggle={() => toggleMaximize("nav")}
                hint={t("tree.title")}
              />
            }
          />
        </div>
        <div
          className={`flex min-w-0 flex-col gap-4 ${
            maximized && maximized !== "panel" ? "hidden" : ""
          }`}
        >
          <AtlasPanel
            payload={payload}
            agent={agent}
            filters={filters}
            onToggleFilter={toggleFilter}
            suggestions={suggestions}
            onFocus={focus}
            onAgent={setAgent}
            view={viewVersion}
            compare={compare}
            onViewVersion={handleViewVersion}
            onToggleCompare={handleToggleCompare}
            headerAction={
              <MaximizeButton
                maximized={maximized === "panel"}
                onToggle={() => toggleMaximize("panel")}
                hint={t("panel.title")}
              />
            }
          />
          {/* A recorded snapshot takes no decisions — hidden while viewing. */}
          {viewVersion === null ? (
            <DecisionList
              goalId={payload.goal.id}
              suggestions={suggestions}
              treeById={treeById}
              onGo={focus}
            />
          ) : null}
        </div>
        <div className={maximized && maximized !== "rails" ? "hidden" : undefined}>
          <AtlasRails
            payload={payload}
            suggestions={suggestions}
            treeById={treeById}
            onGo={focus}
            viewing={viewVersion?.version ?? null}
            comparing={compare?.base ?? null}
            onView={handleViewVersion}
            onCompare={handleCompareVersion}
            onRestore={restoreVersion.run}
            restoring={restoreVersion.pending}
            headerAction={
              <MaximizeButton
                maximized={maximized === "rails"}
                onToggle={() => toggleMaximize("rails")}
                hint={t("rails.jump")}
              />
            }
          />
        </div>
      </div>
    </div>
  );
}
