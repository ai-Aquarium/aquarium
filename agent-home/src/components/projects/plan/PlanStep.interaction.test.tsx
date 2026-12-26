// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/digest",
  useRouter: () => router,
}));

import { PlanStep } from "@/components/projects/plan/PlanStep";
import type { ProjectTabProps } from "@/components/projects/tabs/types";
import type { PlaybookRev, ProjectDetail, ProjectPlaybookResponse } from "@/types";

const rev = (n: number, over: Partial<PlaybookRev> = {}): PlaybookRev => ({
  project_id: "p1",
  rev: n,
  body: "plan",
  steps: [
    { key: "pull", title: "Pull the sales", body: "From the CRM.", assignee: "Data analyst", assignee_reason: "Has CRM access" },
    { key: "mail", title: "Email the digest", checkpoint: true, assignee: "Mailer" },
  ],
  active: n === 3 ? 1 : 0,
  created_by: "agent",
  created_at: 1_789_000_000,
  activated_at: 1_789_500_000,
  note: n === 3 ? "Reworded step 4" : null,
  ...over,
});

const PLAYBOOK: ProjectPlaybookResponse = {
  active: rev(3),
  revisions: [rev(3), rev(2)],
};

function props(over: Partial<ProjectTabProps> = {}): ProjectTabProps {
  return {
    project: {
      slug: "digest",
      name: "Digest",
      members: [],
      profiles: [],
      runs: [],
    } as unknown as ProjectDetail,
    board: null,
    playbook: PLAYBOOK,
    directives: null,
    doctor: null,
    callerUserId: "u1",
    canLead: true,
    readiness: [],
    runnable: true,
    onNavigate: vi.fn(),
    onChangeRequest: vi.fn(),
    ...over,
  };
}

