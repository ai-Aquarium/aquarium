// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ChatSessionApps } from "@/components/chat/ChatSessionApps";
import type { Tool } from "@/types";
import type { NeedsYouEntry } from "@/types/landing";

import { NeedsYouItem } from "./NeedsYouItem";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/",
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function wrap(node: React.ReactNode) {
  return node;
}

const APP_REVIEW_ENTRY: NeedsYouEntry = {
  id: "notif:app-review:expense-tracker",
  source: "app_review",
  severity: "review",
  title: "Review your new app Expense Tracker",
  detail: "Ready to try — open the preview to check it, then make it live when you're happy.",
  context: {
    tool_name: "expense-tracker",
    display_name: "Expense Tracker",
    mode: "dev",
    preview_path: "/apps-dev/expense-tracker/",
  },
  created_at: 1700000000,
  href: "/tools/expense-tracker?mode=dev",
  actions: [
    {
      id: "dismiss",
      label: "Dismiss",
      style: "secondary",
      method: "POST",
      endpoint: "/api/comms/notifications/n-1/answer",
      body: { answer: "dismissed" },
    },
  ],
  notification_id: "n-1",
};

describe("NeedsYou app_review item", () => {
  it("renders Open preview, Make it live, and Not now for app_review entries", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    const onActed = vi.fn();

    render(
      wrap(
        <ul>
          <NeedsYouItem entry={APP_REVIEW_ENTRY} now={1700000120} onActed={onActed} />
        </ul>,
      ),
    );

    expect(screen.getByText("Review your new app Expense Tracker")).toBeTruthy();
    expect(screen.getByTestId("needs-you-app-review")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Open preview/i }).getAttribute("href")).toBe(
      "/apps-dev/expense-tracker/",
    );
    expect(screen.getByRole("button", { name: /Make it live/i })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Not now/i }));

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        "/api/comms/notifications/n-1/answer",
        expect.objectContaining({ method: "POST" }),
      );
      expect(onActed).toHaveBeenCalledWith(APP_REVIEW_ENTRY);
    });
  });
});

describe("ChatSessionApps compact AppCard", () => {
  const matchingTool: Tool = {
    id: "t-1",
    name: "expense-tracker",
    display_name: "Expense Tracker",
    kind: "in_house",
    hosting: "local",
    visibility: "private",
    enabled: true,
    mode: "dev",
    origin_session_id: "sess-123",
    preview_only: true,
    preview_path: "/apps-dev/expense-tracker/",
    live_path: null,
    state: "preview",
    owner_user_id: "u-1",
    stack: "nextjs",
    status: "enabled",
    mcp_endpoint_ref: null,
    web_url: null,
    config_json: {},
  };

  const otherTool: Tool = {
    ...matchingTool,
    id: "t-2",
    name: "other-app",
    display_name: "Other App",
    origin_session_id: "sess-999",
  };

  it("renders a compact AppCard only for apps whose origin_session_id matches the chat", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ tools: [matchingTool, otherTool] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );

    render(wrap(<ChatSessionApps sessionId="sess-123" fetchImpl={fetchMock} />));

    await waitFor(() => {
      expect(screen.getByText("Expense Tracker")).toBeTruthy();
    });
    expect(screen.queryByText("Other App")).toBeNull();
    expect(screen.getByRole("link", { name: /Open preview/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Make it live/i })).toBeTruthy();
  });
});
