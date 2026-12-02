import { describe, expect, it } from "vitest";

import type { GoalAtlasEdge, GoalAtlasPayload, GoalAtlasTreeNode } from "@/types";

import {
  agentOptions,
  asSuggestion,
  atlasUrl,
  buildTreeRows,
  DEFAULT_ATLAS_FILTERS,
  diffEdgeSets,
  filterAtlasEdges,
  flattenAtlasEdges,
  metricTone,
  parentCrumb,
  sidLabel,
  suggestionTarget,
  suggestionsOf,
  suggestionTone,
  versionsOf,
} from "./atlas-model";

function edge(over: Partial<GoalAtlasEdge>): GoalAtlasEdge {
  return {
    ref: "ref",
    kind: "project",
    edge_source: "observed",
    evidence: {},
    outcome_stats: {},
    run_count: 0,
    first_seen_at: null,
    last_seen_at: null,
    ...over,
  };
}

function node(over: Partial<GoalAtlasTreeNode>): GoalAtlasTreeNode {
  return {
    id: "g",
    title: "Goal",
    score: null,
    depth: 0,
    children_hint: 0,
    pending_n: 0,
    ...over,
  };
}

const TREE: GoalAtlasTreeNode[] = [
  node({ id: "root", title: "Revenue", depth: 0, children_hint: 2 }),
  node({ id: "sub", title: "Sourcing cost", depth: 1, children_hint: 1 }),
  node({ id: "leaf", title: "Payment terms", depth: 2 }),
  node({ id: "sib", title: "Churn", depth: 1, children_hint: 3 }),
];

describe("atlasUrl", () => {
  it("builds the goal's atlas URL and preserves the agent scope", () => {
    expect(atlasUrl("g1")).toBe("/goals/g1/atlas");
    expect(atlasUrl("g1", "growth")).toBe("/goals/g1/atlas?agent=growth");
    expect(atlasUrl("a b", null)).toBe("/goals/a%20b/atlas");
  });
});

describe("parentCrumb / agentOptions", () => {
  const payload = {
    goal: { path: [{ id: "root", title: "Revenue" }, { id: "sub", title: "Sub" }] },
  } as GoalAtlasPayload;
  it("returns the breadcrumb's parent, null at the root", () => {
    expect(parentCrumb(payload)?.id).toBe("root");
    expect(
      parentCrumb({
        goal: { path: [{ id: "root", title: "Revenue" }] },
      } as GoalAtlasPayload),
    ).toBeNull();
  });
  it("keeps the active filter in the options when the rail is scoped", () => {
    expect(agentOptions([{ profile: "growth", runs: 1, delta: null, share: 1 }])).toEqual([
      "growth",
    ]);
    expect(agentOptions([{ profile: "growth", runs: 1, delta: null, share: 1 }], "ops")).toEqual([
      "growth",
      "ops",
    ]);
  });
});

describe("suggestions", () => {
  it("decodes the documented shape and drops malformed or resolved rows", () => {
    const rows: unknown[] = [
      {
        sid: "1",
        type: "new_sub_goal",
        status: "suggested",
        attach_goal_id: "sub",
        attach_ref: null,
        label: "dual-sourcing index",
        evidence: "coverage gap",
        confidence: 0.6,
        level: 2,
      },
      { sid: "2", type: "link_project", status: "declined", attach_goal_id: "sub" },
      "junk",
      { nope: 1 },
    ];
    const out = rows.map(asSuggestion);
    expect(out[0]?.label).toBe("dual-sourcing index");
    expect(out[1]?.status).toBe("declined");
    expect(out[2]).toBeNull();
    expect(out[3]).toBeNull();
    expect(
      suggestionsOf({ suggestions: rows } as unknown as GoalAtlasPayload),
    ).toHaveLength(1);
  });

  it("accepts numeric sids and normalises the S# badge", () => {
    expect(asSuggestion({ sid: 3, type: "link_project" })?.sid).toBe("3");
    expect(sidLabel("3")).toBe("S3");
    expect(sidLabel("s4")).toBe("S4");
    expect(sidLabel("S5")).toBe("S5");
  });

  it("classifies structural vs edge types and resolves the at-target", () => {
    const s = asSuggestion({ sid: "1", type: "new_sub_goal", attach_goal_id: "sub" })!;
    expect(suggestionTone(s)).toBe("structural");
    expect(suggestionTone({ ...s, type: "link_project" })).toBe("edge");
    const byId = new Map(TREE.map((n) => [n.id, n]));
    expect(suggestionTarget(s, byId)).toBe("Sourcing cost");
    expect(suggestionTarget({ ...s, attach_ref: "Revenue metrics" }, byId)).toBe(
      "Revenue metrics",
    );
    expect(suggestionTarget({ ...s, attach_goal_id: null }, byId)).toBe("");
  });
});

