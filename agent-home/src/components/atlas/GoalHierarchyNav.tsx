"use client";

import { useMemo, type ReactNode } from "react";

import { Pill } from "@/components/ui/Pill";
import { useT } from "@/i18n/client";
import type { GoalAtlasPayload, GoalAtlasTreeNode } from "@/types";

import {
  buildTreeRows,
  sidLabel,
  type AtlasSuggestion,
  type TreeRow,
} from "./atlas-model";
import { FlowCanvas } from "./FlowCanvas";
import { buildHierarchyFlowElements } from "./flow-model";

/**
 * Left rail — the GOAL HIERARCHY navigator. `≡ tree | ⬡ graph` toggle (graph
 * mode draws the same emitted hierarchy on the PR4 React Flow canvas),
 * chevron expand/collapse on emitted children, `+N deeper` on subtrees the
 * payload did not emit (they open by re-scoping), a VIEWING marker on the
 * focused goal, amber pending dots, and ghost rows for suggested sub-goals
 * under their parent.
 */

type TreeMode = "tree" | "graph";

function ModeToggle({ mode, onMode }: { mode: TreeMode; onMode: (m: TreeMode) => void }) {
  const t = useT("goalAtlas");
  const btn = (m: TreeMode, glyph: string, label: string) => (
    <button
      key={m}
      type="button"
      role="tab"
      aria-selected={mode === m}
      data-appmcp-hint={
        m === "tree"
          ? "Show the goal hierarchy as a collapsible row list"
          : "Show the goal hierarchy as a node diagram"
      }
      onClick={() => onMode(m)}
      className={`inline-flex min-h-8 items-center gap-1 rounded-[var(--radius-md)] px-2 text-xs font-medium ${
        mode === m
          ? "bg-[var(--color-surface-2)] text-[var(--color-fg)]"
          : "text-[var(--color-muted)] hover:text-[var(--color-fg)]"
      }`}
    >
      <span aria-hidden>{glyph}</span>
      {label}
    </button>
  );
  return (
    <div
      role="tablist"
      aria-label={t("tree.modeLabel")}
      className="inline-flex items-center gap-1 rounded-[var(--radius-lg)] border border-[var(--color-border)] p-0.5"
    >
      {btn("tree", "≡", t("tree.modeTree"))}
      {btn("graph", "⬡", t("tree.modeGraph"))}
    </div>
  );
}

function GoalRow({
  node,
  emittedChildren,
  focused,
  collapsed,
  onToggle,
  onFocus,
}: {
  node: GoalAtlasTreeNode;
  emittedChildren: number;
  focused: boolean;
  collapsed: boolean;
  onToggle: (id: string) => void;
  onFocus: (id: string) => void;
}) {
  const t = useT("goalAtlas");
  // The payload emits a node's whole subtree or none of it, so a collapsed row
  // and a never-emitted one both hide `children_hint` rows behind the ▸.
  const effectiveCollapsed = collapsed || emittedChildren === 0;
  const deeper = effectiveCollapsed ? node.children_hint : node.children_hint - emittedChildren;
  return (
    <li data-component="AtlasTreeRow" data-goal-id={node.id}>
      <div
        className={`flex items-center gap-1.5 rounded-[var(--radius-md)] px-1.5 py-1.5 ${
          focused
            ? "bg-[var(--color-surface-2)] ring-1 ring-teal-400/70"
            : "hover:bg-[var(--color-surface-2)]"
        }`}
        style={{ marginInlineStart: `${node.depth * 14}px` }}
      >
        {node.children_hint > 0 ? (
          <button
            type="button"
            aria-expanded={!effectiveCollapsed}
            title={
              emittedChildren > 0
                ? effectiveCollapsed
                  ? t("tree.expand", { title: node.title })
                  : t("tree.collapse", { title: node.title })
                : t("tree.expand", { title: node.title })
            }
            data-appmcp-hint={
              emittedChildren > 0
                ? effectiveCollapsed
                  ? `Expand ${node.title}'s ${node.children_hint} children`
                  : `Collapse ${node.title}'s children`
                : `Open ${node.title} to reveal its ${node.children_hint} children`
            }
            onClick={() =>
              emittedChildren > 0 ? onToggle(node.id) : onFocus(node.id)
            }
            className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)]"
          >
            {effectiveCollapsed ? "▸" : "▾"}
          </button>
        ) : (
          <span className="inline-block h-6 w-6 shrink-0" aria-hidden />
        )}
        <button
          type="button"
          data-appmcp-hint={`Focus the atlas on ${node.title}`}
          onClick={() => onFocus(node.id)}
          className={`min-w-0 flex-1 truncate text-left text-sm ${
            focused ? "font-semibold text-[var(--color-fg)]" : "text-[var(--color-fg)]"
          }`}
        >
          {node.title}
        </button>
        {deeper > 0 ? (
          <span className="shrink-0 text-[11px] text-[var(--color-muted)]">
            {t("tree.deeper", { count: deeper })}
          </span>
        ) : null}
        {node.pending_n > 0 ? (
          <span
            title={t("tree.pendingTitle", { count: node.pending_n })}
            className="inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-amber-500/15 px-1 text-[10px] font-semibold text-[var(--color-warn-text)]"
          >
            {node.pending_n}
          </span>
        ) : null}
        <span
          className={`shrink-0 rounded-full px-1.5 py-0.5 text-[11px] font-medium ${
            node.score === null
              ? "text-[var(--color-muted)]"
              : node.score >= 66
                ? "bg-emerald-500/15 text-emerald-300"
                : node.score >= 33
                  ? "bg-amber-500/15 text-[var(--color-warn-text)]"
                  : "bg-[var(--color-surface)] text-[var(--color-fg)]"
          }`}
        >
          {node.score === null ? "—" : Math.round(node.score)}
        </span>
        {focused ? (
          <Pill tone="accent">{t("tree.viewing")}</Pill>
        ) : null}
      </div>
    </li>
  );
}

