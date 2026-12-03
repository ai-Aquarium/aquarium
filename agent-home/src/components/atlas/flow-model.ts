/**
 * Pure mapping from atlas payload slices to React Flow node/edge specs
 * (plans/2026-12-02-goal-atlas-impl.md, PR4). No DOM, no React — the spec is
 * what `FlowCanvas` feeds ELK + `@xyflow/react`, so the correlation-graph and
 * hierarchy-graph geometry is vitest-able without rendering.
 */
import type { GoalAtlasEdge, GoalAtlasPayload, GoalAtlasTreeNode } from "@/types";

import {
  buildTreeRows,
  isLockedEdge,
  isSuggestedEdge,
  sidLabel,
  type AtlasSuggestion,
  type EdgeDelta,
  type FilteredEdges,
} from "./atlas-model";

// ── Spec shapes ─────────────────────────────────────────────────────────────

/** The five v7 columns, left→right (`goal` first). */
export type FlowColumn = "goal" | "projects" | "skills" | "data" | "playbooks";

/** The columns that carry resource edges (everything after `goal`). */
export type ResourceColumn = Exclude<FlowColumn, "goal">;

/** React Flow `node.type` keys — the canvas's `nodeTypes` map. */
export type FlowNodeType =
  | "goalNode"
  | "resourceNode"
  | "suggestedNode"
  | "placeholderNode"
  | "columnCaption";

export type FlowEdgeVariant =
  | "observed"
  | "suggested"
  | "filtered"
  | "attach"
  | "added"
  | "removed";

export type FlowDirection = "RIGHT" | "DOWN";

export interface FlowNodeData extends Record<string, unknown> {
  kind: "goal" | "resource" | "suggested" | "placeholder" | "caption";
  column: FlowColumn;
  /** Primary label — the edge `ref`, goal title or suggestion label. */
  label: string;
  /** Edge kind for resource nodes (drives the icon/accent word). */
  resourceKind?: GoalAtlasEdge["kind"];
  runCount?: number;
  /** S# badge labels matched to this node (via `attach_ref`/`ref`). */
  sids: string[];
  /** The raw suggestion sid on ghost nodes (`data-sid`). */
  sid?: string;
  /** Agent profile names → colored initial chips. */
  agents: string[];
  /** `edge_source === "suggested"` → dashed-amber variant. */
  suggested: boolean;
  locked: boolean;
  /** PR7 flag — renders the `NEW in vN` tag when the evidence carries it. */
  newInVersion: number | null;
  /** PR7 compare overlay: `added` → NEW tag, `removed` → strike-through
   * ghost, `changed` → Δ tag listing `deltaFields`. */
  delta?: "added" | "removed" | "changed";
  deltaFields?: string[];
  /** Click target — the goal to re-scope to (null = inert node). */
  goTo: string | null;
  /** Hierarchy mode: this node is the focused goal (VIEWING marker). */
  focused?: boolean;
  /** Hierarchy mode: pending-suggestion count dot. */
  pendingN?: number;
  /** Hierarchy mode: un-emitted children behind the `+N deeper` chip. */
  deeper?: number;
  score?: number | null;
  /** Injected by the canvas: emit the click target (same contract as GO ▸). */
  onGo?: (goalId: string) => void;
  /** Injected by the canvas: layout direction → handle positions. */
  dir?: FlowDirection;
}

/** A node before ELK places it: identity + size + payload. */
export interface FlowNodeSpec {
  id: string;
  type: FlowNodeType;
  /** Column/ELK partition index — the layout never hand-places nodes. */
  columnIndex: number;
  column: FlowColumn;
  width: number;
  height: number;
  data: FlowNodeData;
}

export interface FlowEdgeSpec {
  id: string;
  source: string;
  target: string;
  variant: FlowEdgeVariant;
  /** `S#` label on suggested edges matched to a suggestion row. */
  label?: string;
}

export interface FlowSpec {
  nodes: FlowNodeSpec[];
  edges: FlowEdgeSpec[];
}

