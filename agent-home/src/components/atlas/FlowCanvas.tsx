"use client";

/**
 * The shared React Flow canvas behind PR4 — the ATLAS correlation graph and
 * the GOAL HIERARCHY navigator's ⬡ graph mode. Positions come from ELK's
 * layered algorithm (`partitioning.activate` pins each node to its column /
 * depth; nodes are never hand-placed — column captions are derived labels
 * stamped at each column's bounding box after layout).
 */
import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from "react";

import {
  Background,
  Handle,
  Panel,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { ElkNode } from "elkjs/lib/elk.bundled.js";

import { useT } from "@/i18n/client";

import {
  type FlowColumn,
  type FlowDirection,
  type FlowEdgeSpec,
  type FlowEdgeVariant,
  type FlowNodeData,
  type FlowNodeSpec,
  type FlowSpec,
} from "./flow-model";

type AtlasRFNode = Node<FlowNodeData>;

// ── ELK layout ──────────────────────────────────────────────────────────────

// elkjs' bundled build is ~4 MB — lazy `import()` keeps it out of the route's
// initial chunk; the constructor is cached so repeated layouts reuse it.
let elkInstance: Promise<{
  layout: (g: ElkNode) => Promise<ElkNode>;
}> | null = null;

function elk() {
  elkInstance ??= import("elkjs/lib/elk.bundled.js").then((m) => new m.default());
  return elkInstance;
}

const ELK_OPTIONS: Record<string, string> = {
  "elk.algorithm": "layered",
  "elk.partitioning.activate": "true",
  "elk.layered.spacing.nodeNodeBetweenLayers": "72",
  "elk.spacing.nodeNode": "16",
  "elk.layered.spacing.edgeNodeBetweenLayers": "24",
  "elk.spacing.componentSpacing": "40",
  "elk.padding": "[top=48,left=24,bottom=24,right=24]",
  "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
  "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
};

/** ELK's layered pass on the spec — `columnIndex` pins each node's partition. */
async function elkLayout(
  nodes: FlowNodeSpec[],
  edges: FlowEdgeSpec[],
  direction: FlowDirection,
): Promise<Map<string, { x: number; y: number }>> {
  const engine = await elk();
  const graph: ElkNode = {
    id: "atlas-flow",
    layoutOptions: { ...ELK_OPTIONS, "elk.direction": direction },
    children: nodes.map((n) => ({
      id: n.id,
      width: n.width,
      height: n.height,
      layoutOptions: { "elk.partitioning.partition": String(n.columnIndex) },
    })),
    edges: edges.map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] })),
  };
  const laid = await engine.layout(graph);
  const out = new Map<string, { x: number; y: number }>();
  for (const child of laid.children ?? []) {
    out.set(child.id, { x: child.x ?? 0, y: child.y ?? 0 });
  }
  return out;
}

/** Last-resort fallback if ELK throws — a plain column grid (never silent). */
function gridFallback(
  nodes: FlowNodeSpec[],
): Map<string, { x: number; y: number }> {
  const out = new Map<string, { x: number; y: number }>();
  const rows = new Map<number, number>();
  for (const n of nodes) {
    const row = rows.get(n.columnIndex) ?? 0;
    rows.set(n.columnIndex, row + 1);
    out.set(n.id, { x: n.columnIndex * 260, y: row * (n.height + 16) });
  }
  return out;
}

// ── Node components ─────────────────────────────────────────────────────────

/** Deterministic chip colour per agent profile. */
const AGENT_PALETTE = [
  "#2dd4bf", "#8b5cf6", "#f5a524", "#38bdf8",
  "#f472b6", "#a3e635", "#fb7185", "#fbbf24",
];

function agentColor(profile: string): string {
  let hash = 0;
  for (let i = 0; i < profile.length; i += 1) {
    hash = (hash * 31 + profile.charCodeAt(i)) | 0;
  }
  return AGENT_PALETTE[Math.abs(hash) % AGENT_PALETTE.length];
}

function Handles({ dir }: { dir?: FlowDirection }) {
  const target = dir === "DOWN" ? Position.Top : Position.Left;
  const source = dir === "DOWN" ? Position.Bottom : Position.Right;
  return (
    <>
      <Handle type="target" position={target} className="!h-1.5 !w-1.5 opacity-0" />
      <Handle type="source" position={source} className="!h-1.5 !w-1.5 opacity-0" />
    </>
  );
}

function AgentChips({ agents }: { agents: string[] }) {
  if (!agents.length) return null;
  return (
    <span className="mt-0.5 flex flex-wrap items-center gap-1">
      {agents.map((profile) => (
        <span
          key={profile}
          title={profile}
          data-component="AtlasAgentChip"
          data-profile={profile}
          className="inline-flex h-4 w-4 items-center justify-center rounded-full text-[9px] font-bold text-[#10131a]"
          style={{ backgroundColor: agentColor(profile) }}
        >
          {profile.slice(0, 1).toUpperCase()}
        </span>
      ))}
    </span>
  );
}

