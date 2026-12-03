import { describe, expect, it } from "vitest";

import type { GoalAtlasEdge, GoalAtlasPayload, GoalAtlasTreeNode } from "@/types";

import {
  asSuggestion,
  DEFAULT_ATLAS_FILTERS,
  filterAtlasEdges,
  type AtlasSuggestion,
} from "./atlas-model";
import {
  agentMapFromEdges,
  buildFlowElements,
  buildHierarchyFlowElements,
  chipsForEdge,
  suggestionColumn,
} from "./flow-model";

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

function treeNode(over: Partial<GoalAtlasTreeNode>): GoalAtlasTreeNode {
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

function sug(over: Record<string, unknown>): AtlasSuggestion {
  const s = asSuggestion({ status: "suggested", ...over });
  if (!s) throw new Error("bad suggestion fixture");
  return s;
}

const GOAL: GoalAtlasPayload["goal"] = {
  id: "sub",
  title: "Sourcing cost",
  score: 42,
  level: 1,
  path: [
    { id: "root", title: "Revenue" },
    { id: "sub", title: "Sourcing cost" },
  ],
  measurable: true,
  source: "manual",
};

const EDGES: GoalAtlasPayload["edges"] = {
  projects: [
    edge({ ref: "supplier-negotiation", run_count: 8 }),
    edge({ ref: "price-audit", edge_source: "suggested" }),
  ],
  skills: [
    edge({
      ref: "neg-skill",
      kind: "skill",
      evidence: { profiles: ["growth", "ops"], projects: ["supplier-negotiation"] },
    }),
  ],
  data: [
    edge({ ref: "legacy-csv", kind: "data", evidence: { locked: true } }),
    edge({
      ref: "revenue-metrics",
      kind: "data",
      evidence: { project_slug: "supplier-negotiation", new_in_version: 14 },
    }),
  ],
  agents: [
    edge({ ref: "growth", kind: "agent", evidence: { projects: ["supplier-negotiation"] } }),
    edge({ ref: "ops", kind: "agent", evidence: { projects: ["price-audit"] } }),
  ],
  playbooks: [edge({ ref: "supplier-negotiation#rev3", kind: "playbook" })],
};

function spec(
  over: Partial<Parameters<typeof buildFlowElements>[0]> = {},
): ReturnType<typeof buildFlowElements> {
  const input = {
    goal: GOAL,
    edges: EDGES,
    filtered: filterAtlasEdges(EDGES, DEFAULT_ATLAS_FILTERS),
    suggestions: [] as AtlasSuggestion[],
    suggestedOn: true,
    ...over,
  };
  return buildFlowElements(input);
}

describe("chipsForEdge / agentMapFromEdges", () => {
  it("collects direct profiles plus agent-edge attribution via project slugs", () => {
    const map = agentMapFromEdges(EDGES.agents);
    // The project edge is attributed to growth via the agent edge's projects.
    expect(chipsForEdge(EDGES.projects[0], map)).toEqual(["growth"]);
    // Skill edges carry their own evidence.profiles.
    expect(chipsForEdge(EDGES.skills[0], map)).toEqual(["growth", "ops"]);
    // Data edges join through evidence.project_slug.
    expect(chipsForEdge(EDGES.data[1], map)).toEqual(["growth"]);
    // price-audit → ops.
    expect(chipsForEdge(EDGES.projects[1], map)).toEqual(["ops"]);
  });
});

describe("suggestionColumn", () => {
  it("maps declared types and falls back to the column containing attach_ref", () => {
    expect(suggestionColumn(sug({ sid: "1", type: "link_project" }), EDGES)).toBe("projects");
    expect(suggestionColumn(sug({ sid: "2", type: "bind_playbook" }), EDGES)).toBe("playbooks");
    expect(suggestionColumn(sug({ sid: "3", type: "adopt_input" }), EDGES)).toBe("data");
    expect(suggestionColumn(sug({ sid: "4", type: "new_sub_goal" }), EDGES)).toBeNull();
    expect(
      suggestionColumn(
        sug({ sid: "5", type: "mystery", attach_ref: "neg-skill" }),
        EDGES,
      ),
    ).toBe("skills");
  });
});

describe("buildFlowElements", () => {
  it("maps the goal node plus one resource node per visible edge, all fanned from the goal", () => {
    const { nodes, edges } = spec();
    const goal = nodes.find((n) => n.type === "goalNode")!;
    expect(goal.data.label).toBe("Sourcing cost");
    expect(goal.columnIndex).toBe(0);
    const resources = nodes.filter((n) => n.type === "resourceNode");
    // locked legacy-csv is filtered out by default → 4 resource nodes.
    expect(resources.map((n) => n.data.label).sort()).toEqual([
      "neg-skill",
      "price-audit",
      "revenue-metrics",
      "supplier-negotiation",
      "supplier-negotiation#rev3",
    ].sort());
    expect(resources.every((n) => n.columnIndex >= 1 && n.columnIndex <= 4)).toBe(true);
    for (const e of edges) {
      expect(e.source).toBe("atlas-goal");
      expect(nodes.some((n) => n.id === e.target)).toBe(true);
    }
    const obs = edges.find((e) => e.target === "res:projects:supplier-negotiation")!;
    expect(obs.variant).toBe("observed");
    const sugEdge = edges.find((e) => e.target === "res:projects:price-audit")!;
    expect(sugEdge.variant).toBe("suggested");
  });

  it("keeps filtered-out rows as placeholder nodes with faint edges", () => {
    const { nodes, edges } = spec();
    const ph = nodes.filter((n) => n.type === "placeholderNode");
    expect(ph.map((n) => n.data.label)).toEqual(["legacy-csv"]);
    const fe = edges.find((e) => e.target === ph[0].id)!;
    expect(fe.variant).toBe("filtered");
  });

  it("badges a node when a suggestion row's attach_ref matches its ref", () => {
    const s = sug({
      sid: "3",
      type: "link_project",
      attach_goal_id: "leaf",
      attach_ref: "supplier-negotiation",
      label: "Link supplier-negotiation",
    });
    const { nodes, edges } = spec({ suggestions: [s] });
    const node = nodes.find((n) => n.data.label === "supplier-negotiation")!;
    expect(node.data.sids).toEqual(["S3"]);
    // The matched row does NOT spawn a duplicate ghost node.
    expect(nodes.filter((n) => n.type === "suggestedNode")).toHaveLength(0);
    // An observed edge keeps a bare edge; a suggested edge would label it S#.
    const e = edges.find((x) => x.target === node.id)!;
    expect(e.label).toBeUndefined();
  });

  it("labels a suggested edge with the matched S#", () => {
    const s = sug({
      sid: "7",
      type: "link_project",
      attach_goal_id: "sub",
      attach_ref: "price-audit",
      label: "Attach price-audit",
    });
    const { nodes, edges } = spec({ suggestions: [s] });
    const node = nodes.find((n) => n.data.label === "price-audit")!;
    expect(node.data.sids).toEqual(["S7"]);
    expect(edges.find((e) => e.target === node.id)?.label).toBe("S7");
  });

  it("emits a ghost suggested node + attach edge for unmatched suggestions", () => {
    const s = sug({
      sid: "4",
      type: "link_project",
      attach_goal_id: "leaf",
      attach_ref: "totally-new-project",
      label: "Link totally-new-project",
    });
    const { nodes, edges } = spec({ suggestions: [s] });
    const ghost = nodes.find((n) => n.type === "suggestedNode")!;
    expect(ghost.data.sids).toEqual(["S4"]);
    expect(ghost.data.goTo).toBe("leaf");
    expect(ghost.column).toBe("projects");
    const attach = edges.find((e) => e.target === ghost.id)!;
    expect(attach.variant).toBe("attach");
    expect(attach.label).toBe("S4");
  });

  it("suggestions off ⇒ suggestion rows collapse to filtered placeholders", () => {
    const s = sug({
      sid: "4",
      type: "link_project",
      attach_goal_id: "leaf",
      attach_ref: "totally-new-project",
      label: "Link totally-new-project",
    });
    const { nodes } = spec({ suggestions: [s], suggestedOn: false });
    expect(nodes.filter((n) => n.type === "suggestedNode")).toHaveLength(0);
    const ph = nodes.filter((n) => n.type === "placeholderNode");
    expect(ph.map((n) => n.data.label).sort()).toEqual(
      ["legacy-csv", "Link totally-new-project"].sort(),
    );
  });

  it("structural and agent suggestions never enter the graph", () => {
    const s = [
      sug({ sid: "1", type: "new_sub_goal", attach_goal_id: "sub", label: "kid" }),
      sug({ sid: "6", type: "assign_agent", attach_goal_id: "sub", label: "ops" }),
    ];
    const { nodes } = spec({ suggestions: s });
    expect(nodes.filter((n) => n.type === "suggestedNode")).toHaveLength(0);
    expect(nodes.filter((n) => n.type === "placeholderNode")).toHaveLength(1);
  });

  it("carries the PR7 NEW-in-vN flag from edge evidence", () => {
    const { nodes } = spec();
    const node = nodes.find((n) => n.data.label === "revenue-metrics")!;
    expect(node.data.newInVersion).toBe(14);
  });

  it("annotates the ⇄ overlay: added → NEW, moved fields → Δ, gone → strike ghost", () => {
    const { nodes, edges } = spec({
      delta: {
        added: [{ kind: "skill", ref: "neg-skill" }],
        removed: [{ kind: "data", ref: "gone-csv" }],
        changed: [
          {
            kind: "project",
            ref: "supplier-negotiation",
            field: "run_count",
            from: 3,
            to: 8,
          },
        ],
      },
    });
    // Added: the node carries `delta: "added"` and its in-edge paints green.
    const skill = nodes.find((n) => n.id === "res:skills:neg-skill")!;
    expect(skill.data.delta).toBe("added");
    expect(edges.find((e) => e.target === skill.id)?.variant).toBe("added");
    // Changed: the node lists the moved fields for the Δ tag.
    const project = nodes.find(
      (n) => n.id === "res:projects:supplier-negotiation",
    )!;
    expect(project.data.delta).toBe("changed");
    expect(project.data.deltaFields).toEqual(["run_count"]);
    // Removed: a strike-through ghost keeps the column slot — never a real
    // resource node, and its edge reads as removed.
    const gone = nodes.find((n) => n.id === "gone:data:gone-csv")!;
    expect(gone.type).toBe("resourceNode");
    expect(gone.data.delta).toBe("removed");
    expect(gone.data.label).toBe("gone-csv");
    expect(gone.column).toBe("data");
    expect(edges.find((e) => e.target === gone.id)?.variant).toBe("removed");
    // Untouched edges stay unannotated.
    expect(
      nodes.find((n) => n.id === "res:projects:price-audit")!.data.delta,
    ).toBeUndefined();
    // No delta at all ⇒ identical spec, no ghosts.
    const plain = spec();
    expect(plain.nodes.some((n) => n.id.startsWith("gone:"))).toBe(false);
  });

  it("caps a column at MAX_COLUMN_NODES with a +N more overflow node", () => {
    const many = {
      projects: [],
      skills: [],
      agents: [],
      playbooks: [],
      data: Array.from({ length: 30 }, (_, i) =>
        edge({ ref: `ref-${i}`, kind: "data" as const }),
      ),
    };
    const { nodes, edges } = spec({
      edges: many,
      filtered: filterAtlasEdges(many, DEFAULT_ATLAS_FILTERS),
    });
    const column = nodes.filter((n) => n.columnIndex === 3);
    // 24 kept + 1 overflow, not 30.
    expect(column).toHaveLength(25);
    const ov = column.find((n) => n.id === "ov:data")!;
    expect(ov.data.label).toBe("+6 more");
    // No orphan edges — every edge target is a kept node.
    const ids = new Set(nodes.map((n) => n.id));
    expect(edges.every((e) => ids.has(e.target))).toBe(true);
  });
});

describe("buildHierarchyFlowElements", () => {
  const TREE = [
    treeNode({ id: "root", title: "Revenue", depth: 0, children_hint: 2 }),
    treeNode({ id: "sub", title: "Sourcing cost", depth: 1, children_hint: 1, pending_n: 1 }),
    treeNode({ id: "leaf", title: "Payment terms", depth: 2 }),
    treeNode({ id: "sib", title: "Churn", depth: 1, children_hint: 3 }),
  ];

  it("emits parent→children edges and marks the focused node", () => {
    const { nodes, edges } = buildHierarchyFlowElements({
      tree: TREE,
      suggestions: [],
      collapsed: new Set(),
      focusedId: "sub",
    });
    expect(nodes).toHaveLength(4);
    expect(edges.map((e) => [e.source, e.target])).toEqual([
      ["h:root", "h:sub"],
      ["h:sub", "h:leaf"],
      ["h:root", "h:sib"],
    ]);
    const focused = nodes.find((n) => n.id === "h:sub")!;
    expect(focused.data.focused).toBe(true);
    expect(focused.data.pendingN).toBe(1);
    expect(focused.data.goTo).toBeNull(); // the focused row is inert
    const sib = nodes.find((n) => n.id === "h:sib")!;
    expect(sib.data.goTo).toBe("sib");
    expect(sib.data.deeper).toBe(3); // un-emitted children stay a hint
    expect(sib.columnIndex).toBe(1);
  });

  it("attaches suggested sub-goal ghosts under their parent and honours collapse", () => {
    const ghost = sug({
      sid: "1",
      type: "new_sub_goal",
      attach_goal_id: "sub",
      label: "dual-sourcing index",
    });
    const { nodes, edges } = buildHierarchyFlowElements({
      tree: TREE,
      suggestions: [ghost],
      collapsed: new Set(),
      focusedId: "sub",
    });
    const g = nodes.find((n) => n.type === "suggestedNode")!;
    expect(g.data.sids).toEqual(["S1"]);
    expect(g.data.goTo).toBe("sub");
    expect(edges.find((e) => e.target === g.id)).toMatchObject({
      source: "h:sub",
      variant: "attach",
    });
    const collapsed = buildHierarchyFlowElements({
      tree: TREE,
      suggestions: [ghost],
      collapsed: new Set(["sub"]),
      focusedId: "sub",
    });
    expect(collapsed.nodes.some((n) => n.type === "suggestedNode")).toBe(false);
    expect(collapsed.nodes.map((n) => n.id)).toEqual(["h:root", "h:sub", "h:sib"]);
  });
});