// ── Sizes (ELK needs a declared box per node; content is designed to fit) ───

const SIZE = {
  goal: { width: 240, height: 92 },
  resource: { width: 200, height: 84 },
  suggested: { width: 200, height: 72 },
  placeholder: { width: 200, height: 40 },
  treeGoal: { width: 190, height: 60 },
} as const;

const COLUMN_INDEX: Record<FlowColumn, number> = {
  goal: 0,
  projects: 1,
  skills: 2,
  data: 3,
  playbooks: 4,
};

const RESOURCE_COLUMNS: ResourceColumn[] = ["projects", "skills", "data", "playbooks"];

// ── Agent chips ─────────────────────────────────────────────────────────────

/**
 * project slug → the agents that worked it, from the `agent` edges'
 * `evidence.projects` reverse map (skill edges carry `evidence.profiles`
 * directly; data/playbook edges point back at a `project_slug`).
 */
export function agentMapFromEdges(agentEdges: GoalAtlasEdge[]): Map<string, Set<string>> {
  const map = new Map<string, Set<string>>();
  for (const edge of agentEdges) {
    const projects = edge.evidence.projects;
    if (!Array.isArray(projects)) continue;
    for (const slug of projects) {
      if (typeof slug !== "string" || !slug) continue;
      const set = map.get(slug) ?? new Set<string>();
      set.add(edge.ref);
      map.set(slug, set);
    }
  }
  return map;
}

/** The agent-chip profile names for one resource edge. */
export function chipsForEdge(
  edge: GoalAtlasEdge,
  agentMap: Map<string, Set<string>>,
): string[] {
  const out = new Set<string>();
  const profiles = edge.evidence.profiles;
  if (Array.isArray(profiles)) {
    for (const p of profiles) if (typeof p === "string" && p) out.add(p);
  }
  for (const agent of agentMap.get(edge.ref) ?? []) out.add(agent);
  const slug = edge.evidence.project_slug;
  if (typeof slug === "string") {
    for (const agent of agentMap.get(slug) ?? []) out.add(agent);
  }
  return [...out].sort();
}

// ── Suggestion → column/badge matching ──────────────────────────────────────

/** Which column a suggestion attaches under (same map as PR3's ghosts). */
const SUGGESTION_COLUMN: Record<string, ResourceColumn> = {
  link_project: "projects",
  bind_playbook: "playbooks",
  adopt_input: "data",
};

/**
 * The column a suggestion attaches in — its declared type first, else the
 * column whose edges contain `attach_ref`. Structural suggestions
 * (`new_sub_goal`, `new_metric`) and `assign_agent` have no column — they
 * live in the tree / rails only.
 */
export function suggestionColumn(
  s: AtlasSuggestion,
  edges: GoalAtlasPayload["edges"],
): ResourceColumn | null {
  const direct = SUGGESTION_COLUMN[s.type];
  if (direct) return direct;
  if (s.attach_ref) {
    for (const column of RESOURCE_COLUMNS) {
      const list =
        column === "playbooks" ? (edges.playbooks ?? []) : edges[column];
      if (list.some((e) => e.ref === s.attach_ref)) return column;
    }
  }
  return null;
}

// ── Correlation graph spec ──────────────────────────────────────────────────

/**
 * The v7 correlation graph: `FOCUSED GOAL → PROJECTS → SKILLS → DATA`
 * (+ PLAYBOOKS when rows exist). Every node hangs off the goal node — a
 * solid teal edge for observed rows, dashed amber for `edge_source:
 * "suggested"`, a dashed attach edge for ghost suggestion nodes, and a faint
 * edge for filtered-out placeholders so nothing vanishes silently.
 */
/** correlation kind → the overlay's column (agent edges have no node —
 * they live in the rail, so a delta entry for one never lands on canvas). */
const DELTA_COLUMN: Record<string, ResourceColumn> = {
  project: "projects",
  skill: "skills",
  data: "data",
  playbook: "playbooks",
};