function GhostRow({ row }: { row: Extract<TreeRow, { kind: "ghost" }> }) {
  return (
    <li data-component="AtlasTreeGhost" data-sid={row.suggestion.sid}>
      <div
        className="flex items-center gap-1.5 rounded-[var(--radius-md)] border border-dashed border-violet-400/60 px-1.5 py-1.5 text-violet-300"
        style={{ marginInlineStart: `${row.depth * 14 + 30}px` }}
      >
        <span className="rounded-full bg-violet-500/15 px-2 py-0.5 text-[10px] font-semibold">
          {sidLabel(row.suggestion.sid)}
        </span>
        <span className="min-w-0 flex-1 truncate text-sm">+ {row.suggestion.label}</span>
      </div>
    </li>
  );
}

export function GoalHierarchyNav({
  payload,
  suggestions,
  mode,
  onMode,
  collapsed,
  onToggle,
  onFocus,
  headerAction,
}: {
  payload: GoalAtlasPayload;
  suggestions: AtlasSuggestion[];
  mode: TreeMode;
  onMode: (m: TreeMode) => void;
  collapsed: ReadonlySet<string>;
  onToggle: (id: string) => void;
  onFocus: (id: string) => void;
  /** Trailing control in the card header — the panel's maximize toggle. */
  headerAction?: ReactNode;
}) {
  const t = useT("goalAtlas");
  const rows = buildTreeRows(payload.tree, suggestions, collapsed);
  const graphSpec = useMemo(
    () =>
      buildHierarchyFlowElements({
        tree: payload.tree,
        suggestions,
        collapsed,
        focusedId: payload.goal.id,
      }),
    [payload.tree, payload.goal.id, suggestions, collapsed],
  );
  const path = payload.goal.path.map((p) => p.title).join(" › ");
  return (
    <section
      data-component="GoalHierarchyNav"
      aria-label={t("tree.title")}
      className="flex flex-col gap-2 rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
          {t("tree.title")}
        </h2>
        {headerAction}
        <ModeToggle mode={mode} onMode={onMode} />
      </div>

      {mode === "graph" ? (
        <FlowCanvas
          spec={graphSpec}
          direction="DOWN"
          onGo={onFocus}
          loadingText={t("panel.graphLoading")}
          emptyText={t("tree.empty")}
          className="h-80"
        />
      ) : rows.length === 0 ? (
        <p className="rounded-[var(--radius-lg)] border border-dashed border-[var(--color-border)] p-4 text-sm text-[var(--color-muted)]">
          {t("tree.empty")}
        </p>
      ) : (
        <ul className="flex flex-col gap-0.5">
          {rows.map((row) =>
            row.kind === "ghost" ? (
              <GhostRow key={`ghost-${row.suggestion.sid}`} row={row} />
            ) : (
              <GoalRow
                key={row.node.id}
                node={row.node}
                emittedChildren={row.emittedChildren}
                focused={row.node.id === payload.goal.id}
                collapsed={collapsed.has(row.node.id)}
                onToggle={onToggle}
                onFocus={onFocus}
              />
            ),
          )}
        </ul>
      )}

      <p className="border-t border-[var(--color-border)] pt-2 text-[11px] text-[var(--color-muted)] [overflow-wrap:anywhere]">
        {t("tree.viewingPath")}: {path}
      </p>
    </section>
  );
}
