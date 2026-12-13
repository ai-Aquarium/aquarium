// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn() }),
}));

vi.mock("@/components/chat/useChatConversation", () => ({
  useChatConversation: () => ({
    messages: [],
    selBusy: false,
    send: vi.fn(),
    abort: vi.fn(),
    error: null,
    clearError: vi.fn(),
    activeSessionId: "s-1",
    toolEvents: [],
    pendingApprovals: [],
  }),
}));

vi.mock("@/components/chat/ChatConversationView", () => ({
  ChatConversationView: ({ onComposerText }: { onComposerText?: (text: string) => void }) => (
    <div data-component="MockChatView">
      <textarea
        aria-label="Mock composer"
        onChange={(e) => onComposerText?.(e.target.value)}
      />
    </div>
  ),
}));

import {
  PROJECT_CHAT_MEMORY_KEY,
  ProjectMemoryGraphPane,
} from "@/components/projects/chat/ProjectMemoryGraphPane";
import { ProjectChatPanel } from "@/components/projects/chat/ProjectChatPanel";
import type { MemoryProjection, MemoryQueryPlacement } from "@/types";

const SAMPLE_PROJECTION: MemoryProjection = {
  algorithm: "pca",
  computed_at: "2026-12-13T03:00:00Z",
  stale: false,
  unprojected_count: 0,
  sampled: false,
  total_points: 2,
  points: [
    {
      id: "mem-1",
      x: 0.1,
      y: 0.2,
      owner_user_id: "u-1",
      topic: "auction",
      kind: "memory",
      label: "Auction lot pricing rules",
      provenance: "user",
      elevated: false,
    },
    {
      id: "chunk-1",
      x: -0.2,
      y: 0.4,
      owner_user_id: "u-1",
      topic: "workbook",
      kind: "chunk",
      label: "Sheet layout spec",
      document_title: "Workbook Spec.pdf",
      provenance: "document",
      elevated: false,
    },
  ],
};

const SAMPLE_QUERY: MemoryQueryPlacement = {
  x: 0.12,
  y: 0.21,
  nearest: [{ id: "mem-1", score: 0.91 }],
};

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("ProjectMemoryGraphPane", () => {
  it("loads project-scoped projection, toggles signals, and places a query", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({ url, init });
      if (url.startsWith("/api/memory/projection")) {
        return new Response(JSON.stringify(SAMPLE_PROJECTION), { status: 200 });
      }
      if (url === "/api/memory/query") {
        return new Response(JSON.stringify(SAMPLE_QUERY), { status: 200 });
      }
      return new Response("not found", { status: 404 });
    }) as unknown as typeof fetch;

    const onClose = vi.fn();
    render(
      <ProjectMemoryGraphPane
        projectId="proj-1"
        onClose={onClose}
        fetchImpl={fetchImpl}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("2")).toBeTruthy();
      expect(document.querySelector('[data-component="MemoryMap"]')).toBeTruthy();
    });
    expect(calls[0].url).toBe("/api/memory/projection?scope=project%3Aproj-1");

    // Inline legend button opens MemoryMapLegend
    fireEvent.click(screen.getByRole("button", { name: "Legend" }));
    expect(document.querySelector('[data-component="MemoryMapLegend"]')).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });

    // Toggling intent signals refetches with signals=true
    fireEvent.click(screen.getByLabelText(/Show intent signals/i));
    await waitFor(() => {
      expect(calls.some((c) => c.url === "/api/memory/projection?scope=project%3Aproj-1&signals=true")).toBe(true);
    });

    // Placing a query sends scope + signals and shows nearest matches
    const input = screen.getByPlaceholderText("Place a query on the map…");
    fireEvent.change(input, { target: { value: "pricing rules" } });
    fireEvent.click(screen.getByRole("button", { name: "Place" }));

    await waitFor(() => {
      expect(screen.getByText("Auction lot pricing rules")).toBeTruthy();
      expect(screen.getByText("0.91")).toBeTruthy();
    });
    const queryCall = calls.find((c) => c.url === "/api/memory/query")!;
    expect(JSON.parse(String(queryCall.init?.body))).toEqual({
      text: "pricing rules",
      scope: "project:proj-1",
      signals: true,
    });

    // Clear removes the result card
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(document.querySelector('[data-component="ProjectMemoryQueryResult"]')).toBeNull();
  });

  it("renders empty and forbidden states cleanly", async () => {
    const emptyFetch = vi.fn(async () =>
      new Response(
        JSON.stringify({ ...SAMPLE_PROJECTION, total_points: 0, points: [] }),
        { status: 200 },
      ),
    ) as unknown as typeof fetch;

    const { rerender } = render(
      <ProjectMemoryGraphPane projectId="proj-empty" onClose={vi.fn()} fetchImpl={emptyFetch} />,
    );
    await waitFor(() => {
      expect(document.querySelector('[data-component="ProjectMemoryGraphEmpty"]')).toBeTruthy();
    });

    const forbiddenFetch = vi.fn(async () => new Response("nope", { status: 403 })) as unknown as typeof fetch;
    rerender(
      <ProjectMemoryGraphPane projectId="proj-denied" onClose={vi.fn()} fetchImpl={forbiddenFetch} />,
    );
    await waitFor(() => {
      expect(screen.getByText(/role can't open memory maps/i)).toBeTruthy();
    });
  });
});

describe("ProjectChatPanel embedded memory map", () => {
  it("starts collapsed by default and toggles on the left without remounting chat", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify(SAMPLE_PROJECTION), { status: 200 })),
    );

    render(
      <ProjectChatPanel
        embedded
        slug="auction"
        projectId="proj-1"
        hidden={false}
        chat={{
          profile: "default",
          storageEnabled: false,
          profiles: [{ name: "default", description: "", is_default: true }],
          projectProfiles: ["default"],
          timeline: {
            me: "u-1",
            can_post: true,
            people: [{ user_id: "u-1", name: "Yan" }],
            messages: [],
            proposals: [],
            sessions: [{ profile: "default", session_id: "s-1" }],
            truncated: false,
            last_profile: "default",
          },
        }}
      />,
    );

    const toggle = screen.getByRole("button", { name: "Memory map" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    expect(document.querySelector('[data-component="ProjectChatMemoryPane"]')).toBeNull();

    // Type a draft into the chat composer before opening the memory pane
    const composer = screen.getByLabelText("Mock composer") as HTMLTextAreaElement;
    fireEvent.change(composer, { target: { value: "unsent draft" } });

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(window.localStorage.getItem(PROJECT_CHAT_MEMORY_KEY)).toBe("1");
    await waitFor(() => {
      expect(document.querySelector('[data-component="ProjectChatMemoryPane"]')).toBeTruthy();
    });

    // Draft in the chat pane survived opening the memory map
    expect((screen.getByLabelText("Mock composer") as HTMLTextAreaElement).value).toBe("unsent draft");

    // Collapsing via the pane's close button hides it and keeps the draft
    fireEvent.click(screen.getByRole("button", { name: "Collapse project memory map" }));
    expect(document.querySelector('[data-component="ProjectChatMemoryPane"]')).toBeNull();
    expect(window.localStorage.getItem(PROJECT_CHAT_MEMORY_KEY)).toBe("0");
    expect((screen.getByLabelText("Mock composer") as HTMLTextAreaElement).value).toBe("unsent draft");
  });
});
