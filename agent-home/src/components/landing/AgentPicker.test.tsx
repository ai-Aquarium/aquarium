// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { AgentPicker } from "./AgentPicker";
import { USER_CHAT_SOURCE } from "./chats/model";
import { LandingClient } from "./LandingClient";
import {
  LEFT_AGENT_STORAGE_KEY,
  RIGHT_AGENT_STORAGE_KEY,
  resolvePanelProfile,
  targetProfileParam,
} from "./useLandingAgents";
import type { ProfileSummary } from "@/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

vi.mock("@/components/ui/useStatusSummary", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/components/ui/useStatusSummary")>();
  return {
    ...actual,
    useStatusSummary: () => ({ summary: null, loaded: true, stale: false }),
  };
});

vi.mock("@/components/ui/useActivityRunning", () => ({
  useActivityRunning: () => ({ items: [], loaded: true, stale: false }),
}));

vi.mock("@/components/ui/useActivityFinished", () => ({
  useActivityFinished: () => ({
    items: [],
    loaded: true,
    unreadCount: 0,
    dismiss: vi.fn(),
    clearAll: vi.fn(),
    markSeen: vi.fn(),
  }),
}));

vi.mock("./LandingChatView", () => ({
  LandingChatView: ({ sessionId, profile }: { sessionId: string; profile: string }) => (
    <div data-testid="inline-chat" data-session-id={sessionId} data-profile={profile} />
  ),
}));

