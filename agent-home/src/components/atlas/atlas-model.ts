/**
 * Pure helpers behind the Goal Atlas page (plans/2026-12-01-goal-atlas-correlation-ui.md,
 * v7 — one goal at a time). Everything here is render-free so the filter math,
 * tree expansion and suggestion decoding are vitest-able without a DOM.
 */
import type {
  GoalAtlasAgent,
  GoalAtlasEdge,
  GoalAtlasPayload,
  GoalAtlasTreeNode,
} from "@/types";

// ── Focus navigation ────────────────────────────────────────────────────────

/** The atlas URL for a goal — re-scoping navigates here (router.replace). */
export function atlasUrl(goalId: string, agent?: string | null): string {
  const qs = agent ? `?agent=${encodeURIComponent(agent)}` : "";
  return `/goals/${encodeURIComponent(goalId)}/atlas${qs}`;
}

/** The focused goal's parent breadcrumb entry, or null at the root. */
export function parentCrumb(payload: GoalAtlasPayload): { id: string; title: string } | null {
  const path = payload.goal.path;
  return path.length > 1 ? path[path.length - 2] : null;
}

/** Agent-filter options: the rail's profiles plus the active filter when it
 * is scoped out of the (already agent-filtered) rail payload. */
export function agentOptions(agents: GoalAtlasAgent[], current?: string | null): string[] {
  const out = agents.map((a) => a.profile);
  if (current && !out.includes(current)) out.push(current);
  return out;
}

// ── Suggestions (the documented PR5 shape — payload ships unknown[] until then) ──

export const SUGGESTION_TYPES = [
  "new_sub_goal",
  "new_metric",
  "link_project",
  "bind_playbook",
  "adopt_input",
  "assign_agent",
] as const;
export type SuggestionType = (typeof SUGGESTION_TYPES)[number];

export interface AtlasSuggestion {
  sid: string;
  type: string;
  status: string;
  attach_goal_id: string | null;
  attach_ref: string | null;
  label: string;
  evidence: string;
  /** 0–1 when present; null when the generator did not score it. */
  confidence: number | null;
  /** Tree depth where the suggestion attaches, when the generator knows it. */
  level: number | null;
}

/** Decode one `suggestions[]` row; null when it is not suggestion-shaped. */
export function asSuggestion(row: unknown): AtlasSuggestion | null {
  if (typeof row !== "object" || row === null) return null;
  const r = row as Record<string, unknown>;
  const sid =
    typeof r.sid === "string" && r.sid ? r.sid : typeof r.sid === "number" ? String(r.sid) : null;
  if (!sid) return null;
  return {
    sid,
    type: typeof r.type === "string" ? r.type : "unknown",
    status: typeof r.status === "string" ? r.status : "suggested",
    attach_goal_id: typeof r.attach_goal_id === "string" ? r.attach_goal_id : null,
    attach_ref: typeof r.attach_ref === "string" ? r.attach_ref : null,
    label: typeof r.label === "string" && r.label ? r.label : sid,
    evidence: typeof r.evidence === "string" ? r.evidence : "",
    confidence: typeof r.confidence === "number" ? r.confidence : null,
    level: typeof r.level === "number" ? r.level : null,
  };
}

/** The payload's pending suggestions, decoded — the rows the UI can act on. */
export function suggestionsOf(payload: GoalAtlasPayload): AtlasSuggestion[] {
  return payload.suggestions
    .map(asSuggestion)
    .filter((s): s is AtlasSuggestion => s !== null && s.status === "suggested");
}

/** Purple (structural) rows change the goal tree itself; amber rows add edges. */
export function suggestionTone(s: AtlasSuggestion): "structural" | "edge" {
  return s.type === "new_sub_goal" || s.type === "new_metric" ? "structural" : "edge";
}

/** The `S#` badge text — the backend may store `3` or `S3`. */
export function sidLabel(sid: string): string {
  return /^s/i.test(sid) ? sid.toUpperCase() : `S${sid}`;
}

/** The `at <target>` column: the attach ref, else the goal's title in the tree. */
export function suggestionTarget(
  s: AtlasSuggestion,
  treeById: Map<string, GoalAtlasTreeNode>,
): string {
  if (s.attach_ref) return s.attach_ref;
  const node = s.attach_goal_id ? treeById.get(s.attach_goal_id) : undefined;
  return node?.title ?? s.attach_goal_id ?? "";
}

// ── GOAL HIERARCHY navigator ────────────────────────────────────────────────

export type TreeRow =
  | { kind: "goal"; node: GoalAtlasTreeNode; emittedChildren: number }
  | { kind: "ghost"; suggestion: AtlasSuggestion; depth: number };

interface TNode {
  node: GoalAtlasTreeNode;
  children: TNode[];
}

/**
 * The flat `tree` rows as a real hierarchy (rows arrive in display order;
 * a row's children are the following rows one `depth` deeper).
 */
