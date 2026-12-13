// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/projects", useRouter: () => router }));

import {
  NOW,
  board,
  output,
  playbook,
  project,
  run,
} from "@/components/projects/dashboard/__fixtures__/dashboard";
import { JourneyBar } from "@/components/projects/dashboard/JourneyBar";
import {
  JOURNEY_HINT_DISMISSED,
  JOURNEY_HINT_PENDING,
  markJourneyHintPending,
} from "@/components/projects/dashboard/journeyHint";
import { nextAction } from "@/components/projects/dashboard/nextAction";
import type { ReadinessItem } from "@/components/projects/readiness";
import { HIGHLIGHT_MS, revealTarget } from "@/components/projects/revealTarget";
import type { ProjectDetail } from "@/types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  router.refresh.mockClear();
  window.localStorage.clear();
});

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const ITEM = (key: ReadinessItem["key"], ok: boolean, extra: Partial<ReadinessItem> = {}): ReadinessItem => ({
  key,
  label: key,
  ok,
  hint: `fix ${key}`,
  anchor: `?tab=${key}`,
  ...extra,
});

function Bar({
  p,
  readiness = [],
  canLead = true,
  canAct = true,
  onNavigate = vi.fn(),
  onReveal = vi.fn(),
}: {
  p: ProjectDetail;
  readiness?: ReadinessItem[];
  canLead?: boolean;
  canAct?: boolean;
  onNavigate?: (tab: string) => void;
  onReveal?: (item: ReadinessItem) => void;
}) {
  return (
    <JourneyBar
      project={p}
      action={nextAction(p, board(), readiness, playbook(), NOW, canLead)}
      readiness={readiness}
      canLead={canLead}
      canAct={canAct}
      onNavigate={onNavigate}
      onReveal={onReveal}
      onChangeRequest={vi.fn()}
    />
  );
}

const current = () => document.querySelector('[aria-current="step"] > span')?.textContent;

