// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

import { WorkQueueView } from "@/components/queue/WorkQueueView";
import { I18nProvider } from "@/i18n/client";
import { loadMessages } from "@/i18n/load";
import type { WorkQueueSnapshot } from "@/types";

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const MESSAGES = loadMessages("en");

function renderQueue(
  initialSnapshot: WorkQueueSnapshot | null,
  initialError: string | null = null,
) {
  return render(
    <I18nProvider locale="en" messages={MESSAGES}>
      <WorkQueueView initialSnapshot={initialSnapshot} initialError={initialError} />
    </I18nProvider>,
  );
}

function makeSnapshot(overrides: Partial<WorkQueueSnapshot> = {}): WorkQueueSnapshot {
  return {
    enabled: true,
    capacity: 4,
    aging_minutes: 5,
    role_priority: { owner: 1, admin: 2, member: 3, viewer: 4 },
    system_priority: 5,
    counts: { running: 4, waiting: 2, longest_wait_s: 318 },
    running: [
      {
        id: "r-1",
        kind: "chat",
        title: "Q3 board summary",
        profile: "default",
        ref: { type: "chat", session_id: "sess-1" },
        user: { id: "u-owner", name: "Yan" },
        role: "owner",
        watched: true,
        priority: 1,
        started_at: "2026-04-17T10:00:00Z",
        running_s: 42,
      },
    ],
    waiting: [
      {
        id: "w-1",
        kind: "chat",
        title: "Draft vendor email",
        profile: "default",
        ref: { type: "chat", session_id: "sess-2" },
        user: { id: "u-mem", name: "Mei" },
        role: "member",
        watched: true,
        position: 1,
        priority: 3,
        effective_priority: 3,
        aged_levels: 0,
        priority_set_by: null,
        enqueued_at: "2026-04-17T10:02:00Z",
        waited_s: 75,
      },
      {
        id: "w-2",
        kind: "system",
        title: "Nightly memory compaction",
        profile: "ops",
        ref: { type: "system", name: "compaction" },
        user: null,
        role: null,
        watched: false,
        position: 2,
        priority: 5,
        effective_priority: 4,
        aged_levels: 1,
        priority_set_by: null,
        enqueued_at: "2026-04-17T09:57:00Z",
        waited_s: 318,
      },
    ],
    updated_at: "2026-04-17T10:03:00Z",
    ...overrides,
  };
}