/** Node budget per column — an unbounded column (hundreds of data edges or
 * pending suggestions) needs a zoom the canvas clamps far below, so the
 * whole graph renders black. Beyond this a single `+N more` placeholder
 * keeps the count honest. */
export const MAX_COLUMN_NODES = 24;

export function buildFlowElements({
  goal,
  edges,
  filtered,
  suggestions,
  suggestedOn,
  delta,
}: {
  goal: GoalAtlasPayload["goal"];
  edges: GoalAtlasPayload["edges"];
  filtered: FilteredEdges;
  suggestions: AtlasSuggestion[];
  suggestedOn: boolean;
  /** PR7 ⇄ compare overlay — the baseline→live edge delta to annotate. */
  delta?: EdgeDelta | null;
}): FlowSpec {
  const nodes: FlowNodeSpec[] = [];
  const flowEdges: FlowEdgeSpec[] = [];
  const agentMap = agentMapFromEdges(edges.agents ?? []);
  const goalId = "atlas-goal";

  const deltaKey = (kind: string, ref: string) => `${kind} ${ref}`;
  const deltaAdded = new Set((delta?.added ?? []).map((d) => deltaKey(d.kind, d.ref)));
  const deltaChanged = new Map<string, string[]>();
  for (const c of delta?.changed ?? []) {
    const k = deltaKey(c.kind, c.ref);
    deltaChanged.set(k, [...(deltaChanged.get(k) ?? []), c.field]);
  }
  const deltaRemoved = new Map<ResourceColumn, { kind: string; ref: string }[]>();
  for (const d of delta?.removed ?? []) {
    const column = DELTA_COLUMN[d.kind];
    if (!column) continue;
    deltaRemoved.set(column, [...(deltaRemoved.get(column) ?? []), d]);
  }

  nodes.push({
    id: goalId,
    type: "goalNode",
    columnIndex: COLUMN_INDEX.goal,
    column: "goal",
    ...SIZE.goal,
    data: {
      kind: "goal",
      column: "goal",
      label: goal.title,
      sids: [],
      agents: [],
      suggested: false,
      locked: false,
      newInVersion: null,
      goTo: null,
      score: goal.score,
    },
  });

  // Suggestion rows matched onto nodes (attach_ref === ref) — they badge the
  // node and label its incoming edge; unmatched ones become ghost nodes.
  const matchedSids = new Map<GoalAtlasEdge, string[]>();
  const ghostSuggestions = new Map<ResourceColumn, AtlasSuggestion[]>();
  const filteredSuggestionLabels = new Map<ResourceColumn, string[]>();
  const allColumnEdges: { column: ResourceColumn; edge: GoalAtlasEdge }[] = [];
  for (const column of RESOURCE_COLUMNS) {
    const col = filtered[column];
    for (const edge of col.visible) allColumnEdges.push({ column, edge });
  }

  for (const s of suggestions) {
    const column = suggestionColumn(s, edges);
    const matched = s.attach_ref
      ? allColumnEdges.find(({ edge }) => edge.ref === s.attach_ref)
      : undefined;
    if (suggestedOn && matched) {
      const list = matchedSids.get(matched.edge) ?? [];
      list.push(sidLabel(s.sid));
      matchedSids.set(matched.edge, list);
      continue;
    }
    if (!column) continue; // structural/agent rows: tree + decision list only
    if (suggestedOn) {
      const list = ghostSuggestions.get(column) ?? [];
      list.push(s);
      ghostSuggestions.set(column, list);
    } else {
      const list = filteredSuggestionLabels.get(column) ?? [];
      list.push(s.label);
      filteredSuggestionLabels.set(column, list);
    }
  }

  for (const column of RESOURCE_COLUMNS) {
    const nodeStart = nodes.length;
    const edgeStart = flowEdges.length;
    const col = filtered[column];
    for (const edge of col.visible) {
      const id = `res:${column}:${edge.ref}`;
      const sids = suggestedOn ? (matchedSids.get(edge) ?? []) : [];
      const suggested = isSuggestedEdge(edge);
      const key = deltaKey(edge.kind, edge.ref);
      const deltaMark = deltaAdded.has(key)
        ? ("added" as const)
        : deltaChanged.has(key)
          ? ("changed" as const)
          : undefined;
      nodes.push({
        id,
        type: "resourceNode",
        columnIndex: COLUMN_INDEX[column],
        column,
        ...SIZE.resource,
        data: {
          kind: "resource",
          column,
          label: edge.ref,
          resourceKind: edge.kind,
          runCount: edge.run_count,
          sids,
          agents: chipsForEdge(edge, agentMap),
          suggested,
          locked: isLockedEdge(edge),
          newInVersion:
            typeof edge.evidence.new_in_version === "number"
              ? edge.evidence.new_in_version
              : null,
          delta: deltaMark,
          deltaFields: deltaMark === "changed" ? deltaChanged.get(key) : undefined,
          goTo: null,
        },
      });
      // The S# rides the edge label only when the edge itself is suggested —
      // an observed edge merely earns the badge on its node. A delta-added
      // edge paints green over either.
      flowEdges.push({
        id: `e:${goalId}->${id}`,
        source: goalId,
        target: id,
        variant:
          deltaMark === "added" ? "added" : suggested ? "suggested" : "observed",
        label: suggested && sids.length ? sids.join(" ") : undefined,
      });
    }
    // ⇄ overlay: edges the baseline had that live lacks — strike-through
    // ghosts that keep their column slot (mirroring filtered placeholders).
    for (const gone of deltaRemoved.get(column) ?? []) {
      const id = `gone:${column}:${gone.ref}`;
      nodes.push({
        id,
        type: "resourceNode",
        columnIndex: COLUMN_INDEX[column],
        column,
        ...SIZE.resource,
        data: {
          kind: "resource",
          column,
          label: gone.ref,
          resourceKind: gone.kind as GoalAtlasEdge["kind"],
          sids: [],
          agents: [],
          suggested: false,
          locked: false,
          newInVersion: null,
          delta: "removed",
          goTo: null,
        },
      });
      flowEdges.push({
        id: `e:${goalId}->${id}`,
        source: goalId,
        target: id,
        variant: "removed",
      });
    }
    for (const edge of col.filtered) {
      const id = `ph:${column}:${edge.ref}`;
      nodes.push({
        id,
        type: "placeholderNode",
        columnIndex: COLUMN_INDEX[column],
        column,
        ...SIZE.placeholder,
        data: {
          kind: "placeholder",
          column,
          label: edge.ref,
          sids: [],
          agents: [],
          suggested: false,
          locked: isLockedEdge(edge),
          newInVersion: null,
          goTo: null,
        },
      });
      flowEdges.push({
        id: `e:${goalId}->${id}`,
        source: goalId,
        target: id,
        variant: "filtered",
      });
    }
    for (const s of ghostSuggestions.get(column) ?? []) {
      const id = `ghost:${s.sid}`;
      nodes.push({
        id,
        type: "suggestedNode",
        columnIndex: COLUMN_INDEX[column],
        column,
        ...SIZE.suggested,
        data: {
          kind: "suggested",
          column,
          label: s.label,
          sids: [sidLabel(s.sid)],
          sid: s.sid,
          agents: [],
          suggested: true,
          locked: false,
          newInVersion: null,
          goTo: s.attach_goal_id,
        },
      });
      flowEdges.push({
        id: `e:${goalId}->${id}`,
        source: goalId,
        target: id,
        variant: "attach",
        label: sidLabel(s.sid),
      });
    }
    for (const [i, label] of (filteredSuggestionLabels.get(column) ?? []).entries()) {
      const id = `phg:${column}:${i}`;
      nodes.push({
        id,
        type: "placeholderNode",
        columnIndex: COLUMN_INDEX[column],
        column,
        ...SIZE.placeholder,
        data: {
          kind: "placeholder",
          column,
          label,
          sids: [],
          agents: [],
          suggested: false,
          locked: false,
          newInVersion: null,
          goTo: null,
        },
      });
      flowEdges.push({
        id: `e:${goalId}->${id}`,
        source: goalId,
        target: id,
        variant: "filtered",
      });
    }

    // Node budget: keep the first N (observed edges land first, so the
    // most informative nodes survive), collapse the rest into `+N more`.
    const columnCount = nodes.length - nodeStart;
    if (columnCount > MAX_COLUMN_NODES) {
      const overflow = columnCount - MAX_COLUMN_NODES;
      nodes.length = nodeStart + MAX_COLUMN_NODES;
      const kept = new Set(nodes.map((n) => n.id));
      const keptEdges = flowEdges.splice(edgeStart).filter((e) => kept.has(e.target));
      flowEdges.push(...keptEdges);
      const id = `ov:${column}`;
      nodes.push({
        id,
        type: "placeholderNode",
        columnIndex: COLUMN_INDEX[column],
        column,
        ...SIZE.placeholder,
        data: {
          kind: "placeholder",
          column,
          label: `+${overflow} more`,
          sids: [],
          agents: [],
          suggested: false,
          locked: false,
          newInVersion: null,
          goTo: null,
        },
      });
      flowEdges.push({
        id: `e:${goalId}->${id}`,
        source: goalId,
        target: id,
        variant: "filtered",
      });
    }
  }

  return { nodes, edges: flowEdges };
}