function SidBadges({ sids }: { sids: string[] }) {
  if (!sids.length) return null;
  return (
    <>
      {sids.map((sid) => (
        <span
          key={sid}
          data-component="AtlasSidBadge"
          className="rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-[var(--color-warn-text)]"
        >
          {sid}
        </span>
      ))}
    </>
  );
}

/** Clickable wrapper — same contract as the decision list's GO ▸ button. */
function MaybeFocus({
  data,
  hint,
  children,
}: {
  data: FlowNodeData;
  hint: string;
  children: ReactNode;
}) {
  if (!data.goTo) return <>{children}</>;
  const goTo = data.goTo;
  return (
    <button
      type="button"
      data-appmcp-hint={hint}
      onClick={() => data.onGo?.(goTo)}
      className="block w-full min-w-0 cursor-pointer text-left"
    >
      {children}
    </button>
  );
}

/** `goalNode` — the focused goal's card, and (compact) hierarchy tree nodes. */
function GoalNode({ data }: NodeProps<AtlasRFNode>) {
  const t = useT("goalAtlas");
  // The correlation graph's focused-goal card (accent border, inert) vs. the
  // hierarchy's tree nodes (plain border, teal ring + VIEWING on the focus).
  const isAtlasGoal = data.deeper === undefined && data.pendingN === undefined;
  return (
    <div
      data-component="AtlasGoalNode"
      data-focused={data.focused === true || undefined}
      className={`rounded-[var(--radius-lg)] border px-2.5 py-2 text-sm ${
        data.focused
          ? "border-teal-400/70 bg-[var(--color-surface-2)] ring-1 ring-teal-400/40"
          : isAtlasGoal
            ? "border-[var(--color-accent)]/60 bg-[var(--color-surface-2)]"
            : "border-[var(--color-border)] bg-[var(--color-surface-2)]"
      }`}
    >
      <Handles dir={data.dir} />
      <MaybeFocus data={data} hint={`Re-scope the atlas to goal ${data.label}`}>
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="min-w-0 flex-1 truncate font-semibold text-[var(--color-fg)] [overflow-wrap:anywhere]">
            {data.label}
          </span>
          {data.pendingN ? (
            <span
              title={t("tree.pendingTitle", { count: data.pendingN })}
              className="inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-amber-500/15 px-1 text-[10px] font-semibold text-[var(--color-warn-text)]"
            >
              {data.pendingN}
            </span>
          ) : null}
          {data.score !== null && data.score !== undefined ? (
            <span className="shrink-0 text-xs font-normal text-[var(--color-muted)]">
              {Math.round(data.score)}
            </span>
          ) : null}
        </span>
        <span className="mt-0.5 flex items-center gap-2 text-[10px] text-[var(--color-muted)]">
          {data.focused ? <span>{t("tree.viewing")}</span> : null}
          {data.deeper ? <span>{t("tree.deeper", { count: data.deeper })}</span> : null}
        </span>
      </MaybeFocus>
    </div>
  );
}

/** `resourceNode` — project/skill/data/playbook card with agent chips. */
function ResourceNode({ data }: NodeProps<AtlasRFNode>) {
  const t = useT("goalAtlas");
  const removed = data.delta === "removed";
  return (
    <div
      data-component="AtlasResourceNode"
      data-ref={data.label}
      data-kind={data.resourceKind}
      data-source={data.suggested ? "suggested" : "observed"}
      data-delta={data.delta}
      className={`flex flex-col gap-0.5 rounded-[var(--radius-lg)] border px-2.5 py-2 text-sm ${
        removed
          ? "border-dashed border-red-400/50 bg-[var(--color-surface-2)]/50 text-[var(--color-muted)] opacity-60"
          : data.suggested
            ? "border-dashed border-amber-400/60 bg-[var(--color-surface-2)] text-[var(--color-warn-text)]"
            : data.locked
              ? "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-muted)]"
              : data.delta === "added"
                ? "border-emerald-400/70 bg-[var(--color-surface-2)] text-[var(--color-fg)]"
                : "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-fg)]"
      }`}
    >
      <Handles dir={data.dir} />
      <span className="flex min-w-0 items-center gap-1.5">
        <span
          className={`min-w-0 flex-1 truncate font-medium [overflow-wrap:anywhere] ${
            removed ? "line-through" : ""
          }`}
        >
          {data.label}
        </span>
        <SidBadges sids={data.sids} />
        {data.delta === "added" ? (
          <span
            data-component="AtlasDeltaTag"
            className="shrink-0 rounded-full bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-300"
          >
            {t("panel.deltaNew")}
          </span>
        ) : data.delta === "removed" ? (
          <span
            data-component="AtlasDeltaTag"
            className="shrink-0 rounded-full bg-red-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-red-300"
          >
            {t("panel.deltaRemoved")}
          </span>
        ) : data.delta === "changed" ? (
          <span
            data-component="AtlasDeltaTag"
            title={(data.deltaFields ?? []).join(", ")}
            className="shrink-0 rounded-full bg-sky-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-sky-300"
          >
            {t("panel.deltaChanged", {
              fields: (data.deltaFields ?? []).join(", "),
            })}
          </span>
        ) : data.newInVersion !== null ? (
          <span className="shrink-0 rounded-full bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-300">
            {t("panel.newInVersion", { version: data.newInVersion })}
          </span>
        ) : null}
      </span>
      <span className="flex flex-wrap items-center gap-x-2 text-[11px] text-[var(--color-muted)]">
        {data.runCount ? <span>{t("panel.runs", { count: data.runCount })}</span> : null}
        {data.locked ? <span>{t("panel.lockedTag")}</span> : null}
        {data.suggested ? <span>{t("panel.suggestedTag")}</span> : null}
        {removed ? <span>{t("panel.removedTag")}</span> : null}
      </span>
      <AgentChips agents={data.agents} />
    </div>
  );
}

