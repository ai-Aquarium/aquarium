// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/data/s1" }));

import { AdminQueries, adminOutcome } from "@/components/data/AdminQueries";
import type { AdminQuery } from "@/types/data";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function q(over: Partial<AdminQuery>): AdminQuery {
  return { id: "q", user_id: "leo", role: "owner", session_id: "", chat_id: null, chat_title: null, outcome: "ok", sql: "SELECT 1", reason: "", ms: 400, rows: 37, truncated: false, created_at: null, ...over };
}

function reply(queries: AdminQuery[], total = queries.length) {
  return new Response(JSON.stringify({ queries, total, keep_days: 365 }), { status: 200, headers: { "content-type": "application/json" } });
}

describe("AdminQueries", () => {
  it("maps every recorded outcome to one filter", () => {
    expect(["ok", "denied", "timeout", "blocked", "no_surface", "refused", "failed", "invalid"].map(adminOutcome)).toEqual(
      ["ran", "denied", "denied", "denied", "denied", "refused", "failed", "failed"]);
  });

  it("lists who asked, from which chat, the SQL and the outcome, and pages older ones", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(reply([q({ id: "a", session_id: "s1", chat_id: "s1b", chat_title: "Inbox this week" }), q({ id: "d", user_id: "sam", session_id: "s2" }), q({ id: "b", user_id: "sam", role: "member", outcome: "refused", sql: "SELECT count(*) FROM inbound_items" })], 4))
      .mockResolvedValueOnce(reply([q({ id: "c", outcome: "failed", reason: "permission denied for column payload" })], 4));
    render(<AdminQueries sourceId="s1" people={{ leo: "Leo", sam: "Sam" }} me="leo" />);
    expect(await screen.findByText("Leo (you) · owner")).toBeTruthy();
    expect(screen.getByText(/chat “Inbox this week”/)).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Open chat" }).map((a) => a.getAttribute("href"))).toEqual(["/chat?session=s1b"]);
    expect(screen.getByText("SELECT count(*) FROM inbound_items")).toBeTruthy();
    expect(screen.getByText(/Nothing was asked or run/)).toBeTruthy();
    expect(screen.getByText("Showing 3 of 4")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show older" }));
    expect(await screen.findByText("permission denied for column payload")).toBeTruthy();
    expect(String(fetchMock.mock.calls[1][0])).toBe("/api/data/sources/s1/admin-queries?offset=3");
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
  });

  it("filters by outcome and says when none match", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(reply([q({})])).mockResolvedValueOnce(reply([]));
    render(<AdminQueries sourceId="s1" people={{}} me="leo" />);
    await screen.findByText("SELECT 1");
    fireEvent.click(screen.getByRole("button", { name: "Denied" }));
    expect(await screen.findByText("None with this outcome.")).toBeTruthy();
    expect(String(fetchMock.mock.calls[1][0])).toBe("/api/data/sources/s1/admin-queries?outcome=denied");
    expect(screen.getByRole("button", { name: "Denied" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("shows the error with a retry instead of an empty list", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Only the box owner or an admin can see admin queries." }), { status: 403 }))
      .mockResolvedValueOnce(reply([q({})]));
    render(<AdminQueries sourceId="s1" people={{}} me="" />);
    expect(await screen.findByText(/Couldn't load admin queries/)).toBeTruthy();
    expect(screen.queryByText("No admin queries yet.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByText("SELECT 1")).toBeTruthy());
  });
});