describe("WorkQueueView", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("renders summary cards, running work, waiting work with aging note, and role defaults", () => {
    renderQueue(makeSnapshot());
    expect(screen.getAllByText("4 of 4").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("Q3 board summary").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Draft vendor email").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Nightly memory compaction").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/from 5 after 5 min waiting/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Priority by role").length).toBeGreaterThan(0);
  });

  it("renders empty state with Open Capacity link when nothing is waiting", () => {
    renderQueue(
      makeSnapshot({
        counts: { running: 0, waiting: 0, longest_wait_s: 0 },
        running: [],
        waiting: [],
      }),
    );
    expect(screen.getAllByText("Nothing is waiting").length).toBeGreaterThan(0);
    const links = screen.getAllByRole("link", { name: "Open Capacity" });
    expect(links[0].getAttribute("href")).toBe("/capacity");
  });

  it("renders initial error state with retry and technical details toggle", () => {
    renderQueue(null, "Upstream timeout");
    expect(screen.getByText("Couldn't load the queue")).toBeTruthy();
    expect(screen.queryByText("Upstream timeout")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show technical details" }));
    expect(screen.getByText("Upstream timeout")).toBeTruthy();
  });

  it("keeps the last good snapshot visible when a subsequent poll fails", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: async () => ({ error: "api_unreachable", detail: "Backend restarting" }),
    });
    vi.stubGlobal("fetch", fetchMock);

    renderQueue(makeSnapshot());
    expect(screen.getAllByText("Draft vendor email").length).toBeGreaterThan(0);

    await vi.advanceTimersByTimeAsync(5_000);
    expect(fetchMock).toHaveBeenCalledWith("/api/work-queue", { cache: "no-store" });
    expect(screen.getByText("Couldn't load the queue")).toBeTruthy();
    // Last good list stays rendered!
    expect(screen.getAllByText("Draft vendor email").length).toBeGreaterThan(0);
  });

  it("changes a waiting item's priority via the PrioritySheet and refreshes", async () => {
    const updated = makeSnapshot({
      waiting: [
        {
          ...makeSnapshot().waiting[0],
          priority: 1,
          effective_priority: 1,
        },
      ],
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ unit: updated.waiting[0] }) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => updated });
    vi.stubGlobal("fetch", fetchMock);

    renderQueue(makeSnapshot());
    const prioButtons = screen.getAllByTitle("Change priority for Draft vendor email");
    fireEvent.click(prioButtons[0]);

    // PrioritySheet opens; choose priority 1 and submit
    const radio1 = await screen.findByRole("radio", { name: /1 · Highest/i });
    fireEvent.click(radio1);
    fireEvent.click(screen.getByRole("button", { name: "Set priority 1" }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/work-queue/w-1/priority",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ priority: 1 }),
        }),
      );
    });
  });

  it("cancels a waiting item after ConfirmDialog confirmation", async () => {
    const updated = makeSnapshot({ waiting: [makeSnapshot().waiting[1]] });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ unit: makeSnapshot().waiting[0] }) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => updated });
    vi.stubGlobal("fetch", fetchMock);

    renderQueue(makeSnapshot());
    const cancelBtns = screen.getAllByRole("button", { name: "Cancel" });
    fireEvent.click(cancelBtns[0]);

    expect(screen.getByText("Cancel Mei's waiting request?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel request" }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/work-queue/w-1/cancel",
        expect.objectContaining({ method: "POST" }),
      );
    });
  });

  it("updates capacity via the stepper and PUT /api/work-queue/settings", async () => {
    const snap = makeSnapshot();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          enabled: true,
          capacity: 5,
          aging_minutes: 5,
          role_priority: snap.role_priority,
          system_priority: 5,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => makeSnapshot({ capacity: 5 }),
      });
    vi.stubGlobal("fetch", fetchMock);

    renderQueue(snap);
    const saveBtns = screen.getAllByRole("button", { name: "Save" }) as HTMLButtonElement[];
    expect(saveBtns.length).toBeGreaterThanOrEqual(2);
    expect(saveBtns[0].disabled).toBe(true);

    const incBtn = screen.getAllByRole("button", { name: "Increase runs at once" })[0];
    fireEvent.click(incBtn);
    expect(saveBtns[0].disabled).toBe(false);
    fireEvent.click(saveBtns[0]);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/work-queue/settings",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ max_running: 5 }),
        }),
      );
    });
  });

  it("shows an error without applying capacity when Save fails", async () => {
    const snap = makeSnapshot();
    const fetchMock = vi.fn().mockResolvedValueOnce({
      ok: false,
      status: 500,
      json: async () => ({ detail: "disk read-only" }),
    });
    vi.stubGlobal("fetch", fetchMock);

    renderQueue(snap);
    fireEvent.click(screen.getAllByRole("button", { name: "Increase runs at once" })[0]);
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeTruthy();
    });
    // Applied running summary still reflects original capacity 4.
    expect(screen.getAllByText("4 of 4").length).toBeGreaterThan(0);
  });

  it("renders Open links for running chat, card, and cron rows", () => {
    const snap = makeSnapshot({
      running: [
        {
          id: "r-chat",
          kind: "chat",
          title: "Running chat",
          profile: "default",
          ref: { type: "chat", session_id: "sess-r1" },
          user: { id: "u-1", name: "Yan" },
          role: "owner",
          watched: true,
          priority: 1,
          started_at: "2026-12-11T08:00:00Z",
          running_s: 20,
        },
        {
          id: "r-card",
          kind: "card",
          title: "Running card",
          profile: "finance",
          ref: { type: "card", project_id: "p-1", card_id: "c-2" },
          user: { id: "u-2", name: "Alex" },
          role: "admin",
          watched: false,
          priority: 2,
          started_at: "2026-12-11T08:00:00Z",
          running_s: 35,
        },
        {
          id: "r-cron",
          kind: "cron",
          title: "Running cron",
          profile: "ops",
          ref: { type: "cron", job_id: "job-7" },
          user: null,
          role: null,
          watched: false,
          priority: 5,
          started_at: "2026-12-11T08:00:00Z",
          running_s: 50,
        },
      ],
    });
    renderQueue(snap);
    const openLinks = screen.getAllByRole("link", { name: "Open" });
    const hrefs = openLinks.map((el) => el.getAttribute("href"));
    expect(hrefs).toContain("/chat?session=sess-r1");
    expect(hrefs).toContain("/projects/p-1/cards/c-2");
    expect(hrefs).toContain("/projects?schedule=set&job=job-7&profile=ops");
  });

  it("sends only changed default fields on Save defaults so unrelated edits are not overwritten", async () => {
    const snap = makeSnapshot();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          enabled: true,
          capacity: 4,
          aging_minutes: 10,
          role_priority: { owner: 1, admin: 2, member: 4, viewer: 4 },
          system_priority: 5,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () =>
          makeSnapshot({
            aging_minutes: 10,
            role_priority: { owner: 1, admin: 2, member: 4, viewer: 4 },
          }),
      });
    vi.stubGlobal("fetch", fetchMock);

    renderQueue(snap);
    const memberSelect = screen.getByLabelText("Member") as HTMLSelectElement;
    fireEvent.change(memberSelect, { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save defaults" }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/work-queue/settings",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ role_priority: { member: 4 } }),
        }),
      );
    });
  });
});
