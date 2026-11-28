// @vitest-environment jsdom
/**
 * Archive is the way out for a card that is itself obsolete — e.g. a stale
 * blocked card nobody should answer. The detail page offers it for every
 * live status behind a confirm; the PATCH is a column move, and the badge
 * flips to archived on the server's answer.
 */
import { act, cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects",
  useRouter: () => router,
}));

import { CardDetailView } from "@/components/projects/CardDetailView";
import type { ProjectCardDetail } from "@/types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  router.refresh.mockReset();
});

function card(over: Partial<ProjectCardDetail> = {}): ProjectCardDetail {
  return {
    id: "t_42",
    title: "Compile latest per-model price table",
    body: "Scan media files and build the table.",
    status: "blocked",
    assignee: "default",
    priority: 0,
    created_at: 1,
    started_at: null,
    completed_at: null,
    tenant: null,
    project_id: "prj_1",
    result: null,
    current_step_key: null,
    block_kind: "needs_input",
    latest_summary: "Approve the pending requests?",
    comments: [],
    ...over,
  } as ProjectCardDetail;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function calls(fetchMock: ReturnType<typeof vi.fn>) {
  return fetchMock.mock.calls.map((c) => {
    const [url, init] = c as [string, RequestInit];
    return {
      url,
      method: init.method,
      body: init.body ? JSON.parse(String(init.body)) : undefined,
    };
  });
}

const CARD_URL = "/api/projects/tender/cards/t_42";

describe("CardDetailView — archive a card", () => {
  it("offers Archive on a blocked card, and on one still waiting on approvals", () => {
    const approval = {
      key: "execute_code",
      label: "execute_code",
      detail: "python script",
      requested_at: 1,
    };
    for (const c of [card(), card({ pending_approvals: [approval] })]) {
      const view = render(<CardDetailView slug="tender" card={c} />);
      expect(view.getByRole("button", { name: "Archive" })).toBeTruthy();
      cleanup();
    }
  });

  it("asks first — cancelling leaves the card untouched", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const view = render(<CardDetailView slug="tender" card={card()} />);

    fireEvent.click(view.getByRole("button", { name: "Archive" }));
    const dialog = await view.findByRole("dialog");
    expect(dialog.textContent).toContain("Archive this card?");
    fireEvent.click(view.getByText("Cancel"));

    await waitFor(() => expect(view.queryByRole("dialog")).toBeNull());
    expect(fetchMock).not.toHaveBeenCalled();
    expect(view.getByText("blocked")).toBeTruthy();
  });

  it("confirming PATCHes the column move and the card leaves every action", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(json(200, { ...card(), status: "archived" }));
    vi.stubGlobal("fetch", fetchMock);
    const view = render(<CardDetailView slug="tender" card={card()} />);

    fireEvent.click(view.getByRole("button", { name: "Archive" }));
    const dialog = await view.findByRole("dialog");
    const confirm = Array.from(dialog.querySelectorAll("button")).find(
      (b) => b.textContent === "Archive",
    )!;
    await act(async () => {
      fireEvent.click(confirm);
    });

    expect(calls(fetchMock)).toEqual([
      { url: CARD_URL, method: "PATCH", body: { status: "archived" } },
    ]);
    await waitFor(() => expect(router.refresh).toHaveBeenCalled());
    expect(view.getByText("archived")).toBeTruthy();
    expect(view.queryByRole("button", { name: "Archive" })).toBeNull();
    expect(view.queryByLabelText("Answer the agent")).toBeNull();
  });

  it("a done or triage card offers Archive too — board cleanup, not just blocked", () => {
    for (const status of ["done", "triage", "todo"] as const) {
      const view = render(
        <CardDetailView slug="tender" card={card({ status, block_kind: null })} />,
      );
      expect(view.getByRole("button", { name: "Archive" })).toBeTruthy();
      cleanup();
    }
  });

  it("an archived card offers nothing, and a running one is stopped first", () => {
    const done = render(
      <CardDetailView slug="tender" card={card({ status: "archived", block_kind: null })} />,
    );
    expect(done.queryByRole("button", { name: "Archive" })).toBeNull();
    cleanup();

    const running = render(
      <CardDetailView slug="tender" card={card({ status: "running", block_kind: null })} />,
    );
    expect(running.queryByRole("button", { name: "Archive" })).toBeNull();
    expect(running.getByRole("button", { name: "Stop" })).toBeTruthy();
  });
});
