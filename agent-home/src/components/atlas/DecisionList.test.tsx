// @vitest-environment jsdom
/** Decision list Activate/Decline (PR6): optimistic removal, the confirm +
 * name-prompt detours, and inline failure keeping the row. */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DecisionList } from "@/components/atlas/DecisionList";
import type { AtlasSuggestion } from "@/components/atlas/atlas-model";

const fetchMock = vi.hoisted(() => vi.fn());
const refreshMock = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: refreshMock, push: vi.fn(), replace: vi.fn() }),
}));

afterEach(() => {
  cleanup();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

function suggestion(over: Partial<AtlasSuggestion>): AtlasSuggestion {
  return {
    sid: "3",
    type: "link_project",
    status: "suggested",
    attach_goal_id: "sub",
    attach_ref: "supplier-negotiation",
    label: "supplier-negotiation",
    evidence: "",
    confidence: 0.9,
    level: null,
    ...over,
  };
}

function okResponse() {
  return Promise.resolve(
    new Response(
      JSON.stringify({ sid: "3", status: "active", detail: {} }),
      { status: 200, headers: { "content-type": "application/json" } },
    ),
  );
}

function renderList(suggestions: AtlasSuggestion[]) {
  return render(
    <DecisionList
      goalId="sub"
      suggestions={suggestions}
      treeById={new Map()}
      onGo={vi.fn()}
    />,
  );
}

describe("DecisionList decisions", () => {
  it("activate POSTs the decision and removes the row", async () => {
    vi.stubGlobal("fetch", fetchMock.mockImplementation(okResponse));
    renderList([
      suggestion({ sid: "3" }),
      suggestion({ sid: "7", label: "other", attach_ref: "other" }),
    ]);

    const row = screen.getAllByRole("listitem")[0];
    fireEvent.click(within(row).getByRole("button", { name: "Activate" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/goals/sub/atlas/suggestions/3/activate");
    expect(init.method).toBe("POST");
    // The decided row leaves the list; the pending one stays.
    await waitFor(() =>
      expect(screen.getAllByRole("listitem")).toHaveLength(1),
    );
    expect(screen.getByText("other")).toBeTruthy();
  });

  it("decline POSTs the tombstone and removes the row", async () => {
    vi.stubGlobal("fetch", fetchMock.mockImplementation(okResponse));
    renderList([suggestion({ sid: "3" })]);

    fireEvent.click(screen.getByRole("button", { name: "Decline" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock.mock.calls[0][0]).toBe(
      "/api/goals/sub/atlas/suggestions/3/decline",
    );
    await waitFor(() =>
      expect(screen.getByText("No pending suggestions.")).toBeTruthy(),
    );
  });

  it("a failed decision keeps the row and shows the server's detail", async () => {
    vi.stubGlobal(
      "fetch",
      fetchMock.mockImplementation(() =>
        Promise.resolve(
          new Response(JSON.stringify({ detail: "already declined" }), {
            status: 409,
            headers: { "content-type": "application/json" },
          }),
        ),
      ),
    );
    renderList([suggestion({ sid: "3" })]);

    fireEvent.click(screen.getByRole("button", { name: "Activate" }));

    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect(screen.getByRole("alert").textContent).toContain("already declined");
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });

  it("bind_playbook confirms before activating, and cancel posts nothing", async () => {
    vi.stubGlobal("fetch", fetchMock.mockImplementation(okResponse));
    renderList([suggestion({ sid: "5", type: "bind_playbook", attach_ref: "pb#rev2" })]);

    fireEvent.click(screen.getByRole("button", { name: "Activate" }));
    // The confirm dialog opens; nothing is posted while it is open.
    const dialog = await screen.findByRole("dialog");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(dialog.textContent).toContain("pb#rev2");

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).toBeNull(),
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("new_metric asks for the metric name and sends it in the body", async () => {
    vi.stubGlobal("fetch", fetchMock.mockImplementation(okResponse));
    renderList([suggestion({ sid: "1", type: "new_metric", attach_ref: null })]);

    fireEvent.click(screen.getByRole("button", { name: "Activate" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByRole("textbox"), {
      target: { value: "unit cost" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Activate" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const body = JSON.parse(fetchMock.mock.calls[0][1].body as string);
    expect(body.name).toBe("unit cost");
    await waitFor(() =>
      expect(screen.getByText("No pending suggestions.")).toBeTruthy(),
    );
  });

  it("Evaluate now spawns the pass, polls until it exits, then refreshes", async () => {
    fetchMock.mockImplementation((url) => {
      const u = String(url);
      const body = u.endsWith("/status")
        ? { name: "goal-suggest", running: false, exit_code: 0, pid: 1, lines: [] }
        : { ok: true, name: "goal-suggest", pid: 1 };
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    renderList([suggestion({ sid: "3" })]);

    fireEvent.click(screen.getByRole("button", { name: "Evaluate now" }));

    await waitFor(() => expect(refreshMock).toHaveBeenCalled(), {
      timeout: 8000,
    });
    const [spawnUrl, spawnInit] = fetchMock.mock.calls[0];
    expect(spawnUrl).toBe("/api/goals/atlas/suggest-run");
    expect((spawnInit as RequestInit).method).toBe("POST");
    expect(
      screen.getByText("Pass complete — suggestions refreshed."),
    ).toBeTruthy();
  });
});