describe("buildTreeRows", () => {
  it("flattens display order and counts emitted children", () => {
    const rows = buildTreeRows(TREE, [], new Set());
    expect(rows.map((r) => (r.kind === "goal" ? r.node.id : "ghost"))).toEqual([
      "root",
      "sub",
      "leaf",
      "sib",
    ]);
    const emitted = Object.fromEntries(
      rows.flatMap((r) => (r.kind === "goal" ? [[r.node.id, r.emittedChildren]] : [])),
    );
    expect(emitted).toEqual({ root: 2, sub: 1, leaf: 0, sib: 0 });
  });

  it("hides a collapsed row's whole subtree", () => {
    const rows = buildTreeRows(TREE, [], new Set(["sub"]));
    expect(rows.map((r) => (r.kind === "goal" ? r.node.id : "ghost"))).toEqual([
      "root",
      "sub",
      "sib",
    ]);
  });

  it("attaches suggested sub-goal ghosts at the end of the parent's subtree", () => {
    const ghost = asSuggestion({
      sid: "1",
      type: "new_sub_goal",
      status: "suggested",
      attach_goal_id: "sub",
      label: "dual-sourcing index",
    })!;
    const rows = buildTreeRows(TREE, [ghost], new Set());
    expect(rows.map((r) => (r.kind === "goal" ? r.node.id : `ghost:${r.suggestion.sid}`))).toEqual([
      "root",
      "sub",
      "leaf",
      "ghost:1",
      "sib",
    ]);
    // The ghost collapses with its parent.
    const collapsed = buildTreeRows(TREE, [ghost], new Set(["sub"]));
    expect(collapsed.some((r) => r.kind === "ghost")).toBe(false);
  });
});

describe("filterAtlasEdges", () => {
  const edges: GoalAtlasPayload["edges"] = {
    projects: [
      edge({ ref: "supplier-negotiation", kind: "project" }),
      edge({ ref: "price-audit", kind: "project", edge_source: "suggested" }),
    ],
    skills: [edge({ ref: "neg-skill", kind: "skill" })],
    data: [edge({ ref: "legacy-csv", kind: "data", evidence: { locked: true } })],
    agents: [edge({ ref: "growth", kind: "agent" })],
    playbooks: [edge({ ref: "pb-v3", kind: "playbook" })],
  };

  it("shows everything except locked by default and reports the count", () => {
    const out = filterAtlasEdges(edges, DEFAULT_ATLAS_FILTERS);
    expect(out.total).toBe(4); // agents + playbooks stay out of the count
    expect(out.shown).toBe(3);
    expect(out.filteredCount).toBe(1);
    expect(out.data.filtered.map((e) => e.ref)).toEqual(["legacy-csv"]);
    expect(out.playbooks.visible.map((e) => e.ref)).toEqual(["pb-v3"]);
  });

  it("hides a column when its kind is unchecked", () => {
    const out = filterAtlasEdges(edges, { ...DEFAULT_ATLAS_FILTERS, projects: false });
    expect(out.projects.visible).toEqual([]);
    expect(out.projects.filtered).toHaveLength(2);
    expect(out.shown).toBe(1);
    expect(out.filteredCount).toBe(3);
  });

  it("the suggested toggle covers every column", () => {
    const out = filterAtlasEdges(edges, { ...DEFAULT_ATLAS_FILTERS, suggested: false });
    expect(out.projects.filtered.map((e) => e.ref)).toEqual(["price-audit"]);
  });

  it("checking locked reveals locked nodes", () => {
    const out = filterAtlasEdges(edges, { ...DEFAULT_ATLAS_FILTERS, locked: true });
    expect(out.shown).toBe(4);
    expect(out.filteredCount).toBe(0);
  });
});