/** `suggestedNode` — a pending edge suggestion with no matching edge yet. */
function SuggestedNode({ data }: NodeProps<AtlasRFNode>) {
  const t = useT("goalAtlas");
  return (
    <div
      data-component="AtlasGhostEdge"
      data-sid={data.sid}
      className="rounded-[var(--radius-lg)] border border-dashed border-amber-400/60 bg-[var(--color-surface-2)]/60 px-2.5 py-2 text-sm text-[var(--color-warn-text)]"
    >
      <Handles dir={data.dir} />
      <MaybeFocus data={data} hint={`Re-scope the atlas to where ${data.sids[0] ?? data.label} attaches`}>
        <span className="flex min-w-0 items-center gap-2">
          <SidBadges sids={data.sids} />
          <span className="min-w-0 flex-1 truncate font-medium [overflow-wrap:anywhere]">
            {data.label}
          </span>
        </span>
        <span className="text-[11px] text-[var(--color-muted)]">{t("panel.suggestedTag")}</span>
      </MaybeFocus>
    </div>
  );
}

/** `placeholderNode` — a filtered-out row that keeps its slot on the canvas. */
function PlaceholderNode({ data }: NodeProps<AtlasRFNode>) {
  const t = useT("goalAtlas");
  return (
    <div
      data-component="AtlasFilteredNode"
      className="flex items-center rounded-[var(--radius-lg)] border border-dashed border-[var(--color-border)] px-2.5 py-2 text-xs text-[var(--color-muted)]"
    >
      <Handles dir={data.dir} />
      <span className="min-w-0 truncate [overflow-wrap:anywhere]">
        {t("panel.filteredOut", { ref: data.label })}
      </span>
    </div>
  );
}

/** `columnCaption` — a column heading stamped after ELK places the column. */
function ColumnCaptionNode({ data }: NodeProps<AtlasRFNode>) {
  return (
    <div
      data-component="AtlasColumnCaption"
      className="pointer-events-none text-[11px] font-semibold uppercase tracking-wide text-[var(--color-muted)]"
    >
      {data.label}
    </div>
  );
}

const nodeTypes = {
  goalNode: GoalNode,
  resourceNode: ResourceNode,
  suggestedNode: SuggestedNode,
  placeholderNode: PlaceholderNode,
  columnCaption: ColumnCaptionNode,
};

// ── Edge styling ────────────────────────────────────────────────────────────

const EDGE_STYLE: Record<FlowEdgeVariant, CSSProperties> = {
  observed: { stroke: "#2dd4bf", strokeWidth: 1.5 },
  suggested: { stroke: "var(--color-warn)", strokeWidth: 1.5, strokeDasharray: "6 4" },
  attach: { stroke: "var(--color-warn)", strokeWidth: 1.25, strokeDasharray: "4 4" },
  filtered: { stroke: "var(--color-border)", strokeWidth: 1, strokeDasharray: "3 5" },
  added: { stroke: "#34d399", strokeWidth: 1.75 },
  removed: { stroke: "#f87171", strokeWidth: 1, strokeDasharray: "3 5", opacity: 0.6 },
};

function toFlowEdges(edges: FlowEdgeSpec[]): Edge[] {
  return edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    label: e.label,
    animated: false,
    selectable: false,
    style: EDGE_STYLE[e.variant],
    labelStyle: { fontSize: 10, fontWeight: 700, fill: "var(--color-warn-text)" },
    labelBgStyle: { fill: "var(--color-surface)", fillOpacity: 0.9 },
    labelBgPadding: [4, 2] as [number, number],
    labelBgBorderRadius: 3,
  }));
}