// ── Goal-hierarchy graph spec (⬡ graph mode) ────────────────────────────────

/**
 * The GOAL HIERARCHY navigator's node diagram: one node per emitted tree row
 * (parent → children edges recovered from the depth stack `buildTreeRows`
 * produces — the collapse set applies identically to tree mode), plus the
 * suggested sub-goal ghosts under their parent. Top-down (`DOWN`) to fit the
 * narrow rail.
 */
export function buildHierarchyFlowElements({
  tree,
  suggestions,
  collapsed,
  focusedId,
}: {
  tree: GoalAtlasTreeNode[];
  suggestions: AtlasSuggestion[];
  collapsed: ReadonlySet<string>;
  focusedId: string;
}): FlowSpec {
  const nodes: FlowNodeSpec[] = [];
  const edges: FlowEdgeSpec[] = [];
  // columnIndex doubles as the ELK partition = tree depth.
  const stack: { id: string; depth: number }[] = [];

  for (const row of buildTreeRows(tree, suggestions, collapsed)) {
    const depth = row.kind === "goal" ? row.node.depth : row.depth;
    const id =
      row.kind === "goal" ? `h:${row.node.id}` : `h-ghost:${row.suggestion.sid}`;
    while (stack.length && stack[stack.length - 1].depth >= depth) stack.pop();
    const parent = stack[stack.length - 1];
    if (parent) {
      edges.push({
        id: `e:${parent.id}->${id}`,
        source: parent.id,
        target: id,
        variant: row.kind === "ghost" ? "attach" : "observed",
      });
    }

    if (row.kind === "goal") {
      const { node } = row;
      nodes.push({
        id,
        type: "goalNode",
        columnIndex: node.depth,
        column: "goal",
        ...SIZE.treeGoal,
        data: {
          kind: "goal",
          column: "goal",
          label: node.title,
          sids: [],
          agents: [],
          suggested: false,
          locked: false,
          newInVersion: null,
          goTo: node.id === focusedId ? null : node.id,
          focused: node.id === focusedId,
          pendingN: node.pending_n,
          deeper: Math.max(0, node.children_hint - row.emittedChildren),
          score: node.score,
        },
      });
      stack.push({ id, depth });
    } else {
      const s = row.suggestion;
      nodes.push({
        id,
        type: "suggestedNode",
        columnIndex: depth,
        column: "goal",
        ...SIZE.suggested,
        data: {
          kind: "suggested",
          column: "goal",
          label: `+ ${s.label}`,
          sids: [sidLabel(s.sid)],
          sid: s.sid,
          agents: [],
          suggested: true,
          locked: false,
          newInVersion: null,
          goTo: s.attach_goal_id,
        },
      });
    }
  }

  return { nodes, edges };
}