function linkTree(tree: GoalAtlasTreeNode[]): TNode[] {
  const roots: TNode[] = [];
  const stack: TNode[] = [];
  for (const node of tree) {
    const t: TNode = { node, children: [] };
    while (stack.length && stack[stack.length - 1].node.depth >= node.depth) stack.pop();
    if (stack.length) stack[stack.length - 1].children.push(t);
    else roots.push(t);
    stack.push(t);
  }
  return roots;
}

/**
 * The rows the navigator renders, in order.
 *
 * The API emits the focused goal's parent chain expanded (siblings visible)
 * plus the focused goal's direct children — a non-chain node's children are
 * *not* in the payload (`children_hint` still reports them, rendered as
 * `+N deeper`; expanding that subtree means re-scoping to the node).
 * Collapsing is therefore always local: it hides emitted descendants, never
 * refetches. Ghost `new_sub_goal` rows sit at the end of their parent's
 * subtree (v7: suggested sub-goals exist in the tree only).
 */
export function buildTreeRows(
  tree: GoalAtlasTreeNode[],
  suggestions: AtlasSuggestion[],
  collapsed: ReadonlySet<string>,
): TreeRow[] {
  const ghostsByParent = new Map<string, AtlasSuggestion[]>();
  for (const s of suggestions) {
    if (s.type !== "new_sub_goal" || !s.attach_goal_id) continue;
    const list = ghostsByParent.get(s.attach_goal_id) ?? [];
    list.push(s);
    ghostsByParent.set(s.attach_goal_id, list);
  }
  const out: TreeRow[] = [];
  const walk = (t: TNode) => {
    out.push({ kind: "goal", node: t.node, emittedChildren: t.children.length });
    if (collapsed.has(t.node.id)) return;
    for (const child of t.children) walk(child);
    for (const g of ghostsByParent.get(t.node.id) ?? []) {
      out.push({ kind: "ghost", suggestion: g, depth: t.node.depth + 1 });
    }
  };
  for (const t of linkTree(tree)) walk(t);
  return out;
}

// ── FILTER strip ────────────────────────────────────────────────────────────

export interface AtlasFilters {
  projects: boolean;
  skills: boolean;
  data: boolean;
  locked: boolean;
  suggested: boolean;
}

/** The mockup's defaults: everything on except `locked`. */
export const DEFAULT_ATLAS_FILTERS: AtlasFilters = {
  projects: true,
  skills: true,
  data: true,
  locked: false,
  suggested: true,
};

export type FilterKind = keyof AtlasFilters;

export function isSuggestedEdge(edge: GoalAtlasEdge): boolean {
  return edge.edge_source === "suggested";
}

/** Locked edges carry `evidence.locked` (PR5+ writers); none exist yet, so the
 * `locked` toggle filters zero rows until then — the toggle ships anyway. */
export function isLockedEdge(edge: GoalAtlasEdge): boolean {
  return edge.evidence.locked === true;
}

export interface EdgeColumn {
  visible: GoalAtlasEdge[];
  filtered: GoalAtlasEdge[];
}

export interface FilteredEdges {
  projects: EdgeColumn;
  skills: EdgeColumn;
  data: EdgeColumn;
  /** Playbook edges are not covered by a filter toggle — always all visible. */
  playbooks: EdgeColumn;
  total: number;
  shown: number;
  filteredCount: number;
}

function splitColumn(
  edges: GoalAtlasEdge[],
  columnOn: boolean,
  f: AtlasFilters,
): EdgeColumn {
  const visible: GoalAtlasEdge[] = [];
  const filtered: GoalAtlasEdge[] = [];
  for (const edge of edges) {
    const hidden =
      !columnOn ||
      (isLockedEdge(edge) && !f.locked) ||
      (isSuggestedEdge(edge) && !f.suggested);
    (hidden ? filtered : visible).push(edge);
  }
  return { visible, filtered };
}

/**
 * The FILTER strip's node math (`showing N of M · K filtered`). The count
 * covers the three toggled graph columns; agent edges feed the rail and the
 * playbooks column rides along unfiltered, so neither enters the count.
 */
export function filterAtlasEdges(
  edges: GoalAtlasPayload["edges"],
  f: AtlasFilters,
): FilteredEdges {
  const projects = splitColumn(edges.projects, f.projects, f);
  const skills = splitColumn(edges.skills, f.skills, f);
  const data = splitColumn(edges.data, f.data, f);
  const playbooks: EdgeColumn = { visible: edges.playbooks ?? [], filtered: [] };
  const total =
    edges.projects.length + edges.skills.length + edges.data.length;
  const shown = projects.visible.length + skills.visible.length + data.visible.length;
  return { projects, skills, data, playbooks, total, shown, filteredCount: total - shown };
}

// ── Graph versions (PR7) ────────────────────────────────────────────────────

