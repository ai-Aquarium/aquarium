// @vitest-environment jsdom
/** Goal Atlas page shell: hero badges, tree re-scope + collapse, the FILTER
 * strip's math, and the decision list (empty + suggestion rows). */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const replaceMock = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: vi.fn(), refresh: vi.fn() }),
}));

import { AtlasClient } from "@/components/atlas/AtlasClient";
import type { GoalAtlasEdge, GoalAtlasPayload } from "@/types";

afterEach(() => {
  cleanup();
  replaceMock.mockClear();
});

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

function payload(over: Partial<GoalAtlasPayload> = {}): GoalAtlasPayload {
  return {
    goal: {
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
    },
    metrics: [
      {
        name: "unit cost",
        value: 120,
        target: 100,
        unit: "USD",
        direction: "at_most",
        primary: true,
        state: "in_progress",
      },
      {
        name: "suppliers",
        value: 3,
        target: null,
        unit: "",
        direction: "at_least",
        primary: false,
        state: "unmeasured",
      },
      {
        name: "savings",
        value: 9,
        target: 8,
        unit: "%",
        direction: "at_least",
        primary: false,
        state: "achieved",
      },
    ],
    tree: [
      { id: "root", title: "Revenue", score: 58, depth: 0, children_hint: 2, pending_n: 0 },
      { id: "sub", title: "Sourcing cost", score: 42, depth: 1, children_hint: 1, pending_n: 1 },
      { id: "leaf", title: "Payment terms", score: null, depth: 2, children_hint: 0, pending_n: 0 },
      { id: "sib", title: "Churn", score: 70, depth: 1, children_hint: 3, pending_n: 0 },
    ],
    edges: {
      projects: [
        edge({ ref: "supplier-negotiation", run_count: 8 }),
        edge({ ref: "price-audit" }),
      ],
      skills: [edge({ ref: "neg-skill", kind: "skill" })],
      data: [edge({ ref: "legacy-csv", kind: "data", evidence: { locked: true } })],
      agents: [
        edge({ ref: "growth", kind: "agent" }),
        edge({ ref: "ops", kind: "agent" }),
      ],
    },
    agents: [
      { profile: "growth", runs: 8, delta: 2.1, share: 0.8 },
      { profile: "ops", runs: 2, delta: null, share: 0.2 },
    ],
    suggestions: [],
    versions: [],
    ...over,
  };
}

const SUGGESTIONS = [
  {
    sid: "1",
    type: "new_sub_goal",
    status: "suggested",
    attach_goal_id: "sub",
    attach_ref: null,
    label: "dual-sourcing index",
    evidence: "Coverage gap: no sub-goal tracks supplier risk",
    confidence: 0.6,
    level: 2,
  },
  {
    sid: "3",
    type: "link_project",
    status: "suggested",
    attach_goal_id: "leaf",
    attach_ref: "supplier-negotiation",
    label: "Link supplier-negotiation",
    evidence: "8 runs under the sibling project",
    confidence: 0.9,
    level: 2,
  },
  {
    sid: "5",
    type: "bind_playbook",
    status: "suggested",
    attach_goal_id: "sub",
    attach_ref: "pb-v9",
    label: "Bind pb-v9",
    evidence: "outcome lift on similar goals",
    confidence: 0.7,
    level: 1,
  },
];