function stubChanges(changes: unknown[] = [], runs: unknown[] = []) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/changes")) {
        return new Response(JSON.stringify({ changes, runs }), { status: 200 });
      }
      return new Response("not found", { status: 404 });
    }),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("PlanStep", () => {
  it("names the person who made a version, not their user id", async () => {
    stubChanges();
    const mine = rev(3, { created_by: "u9" });
    render(
      <PlanStep
        {...props({ playbook: { active: mine, revisions: [mine, rev(2)] }, people: { u9: "Leo Lau" } })}
      />,
    );
    expect(screen.getByText(/Created by Leo Lau/)).toBeTruthy();
    expect(screen.queryByText(/u9/)).toBeNull();
  });

  it("shows a viewer the typical time on each step that has history", () => {
    stubChanges();
    const base = props({ canLead: false });
    const key = PLAYBOOK.active!.steps![0].key;
    const project = {
      ...base.project,
      step_hints: { [key]: { median_duration_seconds: 240, samples: 3 } },
    };
    render(<PlanStep {...base} project={project} />);
    expect(screen.getAllByText("typical ~4m")).toHaveLength(1);
  });

  it("renders the toolbar, step rows with why/approval, and the rail", async () => {
    stubChanges();
    render(<PlanStep {...props()} />);
    expect(screen.getByText("Plan")).toBeTruthy();
    // step rows: title, body, assignee pill, why, needs-approval
    expect(screen.getByText("Pull the sales")).toBeTruthy();
    expect(screen.getByText("Data analyst")).toBeTruthy();
    expect(screen.getByText(/Why: Has CRM access/)).toBeTruthy();
    expect(screen.getByText("Needs approval")).toBeTruthy();
    // rail: v3 Current (header pill + rail row both render it), v2
    expect(screen.getAllByText("v3").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Reworded step 4/)).toBeTruthy();
    await waitFor(() => expect(screen.getByText("Versions")).toBeTruthy());
  });

  it("switches to the v2 → v3 diff", async () => {
    stubChanges();
    render(<PlanStep {...props()} />);
    fireEvent.click(screen.getByRole("tab", { name: /Diff v2 → v3/ }));
    await waitFor(() =>
      expect(screen.getByText(/The plan stays the same|added|changed|removed/)).toBeTruthy(),
    );
  });

  it("shows the out-of-date banner when requirements changed after activation", async () => {
    stubChanges(
      [{ id: "c1", body: "New rule", author_user_id: "yan", created_at: 1_800_000_000 }],
      [{ run_no: 6, playbook_rev: 3 }, { run_no: 7, playbook_rev: 3 }],
    );
    render(<PlanStep {...props()} />);
    await waitFor(() => expect(screen.getByTestId("plan-stale-banner")).toBeTruthy());
    // USED BY groups runs by pinned rev
    await waitFor(() => expect(screen.getByText(/R6, R7 used v3/)).toBeTruthy());
  });

  it("offers Make active on a drafted plan when none is active", async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (init?.method === "POST") calls.push(url);
        if (url.endsWith("/changes")) return new Response(JSON.stringify({ changes: [], runs: [] }), { status: 200 });
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }),
    );
    const draft = rev(1, { active: 0, activated_at: null, base_rev: 0, note: "drafted by the agent" });
    render(<PlanStep {...props({ playbook: { active: null, revisions: [draft] } })} />);
    const banner = screen.getByTestId("plan-proposal-banner");
    expect(banner.textContent).toMatch(/Plan v1 is drafted but not active yet/);
    expect(screen.getByText("Pull the sales")).toBeTruthy();
    expect(screen.queryByText(/No plan yet/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Make active/ }));
    await waitFor(() => expect(calls.some((u) => u.endsWith("/api/projects/digest/playbook/1/activate"))).toBe(true));
  });

  it("offers Approve plan & start Run 1 on a first drafted plan when the project has never run", async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (init?.method === "POST") calls.push(url);
        if (url.endsWith("/changes")) return new Response(JSON.stringify({ changes: [], runs: [] }), { status: 200 });
        if (url.endsWith("/playbook/draft")) return new Response(JSON.stringify({ status: "idle" }), { status: 200 });
        return new Response(JSON.stringify({ rev: 1, run: { run_no: 1 }, started: true }), { status: 200 });
      }),
    );
    const draft = rev(1, { active: 0, activated_at: null, base_rev: 0, note: "drafted by the agent" });
    const base = props();
    render(
      <PlanStep
        {...props({
          project: { ...base.project, status: "planning", runs: [] },
          playbook: { active: null, revisions: [draft] },
        })}
      />,
    );
    const banner = screen.getByTestId("plan-proposal-banner");
    expect(banner.textContent).toMatch(/Plan v1 is drafted but not active yet/);
    expect(screen.queryByRole("button", { name: /Make active/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Approve plan & start Run 1" }));
    await waitFor(() =>
      expect(calls.some((u) => u.endsWith("/api/projects/digest/playbook/1/first-run"))).toBe(true),
    );
  });

  it("shows a non-lead the drafted plan without Make active", () => {
    stubChanges();
    const draft = rev(1, { active: 0, activated_at: null });
    render(<PlanStep {...props({ canLead: false, playbook: { active: null, revisions: [draft] } })} />);
    expect(screen.getByTestId("plan-proposal-banner").textContent).toMatch(/A project lead makes it active/);
    expect(screen.queryByRole("button", { name: /Make active/ })).toBeNull();
  });

  it("shows a spinner and time estimate while drafting and refreshes automatically when done", async () => {
    router.refresh.mockClear();
    vi.useFakeTimers();
    try {
      let polls = 0;
      vi.stubGlobal(
        "fetch",
        vi.fn(async (input: RequestInfo | URL) => {
          const url = String(input);
          if (url.endsWith("/changes")) {
            return new Response(JSON.stringify({ changes: [], runs: [] }), { status: 200 });
          }
          if (url.endsWith("/playbook/draft")) {
            polls++;
            return new Response(
              JSON.stringify(polls === 1 ? { status: "running" } : { status: "done", rev: 1 }),
              { status: 200 },
            );
          }
          return new Response(JSON.stringify({}), { status: 200 });
        }),
      );
      render(<PlanStep {...props({ playbook: { active: null, revisions: [] } })} />);
      await vi.advanceTimersByTimeAsync(10);
      expect(screen.getByText(/The agent is writing the plan/)).toBeTruthy();
      expect(screen.getByText(/30–60 seconds/)).toBeTruthy();
      expect(document.querySelector('[data-component="WritingSpinner"]')).toBeTruthy();
      expect(router.refresh).not.toHaveBeenCalled();

      await vi.advanceTimersByTimeAsync(2100);
      expect(router.refresh).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("refreshes when opening Plan after a background draft already finished with an unseen rev", async () => {
    router.refresh.mockClear();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/playbook/draft")) {
          return new Response(JSON.stringify({ status: "done", rev: 9 }), { status: 200 });
        }
        return new Response(JSON.stringify({ changes: [], runs: [] }), { status: 200 });
      }),
    );
    render(<PlanStep {...props()} />);
    await waitFor(() => expect(router.refresh).toHaveBeenCalledTimes(1));
  });

  it("refreshes when opening Plan after the first draft already finished off-tab (empty revisions)", async () => {
    router.refresh.mockClear();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/playbook/draft")) {
          return new Response(JSON.stringify({ status: "done", rev: 1 }), { status: 200 });
        }
        return new Response(JSON.stringify({ changes: [], runs: [] }), { status: 200 });
      }),
    );
    render(<PlanStep {...props({ playbook: { active: null, revisions: [] } })} />);
    await waitFor(() => expect(router.refresh).toHaveBeenCalledTimes(1));
  });
});