describe("versionsOf / metricTone", () => {
  it("decodes versions newest-first and drops malformed rows", () => {
    const payload = {
      versions: [
        { version: 12, score: 40, at: "x", current: false },
        { version: 14, score: 58, at: "y", current: true },
        "junk",
      ],
    } as unknown as GoalAtlasPayload;
    expect(versionsOf(payload).map((v) => v.version)).toEqual([14, 12]);
    expect(versionsOf(payload)[0].current).toBe(true);
  });

  it("decodes the PR7 rail fields (actor, at, delta counts, restored_from)", () => {
    const payload = {
      versions: [
        {
          version: 3,
          scope: "goal:g",
          actor: "leo",
          at: "2026-12-05T10:00:00+00:00",
          score: 42,
          added: 1,
          removed: 2,
          changed: 3,
          restored_from: 1,
          current: true,
        },
      ],
    } as unknown as GoalAtlasPayload;
    const v = versionsOf(payload)[0];
    expect(v.actor).toBe("leo");
    expect(v.at).toBe("2026-12-05T10:00:00+00:00");
    expect(v.added).toBe(1);
    expect(v.removed).toBe(2);
    expect(v.changed).toBe(3);
    expect(v.restoredFrom).toBe(1);
  });

  it("maps metric states to badge tones", () => {
    expect(metricTone("achieved")).toBe("success");
    expect(metricTone("stale")).toBe("warning");
    expect(metricTone("unmeasured")).toBe("warning");
    expect(metricTone("in_progress")).toBe("muted");
  });
});

describe("flattenAtlasEdges / diffEdgeSets", () => {
  const EDGES: GoalAtlasPayload["edges"] = {
    projects: [edge({ ref: "a", run_count: 1 })],
    skills: [edge({ ref: "b", kind: "skill" })],
    data: [],
    agents: [edge({ ref: "growth", kind: "agent" })],
    playbooks: [edge({ ref: "pb#1", kind: "playbook" })],
  };

  it("flattens every group including playbooks", () => {
    expect(flattenAtlasEdges(EDGES).map((e) => e.ref).sort()).toEqual(
      ["a", "b", "growth", "pb#1"].sort(),
    );
  });

  it("classifies added/removed/changed on kind+ref", () => {
    const after = [
      edge({ ref: "a", run_count: 5 }),
      edge({ ref: "c", kind: "data" }),
    ];
    const delta = diffEdgeSets(
      [
        edge({ ref: "a", run_count: 1 }),
        edge({ ref: "b", kind: "skill" }),
      ],
      after,
    );
    expect(delta.added).toEqual([{ kind: "data", ref: "c" }]);
    expect(delta.removed).toEqual([{ kind: "skill", ref: "b" }]);
    expect(delta.changed).toEqual([
      { kind: "project", ref: "a", field: "run_count", from: 1, to: 5 },
    ]);
  });

  it("deep-compares outcome_stats and skips evidence-only churn", () => {
    const before = [
      edge({ ref: "a", outcome_stats: { runs: 1 }, evidence: { cards: 3 } }),
    ];
    // evidence moves every refresh — not a diff field.
    expect(
      diffEdgeSets(before, [
        edge({ ref: "a", outcome_stats: { runs: 1 }, evidence: { cards: 9 } }),
      ]).changed,
    ).toEqual([]);
    // … but outcome_stats is one.
    const moved = diffEdgeSets(before, [
      edge({ ref: "a", outcome_stats: { runs: 2 }, evidence: { cards: 9 } }),
    ]);
    expect(moved.changed[0].field).toBe("outcome_stats");
    expect(moved.changed[0].from).toEqual({ runs: 1 });
  });
});