describe("JourneyBar", () => {
  it("highlights the current stop on the 5-stop track and offers exactly one primary button", () => {
    render(<Bar p={project()} />);
    expect(current()).toBe("Run 1");
    expect(screen.getAllByText(/^✓ /).map((n) => n.textContent)).toEqual([
      "✓ Brief",
      "✓ Questions",
      "✓ Plan",
    ]);
    const primary = document.getElementById("journey-primary")!;
    expect(primary.querySelectorAll("button, a")).toHaveLength(1);
    expect(primary.textContent).toBe("Start run");
  });

  it("never lets optional inputs take the primary button when the project is ready", () => {
    render(<Bar p={project({ links: {} })} />);
    expect(document.getElementById("journey-primary")!.textContent).toBe("Start run");
    expect(screen.queryByRole("button", { name: "Add inputs" })).toBeNull();
  });

  it("renders a live progress bar in the status header during a working run", () => {
    const runningProject = project({
      links: {},
      runs: [run({ run_no: 1, status: "running", started_at: NOW - 300, ended_at: null })],
    });
    const runBoard = board(
      { id: "c1", title: "Capture prices", status: "done", run_no: 1, assignee: null, priority: 1, body: null, created_at: NOW - 300, started_at: NOW - 300, completed_at: NOW - 180, tenant: null, project_id: "p1", result: null, current_step_key: "s1" },
      { id: "c2", title: "Build comparison PDF", status: "running", run_no: 1, assignee: null, priority: 1, body: null, created_at: NOW - 300, started_at: NOW - 180, completed_at: null, tenant: null, project_id: "p1", result: null, current_step_key: "s2" },
      { id: "c3", title: "Schedule Monday run", status: "ready", run_no: 1, assignee: null, priority: 1, body: null, created_at: NOW - 300, started_at: null, completed_at: null, tenant: null, project_id: "p1", result: null, current_step_key: "s3" },
      { id: "c4", title: "Email PDF", status: "todo", run_no: 1, assignee: null, priority: 1, body: null, created_at: NOW - 300, started_at: null, completed_at: null, tenant: null, project_id: "p1", result: null, current_step_key: "s4" },
    );
    render(
      <JourneyBar
        project={runningProject}
        action={nextAction(runningProject, runBoard, [], playbook(), NOW, true)}
        readiness={[]}
        canLead
        canAct
        onNavigate={vi.fn()}
        onReveal={vi.fn()}
        onChangeRequest={vi.fn()}
        compact
      />,
    );
    expect(screen.getByText("Run 1 · 38% · 1 of 4 steps done")).toBeTruthy();
    expect(screen.getByText(/Now: Build comparison PDF/)).toBeTruthy();
    const bar = screen.getByRole("progressbar", { name: "Run 1 progress" });
    expect(bar.getAttribute("aria-valuenow")).toBe("38");
  });

  it("Approve plan & start Run 1: double click sends one first-run POST, confirms, and advances", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json(200, { rev: 3, run: { run_no: 1 }, started: true }));
    vi.stubGlobal("fetch", fetchMock);
    const readiness = [ITEM("outputs", true), ITEM("status", false)];
    const planning = project({ status: "planning" });
    const r = render(<Bar p={planning} readiness={readiness} />);
    expect(current()).toBe("Plan");
    const button = screen.getByRole("button", { name: "Approve plan & start Run 1" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(await screen.findByRole("status", {}, { timeout: 5000 })).toHaveProperty(
      "textContent",
      "Plan approved and Run 1 started.",
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect([url, init.method]).toEqual(["/api/projects/mou-set/playbook/3/first-run", "POST"]);
    await waitFor(() => expect(router.refresh).toHaveBeenCalled());

    // The refreshed page: active and runnable. The stop moves to Run 1, the line stays.
    r.rerender(<Bar p={project()} readiness={[ITEM("outputs", true), ITEM("status", true)]} />);
    expect(current()).toBe("Run 1");
    expect(screen.getByRole("button", { name: "Start run" })).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("Plan approved and Run 1 started.");
  });

  it("Mark done shows in the bar when it is the next step", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json(200, { status: "done" }));
    vi.stubGlobal("fetch", fetchMock);
    render(<Bar p={project({ runs: [run()], outputs: [output({ status: "accepted" })] })} />);
    expect(current()).toBe("Review");
    fireEvent.click(screen.getByRole("button", { name: "Mark done" }));
    expect(await screen.findByRole("status", {}, { timeout: 5000 })).toHaveProperty("textContent", "Project marked done.");
    expect((fetchMock.mock.calls[0] as [string, RequestInit])[1].body).toBe(JSON.stringify({ status: "done" }));
  });

  it("guided readiness: the primary button reveals the field and the 5-stop track replaces N of 4 ready", () => {
    const onReveal = vi.fn();
    const onNavigate = vi.fn();
    const readiness = [
      ITEM("outputs", false, { tab: "outputs", target: "add-output" }),
      ITEM("profile", true),
      ITEM("plan", true),
      ITEM("status", false),
    ];
    render(<Bar p={project({ outputs: [], status: "planning" })} readiness={readiness} onReveal={onReveal} onNavigate={onNavigate} />);
    expect(current()).toBe("Brief");
    expect(screen.queryByText(/of 4 ready/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add an output" }));
    expect(onReveal).toHaveBeenCalledWith(readiness[0]);
    expect(onNavigate).not.toHaveBeenCalled();
  });

  it("shows a spinner and time estimate in the bar while the agent writes", () => {
    render(
      <JourneyBar
        project={project()}
        action={nextAction(project(), board(), [], playbook(), NOW, true)}
        readiness={[]}
        canLead
        canAct
        onNavigate={vi.fn()}
        onReveal={vi.fn()}
        onChangeRequest={vi.fn()}
        agentWriting="plan"
      />,
    );
    expect(screen.getByRole("status").textContent).toContain("writing the plan");
    expect(screen.getByRole("status").textContent).toContain("30–60s");
    expect(document.querySelector('[data-component="WritingSpinner"]')).toBeTruthy();
  });

  it("shows why the button is disabled instead of failing with a 403", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<Bar p={project()} canLead={false} canAct={false} />);
    const button = screen.getByRole("button", { name: "Start run" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText(/Viewers can't do this step/)).toBeTruthy();
    fireEvent.click(button);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("enforces lead-only permission on Approve plan & start Run 1", () => {
    render(
      <Bar
        p={project({ status: "planning" })}
        readiness={[ITEM("outputs", true), ITEM("status", false)]}
        canLead={false}
        canAct
      />,
    );
    const button = screen.getByRole("button", { name: "Approve plan & start Run 1" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText(/Only the project owner or a lead can do this step/)).toBeTruthy();
  });

  it("first-run hint: shown once after the wizard, gone for good when dismissed", () => {
    markJourneyHintPending("mou-set");
    const r = render(<Bar p={project()} />);
    expect(screen.getByRole("note").textContent).toContain("one button to press next");
    fireEvent.click(screen.getByRole("button", { name: "Got it" }));
    expect(screen.queryByRole("note")).toBeNull();
    expect(window.localStorage.getItem(JOURNEY_HINT_DISMISSED)).toBe("1");
    expect(window.localStorage.getItem(JOURNEY_HINT_PENDING)).toBeNull();
    markJourneyHintPending("other");
    expect(window.localStorage.getItem(JOURNEY_HINT_PENDING)).toBeNull();
    r.unmount();
    render(<Bar p={project()} />);
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("shows no hint for a project the wizard did not just create", () => {
    markJourneyHintPending("another-project");
    render(<Bar p={project()} />);
    expect(screen.queryByRole("note")).toBeNull();
  });
});

describe("revealTarget", () => {
  it("waits for the tab to render the field, focuses it and rings it for a moment", async () => {
    vi.useFakeTimers();
    revealTarget("add-output");
    const box = document.createElement("div");
    box.id = "add-output";
    const input = document.createElement("input");
    box.appendChild(input);
    document.body.appendChild(box);
    await act(async () => vi.advanceTimersByTime(60));
    expect(box.getAttribute("data-journey-highlight")).toBe("true");
    expect(document.activeElement).toBe(input);
    await act(async () => vi.advanceTimersByTime(HIGHLIGHT_MS));
    expect(box.hasAttribute("data-journey-highlight")).toBe(false);
    box.remove();
  });
});