const PROFILES: ProfileSummary[] = [
  { name: "default", is_default: true, description: "", creature: "clownfish" },
  { name: "maintenance", is_default: false, description: "", creature: "crab" },
  {
    name: "storytellar-author",
    display_name: "Storyteller",
    is_default: false,
    description: "",
    creature: "seahorse",
  },
];

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("AgentPicker", () => {
  afterEach(() => cleanup());

  it("renders each enrolled profile with its Aquarium creature sprite, label, and count badge", () => {
    const onChange = vi.fn();
    render(
      <AgentPicker
        profiles={PROFILES}
        value="default"
        onChange={onChange}
        counts={{ default: 12, maintenance: 1200, "storytellar-author": 0 }}
        label="Agent for chats"
        panel="left"
      />,
    );

    const group = screen.getByRole("radiogroup", { name: "Agent for chats" });
    const tiles = within(group).getAllByRole("radio");
    expect(tiles).toHaveLength(3);

    expect(tiles[0].getAttribute("aria-checked")).toBe("true");
    expect(tiles[0].getAttribute("data-selected")).toBe("true");
    expect(tiles[0].querySelector("img")?.getAttribute("src")).toBe(
      "/aquarium/creatures/clownfish.webp",
    );
    expect(within(tiles[0]).getByText("Default")).toBeTruthy();
    expect(within(tiles[0]).getByText("12")).toBeTruthy();

    expect(tiles[1].getAttribute("aria-checked")).toBe("false");
    expect(tiles[1].querySelector("img")?.getAttribute("src")).toBe(
      "/aquarium/creatures/crab.webp",
    );
    expect(within(tiles[1]).getByText("999+")).toBeTruthy();

    expect(tiles[2].querySelector("img")?.getAttribute("src")).toBe(
      "/aquarium/creatures/seahorse.webp",
    );
    expect(within(tiles[2]).getByText("Storyteller")).toBeTruthy();
    expect(tiles[2].querySelector('[data-slot="agent-count"]')).toBeNull();

    // Tapping the already-selected tile is a no-op; tapping another switches.
    fireEvent.click(tiles[0]);
    expect(onChange).not.toHaveBeenCalled();

    fireEvent.click(tiles[1]);
    expect(onChange).toHaveBeenCalledWith("maintenance");
  });

  it("stays visible with a single enrolled profile", () => {
    const onChange = vi.fn();
    render(
      <AgentPicker
        profiles={[PROFILES[0]]}
        value="default"
        onChange={onChange}
        counts={{ default: 3 }}
        label="Agent for chats"
        panel="left"
      />,
    );

    const tiles = screen.getAllByRole("radio");
    expect(tiles).toHaveLength(1);
    expect(tiles[0].getAttribute("aria-checked")).toBe("true");
    expect(tiles[0].querySelector("img")?.getAttribute("src")).toBe(
      "/aquarium/creatures/clownfish.webp",
    );
    expect(within(tiles[0]).getByText("Default")).toBeTruthy();
    fireEvent.click(tiles[0]);
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("useLandingAgents helpers", () => {
  it("falls back to currentProfile when stored profile is no longer enrolled", () => {
    expect(resolvePanelProfile("removed-agent", PROFILES, "maintenance")).toBe("maintenance");
    expect(resolvePanelProfile("storytellar-author", PROFILES, "default")).toBe(
      "storytellar-author",
    );
  });

  it("preserves explicit default target when signed into a non-default session", () => {
    expect(targetProfileParam("default", "default")).toBeUndefined();
    expect(targetProfileParam("default", "maintenance")).toBe("default");
    expect(targetProfileParam("maintenance", "default")).toBe("maintenance");
  });
});

describe("LandingClient per-panel agent picker integration", () => {
  let fetchedUrls: string[];
  let sessionSwitches: string[];

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    fetchedUrls = [];
    sessionSwitches = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        fetchedUrls.push(url);
        if (url === "/api/session/profile" && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { profile?: string };
          if (body.profile) sessionSwitches.push(body.profile);
          return jsonResponse({ ok: true });
        }
        if (url.startsWith("/api/chat/sessions")) {
          const isMaint = url.includes("profile=maintenance");
          return jsonResponse({
            sessions: [
              {
                id: isMaint ? "sess-maint" : "sess-def",
                source: USER_CHAT_SOURCE,
                title: isMaint ? "Maintenance check" : "Default chat",
                preview: isMaint ? "Check nightly backup" : "Hello default",
                message_count: 2,
                started_at: 1700000000,
                last_active: 1700000000,
                ended_at: null,
                is_active: true,
              },
            ],
          });
        }
        if (url.startsWith("/api/chat/pin-suggestions")) {
          return jsonResponse({ items: [] });
        }
        if (url.startsWith("/api/incomings/attention-count")) {
          const count = url.includes("profile=maintenance") ? 4 : 2;
          return jsonResponse({ count, urgent: 0, review: count, by_channel: {} });
        }
        if (url.startsWith("/api/needs-you")) {
          const count = url.includes("profile=storytellar-author") ? 9 : 5;
          return jsonResponse({
            count,
            by_severity: { blocking: 0, approval: 0, review: count, fyi: 0 },
            suggested_count: 0,
            items: [],
          });
        }
        if (url.startsWith("/api/suggested-tasks")) {
          return jsonResponse({ items: [], profile: "default" });
        }
        return jsonResponse({});
      }),
    );
  });

  afterEach(() => {
    cleanup();
    sessionStorage.clear();
    vi.unstubAllGlobals();
  });

  it("filters left and right panels independently without switching the session, and switches session on opening another profile's chat", async () => {
    // Set a Viewing selection so we also verify `owners=` is preserved.
    sessionStorage.setItem("aquarium.viewing.owners", JSON.stringify(["user-a"]));

    render(<LandingClient profiles={PROFILES} currentProfile="default" />);

    const leftPicker = screen.getByRole("radiogroup", { name: "Agent for chats and incomings" });
    const rightPicker = screen.getByRole("radiogroup", { name: "Agent for Needs you" });

    // Left picker appears above the Chats | Incomings tabs; right picker appears above NEEDS YOU.
    const leftTabs = screen.getByRole("tablist", { name: "Left panel" });
    expect(leftPicker.compareDocumentPosition(leftTabs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const needsYouHeading = screen.getByRole("heading", { name: "Needs you" });
    expect(
      rightPicker.compareDocumentPosition(needsYouHeading) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Switch left panel to maintenance: right panel stays on default, session does NOT switch.
    fireEvent.click(within(leftPicker).getByRole("radio", { name: /maintenance/i }));

    await waitFor(() => {
      expect(
        fetchedUrls.some(
          (u) =>
            u.startsWith("/api/chat/sessions") &&
            u.includes("profile=maintenance") &&
            u.includes("owners=user-a"),
        ),
      ).toBe(true);
    });
    expect(
      within(leftPicker).getByRole("radio", { name: /maintenance/i }).getAttribute("aria-checked"),
    ).toBe("true");
    expect(
      within(rightPicker).getByRole("radio", { name: /Default/i }).getAttribute("aria-checked"),
    ).toBe("true");
    expect(localStorage.getItem(LEFT_AGENT_STORAGE_KEY)).toBe("maintenance");
    expect(sessionSwitches).toEqual([]);

    // Switch right panel to storytellar-author: left panel stays on maintenance, owners= preserved.
    fireEvent.click(within(rightPicker).getByRole("radio", { name: /Storyteller/i }));

    await waitFor(() => {
      expect(
        fetchedUrls.some(
          (u) =>
            u.startsWith("/api/needs-you") &&
            u.includes("profile=storytellar-author") &&
            u.includes("owners=user-a"),
        ),
      ).toBe(true);
      expect(
        fetchedUrls.some((u) => u === "/api/suggested-tasks?profile=storytellar-author"),
      ).toBe(true);
    });
    expect(
      within(leftPicker).getByRole("radio", { name: /maintenance/i }).getAttribute("aria-checked"),
    ).toBe("true");
    expect(localStorage.getItem(RIGHT_AGENT_STORAGE_KEY)).toBe("storytellar-author");
    expect(sessionSwitches).toEqual([]);

    // Opening a chat from the maintenance agent DOES switch the signed-in session.
    const maintChat = await screen.findByText("Maintenance check");
    fireEvent.click(maintChat);
    await waitFor(() => {
      expect(sessionSwitches).toEqual(["maintenance"]);
    });
  });

  it("still renders both agent pickers when only one profile is enrolled", () => {
    render(<LandingClient profiles={[PROFILES[0]]} currentProfile="default" />);

    const leftPicker = screen.getByRole("radiogroup", { name: "Agent for chats and incomings" });
    const rightPicker = screen.getByRole("radiogroup", { name: "Agent for Needs you" });

    expect(within(leftPicker).getAllByRole("radio")).toHaveLength(1);
    expect(within(rightPicker).getAllByRole("radio")).toHaveLength(1);
  });
});