export interface AtlasVersion {
  version: number;
  scope: string;
  actor: string;
  /** Score inside the snapshot — null when the goal was unmeasured then. */
  score: number | null;
  at: string | null;
  /** Stepwise delta counts vs the row's own predecessor. */
  added: number;
  removed: number;
  changed: number;
  restoredFrom: number | null;
  current: boolean;
}

export function asVersion(row: unknown): AtlasVersion | null {
  if (typeof row !== "object" || row === null) return null;
  const r = row as Record<string, unknown>;
  if (typeof r.version !== "number") return null;
  const count = (v: unknown) => (typeof v === "number" ? v : 0);
  return {
    version: r.version,
    scope: typeof r.scope === "string" ? r.scope : "",
    actor: typeof r.actor === "string" ? r.actor : "",
    score: typeof r.score === "number" ? r.score : null,
    at: typeof r.at === "string" ? r.at : null,
    added: count(r.added),
    removed: count(r.removed),
    changed: count(r.changed),
    restoredFrom: typeof r.restored_from === "number" ? r.restored_from : null,
    current: r.current === true,
  };
}

/** A version delta — `delta_json`'s shape, and what the ⇄ overlay consumes.
 * Edges key on `kind`+`ref`; `changed` lists the fields that moved. */
export interface EdgeDelta {
  added: { kind: string; ref: string }[];
  removed: { kind: string; ref: string }[];
  changed: { kind: string; ref: string; field: string; from: unknown; to: unknown }[];
}

/** The grouped edge set (payload or snapshot) as one flat list. */
export function flattenAtlasEdges(
  edges: GoalAtlasPayload["edges"],
): GoalAtlasEdge[] {
  return [
    ...edges.projects,
    ...edges.skills,
    ...edges.data,
    ...edges.agents,
    ...(edges.playbooks ?? []),
  ];
}

/** The fields a version diff reports — mirrors the backend's `_DELTA_FIELDS`
 * (`evidence` churns per refresh and is deliberately out). */
const DELTA_FIELDS = ["edge_source", "run_count", "outcome_stats"] as const;

function sameValue(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (typeof a !== "object" || typeof b !== "object" || a === null || b === null) {
    return false;
  }
  if (Array.isArray(a) || Array.isArray(b)) {
    return (
      Array.isArray(a) &&
      Array.isArray(b) &&
      a.length === b.length &&
      a.every((v, i) => sameValue(v, b[i]))
    );
  }
  const ka = Object.keys(a as Record<string, unknown>);
  const kb = Object.keys(b as Record<string, unknown>);
  return (
    ka.length === kb.length &&
    ka.every(
      (k) =>
        k in (b as Record<string, unknown>) &&
        sameValue(
          (a as Record<string, unknown>)[k],
          (b as Record<string, unknown>)[k],
        ),
    )
  );
}

/**
 * `before` → `after` edge-set diff — the client-side mirror of the backend's
 * `diff_snapshots`, used to compare a fetched version's snapshot against the
 * LIVE edge set (the ⇄ "since vN" overlay).
 */
export function diffEdgeSets(
  before: GoalAtlasEdge[],
  after: GoalAtlasEdge[],
): EdgeDelta {
  const key = (e: GoalAtlasEdge) => `${e.kind} ${e.ref}`;
  const b = new Map(before.map((e) => [key(e), e]));
  const a = new Map(after.map((e) => [key(e), e]));
  const added: EdgeDelta["added"] = [];
  const removed: EdgeDelta["removed"] = [];
  const changed: EdgeDelta["changed"] = [];
  for (const [k, e] of [...a.entries()].sort()) {
    if (!b.has(k)) added.push({ kind: e.kind, ref: e.ref });
  }
  for (const [k, e] of [...b.entries()].sort()) {
    if (!a.has(k)) removed.push({ kind: e.kind, ref: e.ref });
  }
  for (const [k, e] of [...a.entries()].sort()) {
    const old = b.get(k);
    if (!old) continue;
    for (const field of DELTA_FIELDS) {
      if (!sameValue(old[field], e[field])) {
        changed.push({
          kind: e.kind,
          ref: e.ref,
          field,
          from: old[field],
          to: e[field],
        });
      }
    }
  }
  return { added, removed, changed };
}

/** The payload's versions, decoded newest-first. */
export function versionsOf(payload: GoalAtlasPayload): AtlasVersion[] {
  return payload.versions
    .map(asVersion)
    .filter((v): v is AtlasVersion => v !== null)
    .sort((a, b) => b.version - a.version);
}

// ── Metric state badges ─────────────────────────────────────────────────────

export type MetricTone = "success" | "warning" | "muted";

export function metricTone(state: string): MetricTone {
  if (state === "achieved") return "success";
  if (state === "stale" || state === "unmeasured") return "warning";
  return "muted";
}