// ── Canvas ──────────────────────────────────────────────────────────────────

/**
 * One React Flow surface: runs ELK on the spec, stamps column captions, then
 * mounts the graph (`fitView` + pan/zoom; nodes are not draggable — the
 * layout owns position). `onGo` is the decision list's GO ▸ contract — a
 * suggested node or tree node emits the goal id to re-scope to.
 */
export function FlowCanvas({
  spec,
  direction,
  captions,
  onGo,
  emptyText,
  loadingText,
  className,
}: {
  spec: FlowSpec;
  direction: FlowDirection;
  /** Column heading text — stamped over each column that has ≥1 node. */
  captions?: Partial<Record<FlowColumn, string>>;
  onGo?: (goalId: string) => void;
  emptyText?: string;
  loadingText: string;
  className?: string;
}) {
  const [positions, setPositions] = useState<Map<string, { x: number; y: number }> | null>(null);

  // The layout signature — ELK only re-runs when node/edge/column topology
  // changes, not on unrelated rerenders.
  const layoutKey = useMemo(
    () =>
      JSON.stringify([
        direction,
        spec.nodes.map((n) => [n.id, n.columnIndex, n.width, n.height]),
        spec.edges.map((e) => [e.id, e.source, e.target]),
      ]),
    [spec, direction],
  );

  useEffect(() => {
    let alive = true;
    elkLayout(spec.nodes, spec.edges, direction)
      .catch(() => gridFallback(spec.nodes))
      .then((map) => {
        if (alive) setPositions(map);
      });
    return () => {
      alive = false;
    };
    // `spec`/`direction` are captured by layoutKey — the serialized signature
    // is the real dependency.
  }, [layoutKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const rfNodes = useMemo<AtlasRFNode[]>(() => {
    if (!positions) return [];
    const targetPos = direction === "DOWN" ? Position.Top : Position.Left;
    const sourcePos = direction === "DOWN" ? Position.Bottom : Position.Right;
    const out: AtlasRFNode[] = spec.nodes.map((n) => ({
      id: n.id,
      type: n.type,
      position: positions.get(n.id) ?? { x: 0, y: 0 },
      data: { ...n.data, onGo, dir: direction },
      style: { width: n.width },
      // ELK already knows each node's box — pre-measure so the node paints
      // without waiting on ResizeObserver (jsdom never fires it in tests).
      measured: { width: n.width, height: n.height },
      targetPosition: targetPos,
      sourcePosition: sourcePos,
      draggable: false,
      selectable: false,
      connectable: false,
    }));
    if (captions) {
      const boxes = new Map<number, { column: FlowColumn; minX: number; minY: number }>();
      for (const n of spec.nodes) {
        const p = positions.get(n.id);
        if (!p) continue;
        const box = boxes.get(n.columnIndex);
        boxes.set(n.columnIndex, {
          column: n.column,
          minX: Math.min(box?.minX ?? p.x, p.x),
          minY: Math.min(box?.minY ?? p.y, p.y),
        });
      }
      for (const [colIdx, box] of boxes) {
        const title = captions[box.column];
        if (!title) continue;
        out.push({
          id: `cap:${colIdx}`,
          type: "columnCaption",
          position: { x: box.minX, y: Math.max(4, box.minY - 30) },
          data: {
            kind: "caption",
            column: box.column,
            label: title,
            sids: [],
            agents: [],
            suggested: false,
            locked: false,
            newInVersion: null,
            goTo: null,
          },
          draggable: false,
          selectable: false,
          connectable: false,
        });
      }
    }
    return out;
  }, [positions, spec, captions, direction, onGo]);

  const rfEdges = useMemo(() => toFlowEdges(spec.edges), [spec]);

  return (
    <div
      data-component="AtlasFlowCanvas"
      className={`relative w-full overflow-hidden rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] ${className ?? "h-96"}`}
    >
      {positions === null ? (
        <div className="flex h-full items-center justify-center text-xs text-[var(--color-muted)]">
          {loadingText}
        </div>
      ) : (
        // Remount per layout so `fitView` reframes the new graph.
        <ReactFlow
          key={layoutKey}
          nodes={rfNodes}
          edges={rfEdges}
          nodeTypes={nodeTypes}
          fitView
          fitViewOptions={{ padding: 0.12, maxZoom: 1.25 }}
          panOnDrag
          zoomOnScroll
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          colorMode="dark"
          minZoom={0.05}
        >
          <Background gap={24} size={1} color="var(--color-border)" />
          {spec.nodes.length <= 1 && emptyText ? (
            <Panel position="bottom-left" className="!m-2 text-[11px] text-[var(--color-muted)]">
              {emptyText}
            </Panel>
          ) : null}
        </ReactFlow>
      )}
    </div>
  );
}