describe("AtlasClient", () => {
  it("renders the hero: title, MEASURABLE pill, source chip and metric state badges", () => {
    render(<AtlasClient payload={payload()} />);
    const hero = screen.getByRole("region", { name: "Sourcing cost" });
    expect(within(hero).getByText("Sourcing cost")).toBeTruthy();
    expect(within(hero).getByText("Measurable")).toBeTruthy();
    expect(within(hero).getByText("Source: manual")).toBeTruthy();
    // Metric state badges: PRIMARY + in-progress, NEEDS TARGET, ACHIEVED.
    expect(within(hero).getByText("Primary")).toBeTruthy();
    expect(within(hero).getByText("In progress")).toBeTruthy();
    expect(within(hero).getByText("Needs target")).toBeTruthy();
    expect(within(hero).getByText("Achieved")).toBeTruthy();
    // Score ring shows the rolled-up score.
    expect(within(hero).getByLabelText("Rolled-up score").textContent).toContain("42");
  });

  it("marks the focused goal VIEWING and re-scopes on a tree row click", () => {
    render(<AtlasClient payload={payload()} agent="growth" />);
    const nav = screen.getByRole("region", { name: "Goal hierarchy" });
    expect(within(nav).getByText("Viewing")).toBeTruthy();
    // The pending badge on the focused row, and the un-emitted `+N deeper` on Churn.
    expect(within(nav).getByText("1")).toBeTruthy();
    expect(within(nav).getByText("+3 deeper")).toBeTruthy();
    // Clicking the sibling row re-scopes, preserving ?agent=.
    fireEvent.click(within(nav).getByRole("button", { name: "Churn" }));
    expect(replaceMock).toHaveBeenCalledWith("/goals/sib/atlas?agent=growth");
  });

  it("collapses an emitted subtree locally", () => {
    render(<AtlasClient payload={payload()} />);
    const nav = screen.getByRole("region", { name: "Goal hierarchy" });
    expect(within(nav).queryByText("Payment terms")).toBeTruthy();
    fireEvent.click(within(nav).getByTitle("Collapse Sourcing cost"));
    expect(within(nav).queryByText("Payment terms")).toBeNull();
    // Chevrons on un-emitted subtrees re-scope instead.
    fireEvent.click(within(nav).getByTitle("Expand Churn"));
    expect(replaceMock).toHaveBeenCalledWith("/goals/sib/atlas");
  });

  it("filter math: unchecking a kind drops it to a placeholder and updates the count", async () => {
    render(<AtlasClient payload={payload()} />);
    // 4 p/s/d edges, locked off by default → showing 3 of 4 · 1 filtered.
    expect(screen.getByText("showing 3 of 4 · 1 filtered")).toBeTruthy();
    // Placeholder nodes keep their slot on the React Flow canvas.
    expect(await screen.findByText("legacy-csv — filtered out")).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: /projects/ }));
    expect(screen.getByText("showing 1 of 4 · 3 filtered")).toBeTruthy();
    expect(await screen.findByText("supplier-negotiation — filtered out")).toBeTruthy();
    // And locked back on reveals the locked node.
    fireEvent.click(screen.getByRole("checkbox", { name: /locked/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /projects/ }));
    expect(screen.getByText("showing 4 of 4 · 0 filtered")).toBeTruthy();
    expect(await screen.findByText("legacy-csv")).toBeTruthy();
  });

  it("renders the decision list's empty state and live suggestion rows", async () => {
    const { rerender } = render(<AtlasClient payload={payload()} />);
    expect(screen.getByText(/No pending suggestions/)).toBeTruthy();

    rerender(<AtlasClient payload={payload({ suggestions: SUGGESTIONS })} />);
    const list = screen.getByRole("region", { name: "Needs your decision" });
    const rows = list.querySelectorAll('[data-component="AtlasDecisionRow"]');
    expect(rows).toHaveLength(3);
    // S# chip, typed chip, at-target and confidence on the edge row.
    const edge = list.querySelector('[data-sid="3"]')!;
    expect(edge.textContent).toContain("S3");
    expect(edge.textContent).toContain("Link project");
    expect(edge.textContent).toContain("at supplier-negotiation");
    expect(edge.textContent).toContain("90% confidence");
    // Activate/Decline are live (PR6) — DecisionList.test drives the POSTs.
    const activate = within(edge as HTMLElement).getByRole("button", { name: "Activate" });
    expect(activate.getAttribute("disabled")).toBeNull();
    expect(within(edge as HTMLElement).getByRole("button", { name: "Decline" })).toBeTruthy();
    // GO ▸ re-scopes to the attach goal.
    fireEvent.click(within(edge as HTMLElement).getByRole("button", { name: /GO/ }));
    expect(replaceMock).toHaveBeenCalledWith("/goals/leaf/atlas");
    // The structural ghost also lands in the tree under its parent.
    const nav = screen.getByRole("region", { name: "Goal hierarchy" });
    const ghost = nav.querySelector('[data-component="AtlasTreeGhost"]');
    expect(ghost?.textContent).toContain("dual-sourcing index");
    expect(ghost?.textContent).toContain("S1");
    // The unmatched playbook suggestion lands as a ghost node in the graph
    // (the same label sits in the decision list, so scope to the ghost node;
    // waiting for it also covers the async ELK layout).
    await waitFor(() =>
      expect(
        document.querySelector('[data-component="AtlasGhostEdge"]'),
      ).not.toBeNull(),
    );
    const ghostEdge = document.querySelector('[data-component="AtlasGhostEdge"]')!;
    expect(ghostEdge.getAttribute("data-sid")).toBe("5");
    expect(ghostEdge.textContent).toContain("Bind pb-v9");
    // The link suggestion matches an existing project node → S# badge on it.
    const matched = document.querySelector(
      '[data-component="AtlasResourceNode"][data-ref="supplier-negotiation"]',
    );
    expect(within(matched as HTMLElement).getByText("S3")).toBeTruthy();
  });

  it("renders the agents rail live and the versions stub", () => {
    render(<AtlasClient payload={payload()} />);
    const agents = screen.getByRole("region", { name: "Agents on this goal" });
    expect(within(agents).getByText("growth")).toBeTruthy();
    expect(within(agents).getByText("Δ +2.1")).toBeTruthy();
    const versions = screen.getByRole("region", { name: "Graph versions" });
    expect(within(versions).getByText(/PR7/)).toBeTruthy();
  });

  it("the hierarchy graph mode draws the tree on the React Flow canvas", async () => {
    render(<AtlasClient payload={payload()} />);
    fireEvent.click(screen.getByRole("tab", { name: /Graph/ }));
    const nav = screen.getByRole("region", { name: "Goal hierarchy" });
    const canvas = await within(nav).findByText("Payment terms");
    expect(canvas.closest(".react-flow")).not.toBeNull();
    // Focused goal carries the VIEWING marker; other rows re-scope on click.
    const focused = nav.querySelector('[data-component="AtlasGoalNode"][data-focused]');
    expect(focused?.textContent).toContain("Sourcing cost");
    fireEvent.click(
      await within(nav).findByRole("button", { name: /Churn/ }),
    );
    expect(replaceMock).toHaveBeenCalledWith("/goals/sib/atlas");
  });
});
