// @vitest-environment jsdom
/** Goal Atlas page shell: hero badges, tree re-scope + collapse, the FILTER
 * strip's math, and the decision list (empty + suggestion rows). */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const replaceMock = vi.hoisted(() => vi.fn());
const refreshMock = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: vi.fn(), refresh: refreshMock }),
}));

import { AtlasClient } from "@/components/atlas/AtlasClient";
import type { GoalAtlasEdge, GoalAtlasPayload } from "@/types";

afterEach(() => {
  cleanup();
  replaceMock.mockClear();
  refreshMock.mockClear();
  vi.restoreAllMocks();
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

const VERSIONS = [
  {
    version: 2,
    scope: "goal:sub",
    actor: "leo",
    at: "2026-12-05T10:00:00+00:00",
    score: 42,
    added: 2,
    removed: 0,
    changed: 1,
    restored_from: null,
    current: true,
  },
  {
    version: 1,
    scope: "goal:sub",
    actor: "leo",
    at: "2026-12-04T10:00:00+00:00",
    score: 40,
    added: 3,
    removed: 1,
    changed: 0,
    restored_from: null,
    current: false,
  },
];

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

/** A `GET …/atlas/versions/{v}` row — v1's snapshot predates `neg-skill`
 * and still carries `old-project` (both edges the tests diff against live). */
function versionDetail(over: Record<string, unknown> = {}) {
  return {
    goal_id: "sub",
    version: 1,
    scope: "goal:sub",
    actor: "leo",
    at: "2026-12-04T10:00:00+00:00",
    snapshot: {
      goal: { id: "sub", title: "Sourcing cost", score: 40, primary_metric: "unit cost" },
      metrics: [],
      edges: {
        projects: [edge({ ref: "old-project" })],
        skills: [],
        data: [],
        agents: [],
        playbooks: [],
      },
    },
    delta: { added: [], removed: [], changed: [] },
    ...over,
  };
}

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

  it("filter math: unchecking a kind hides its nodes and updates the count", async () => {
    render(<AtlasClient payload={payload()} />);
    // 4 p/s/d edges, locked off by default → showing 3 of 4 · 1 filtered.
    expect(screen.getByText("showing 3 of 4 · 1 filtered")).toBeTruthy();
    // Filtered-out rows draw nothing — no ghost placeholder on canvas.
    expect(screen.queryByText(/filtered out/)).toBeNull();
    expect(screen.queryByText("legacy-csv")).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: /projects/ }));
    expect(screen.getByText("showing 1 of 4 · 3 filtered")).toBeTruthy();
    expect(screen.queryByText("supplier-negotiation")).toBeNull();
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

  it("renders the agents rail live and the versions rail empty state", () => {
    render(<AtlasClient payload={payload()} />);
    const agents = screen.getByRole("region", { name: "Agents on this goal" });
    expect(within(agents).getByText("growth")).toBeTruthy();
    expect(within(agents).getByText("Δ +2.1")).toBeTruthy();
    const versions = screen.getByRole("region", { name: "Graph versions" });
    expect(within(versions).getByText(/No versions yet/)).toBeTruthy();
  });

  it("renders live version rows: vN, delta summary, actor, current", () => {
    render(<AtlasClient payload={payload({ versions: VERSIONS })} />);
    const rail = screen.getByRole("region", { name: "Graph versions" });
    const rows = rail.querySelectorAll('[data-component="AtlasVersionRow"]');
    expect(rows).toHaveLength(2);
    const [v2, v1] = rows;
    // Newest first; the newest carries CURRENT, the older one gets restore.
    expect(v2.textContent).toContain("v2");
    expect(v2.textContent).toContain("+2 −0 · Δ1");
    expect(v2.textContent).toContain("current");
    expect(v2.textContent).toContain("leo");
    expect(within(v2 as HTMLElement).queryByRole("button", { name: "restore" })).toBeNull();
    expect(v1.textContent).toContain("v1");
    expect(v1.textContent).toContain("+3 −1 · Δ0");
    expect(within(v1 as HTMLElement).getByRole("button", { name: "restore" })).toBeTruthy();
    // The toolbar picker lists every version plus the latest-live option.
    const select = screen.getByRole("combobox", { name: "Graph version" });
    expect(within(select).getAllByRole("option")).toHaveLength(3);
  });

  it("view swaps the canvas to the fetched snapshot, read-only, and back", async () => {
    const detail = versionDetail();
    const spy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(jsonResponse(detail));
    render(
      <AtlasClient payload={payload({ versions: VERSIONS, suggestions: SUGGESTIONS })} />,
    );

    const rail = screen.getByRole("region", { name: "Graph versions" });
    const v1 = rail.querySelector('[data-version="1"]') as HTMLElement;
    fireEvent.click(within(v1).getByRole("button", { name: "view" }));

    // The banner arrives once the BFF GET resolves; decisions are suppressed
    // (a recorded snapshot takes none) and the canvas draws the snapshot's
    // edge set, not the live one.
    expect(await screen.findByText("viewing v1 — read only")).toBeTruthy();
    expect(spy).toHaveBeenCalledWith("/api/goals/sub/atlas/versions/1");
    expect(screen.queryByRole("region", { name: "Needs your decision" })).toBeNull();
    expect(await screen.findByText("old-project")).toBeTruthy();
    expect(screen.queryByText("supplier-negotiation")).toBeNull();
    // The version picker reads the open version; Exit view returns to live.
    fireEvent.click(screen.getByRole("button", { name: "Exit view" }));
    await waitFor(() =>
      expect(screen.queryByText(/viewing v\d/)).toBeNull(),
    );
    expect(await screen.findByText("supplier-negotiation")).toBeTruthy();
  });

  it("⇄ on a rail row overlays the since-vN delta on the live canvas", async () => {
    // v1's snapshot lacks `neg-skill` (added since) and has `old-project`
    // (removed since) — the client diffs snapshot vs the live payload edges.
    const detail = versionDetail();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(detail));
    render(<AtlasClient payload={payload({ versions: VERSIONS })} />);

    const rail = screen.getByRole("region", { name: "Graph versions" });
    const v1 = rail.querySelector('[data-version="1"]') as HTMLElement;
    fireEvent.click(within(v1).getByRole("button", { name: "⇄" }));

    expect(
      await screen.findByText("⇄ since v1 — overlaid on the live graph"),
    ).toBeTruthy();
    // The NEW tag lands on the skill node added since v1 (the canvas lays
    // out asynchronously under ELK — wait for the node) …
    await waitFor(() => {
      const skill = document.querySelector(
        '[data-component="AtlasResourceNode"][data-ref="neg-skill"]',
      );
      expect(skill).not.toBeNull();
      expect(within(skill as HTMLElement).getByText("NEW")).toBeTruthy();
    });
    // … and the strike-through ghost node marks what v1 had that live lost.
    expect(await screen.findByText("old-project")).toBeTruthy();
    // Toggling the same row's ⇄ clears the overlay.
    fireEvent.click(within(v1).getByRole("button", { name: "⇄" }));
    await waitFor(() =>
      expect(screen.queryByText(/⇄ since v\d/)).toBeNull(),
    );
  });

  it("toolbar ⇄ Compare overlays the latest version's own stepwise delta", async () => {
    const detail = versionDetail({
      delta: {
        added: [{ kind: "skill", ref: "neg-skill" }],
        removed: [],
        changed: [],
      },
    });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(detail));
    render(<AtlasClient payload={payload({ versions: VERSIONS })} />);

    fireEvent.click(screen.getByRole("button", { name: "⇄ Compare" }));
    const banner = await screen.findByText(/⇄ since v2/);
    fireEvent.click(
      within(banner.closest('[data-component="AtlasCompareBanner"]') as HTMLElement)
        .getByRole("button", { name: "Exit compare" }),
    );
    await waitFor(() => expect(screen.queryByText(/⇄ since v\d/)).toBeNull());
  });

  it("restore confirms, POSTs the copy-forward, and refreshes the payload", async () => {
    const spy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(jsonResponse({ goal_id: "sub", version: 3, restored_from: 1 }));
    render(<AtlasClient payload={payload({ versions: VERSIONS })} />);

    const rail = screen.getByRole("region", { name: "Graph versions" });
    const v1 = rail.querySelector('[data-version="1"]') as HTMLElement;
    fireEvent.click(within(v1).getByRole("button", { name: "restore" }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Restore v1?");
    expect(dialog.textContent).toContain("copied forward");
    fireEvent.click(within(dialog).getAllByRole("button", { name: "restore" })[0]);

    await waitFor(() =>
      expect(spy).toHaveBeenCalledWith(
        "/api/goals/sub/atlas/versions/1/restore",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    await waitFor(() => expect(refreshMock).toHaveBeenCalled());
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
