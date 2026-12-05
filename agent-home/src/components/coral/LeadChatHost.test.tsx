// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ChatStreamHandlers } from "@/lib/chat/stream";

vi.mock("@/lib/chat/stream", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/chat/stream")>()),
  streamChatTurn: vi.fn(),
  attachChatStream: vi.fn(),
  cancelChatTurn: vi.fn(),
  steerChatTurn: vi.fn(),
  removeQueuedInput: vi.fn(),
}));
// Link's useLinkStatus only works inside the App Router's link context.
vi.mock("next/link", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next/link")>();
  return {
    ...actual,
    useLinkStatus: () => ({ pending: false }),
  };
});

import {
  attachChatStream,
  cancelChatTurn,
  steerChatTurn,
  streamChatTurn,
  TurnInProgressError,
} from "@/lib/chat/stream";
import { STEER_MARKER_CLOSE, STEER_MARKER_OPEN } from "@/lib/chat/transcript";
import { Composer } from "@/components/chat/Composer";
import { LeadChatHost } from "@/components/coral/LeadChatHost";

// jsdom has no PointerEvent constructor; RTL builds one for pointer* events.
class FakePointerEvent extends MouseEvent {
  pointerType = "mouse";
}
(globalThis as Record<string, unknown>).PointerEvent ??= FakePointerEvent;

const steerBlock = (text: string) => `\n\n${STEER_MARKER_OPEN}\n${text}\n${STEER_MARKER_CLOSE}`;

const openLeadChat = () =>
  fireEvent.click(screen.getByRole("button", { name: /open lead chat/i }));

async function sendMessage(text: string) {
  fireEvent.input(screen.getByPlaceholderText(/message your agent/i), {
    target: { value: text },
  });
  fireEvent.click(screen.getByRole("button", { name: /^send$/i }));
}

/**
 * A fetch stub answering the panel's three reads: which conversation it is,
 * its history, and whether a turn is already in flight. `overrides` replaces
 * the body for a path prefix.
 */
function leadFetch(overrides: Record<string, unknown> = {}) {
  const bodies: Record<string, unknown> = {
    "/api/chat/lead": { sessionId: "lead-abc" },
    "/api/chat/messages": { messages: [] },
    "/api/chat/active": { runId: null },
    ...overrides,
  };
  const fetchMock = vi.fn(async (url: string) => {
    const key = Object.keys(bodies).find((k) => url.startsWith(k));
    return { ok: true, json: async () => (key ? bodies[key] : {}) };
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

beforeEach(() => {
  vi.mocked(streamChatTurn).mockReset();
  vi.mocked(attachChatStream).mockReset();
  vi.mocked(attachChatStream).mockResolvedValue(undefined);
  vi.mocked(cancelChatTurn).mockReset();
  vi.mocked(cancelChatTurn).mockResolvedValue(undefined);
  vi.mocked(steerChatTurn).mockReset();
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

/** The box minimizes itself once a turn starts; open it to steer. */
async function openSteerBox(): Promise<HTMLTextAreaElement> {
  await waitFor(() =>
    expect(
      screen.queryByPlaceholderText(/steer the agent/i) ??
        screen.queryByRole("button", { name: /expand the message box/i }),
    ).toBeTruthy(),
  );
  const expand = screen.queryByRole("button", { name: /expand the message box/i });
  if (expand) fireEvent.click(expand);
  return (await screen.findByPlaceholderText(/steer the agent/i)) as HTMLTextAreaElement;
}

describe("LeadChatHost (SSR)", () => {
  it("renders the FAB closed — no panel in server markup", () => {
    const html = renderToStaticMarkup(<LeadChatHost />);
    expect(html).toContain('data-component="LeadChatHost"');
    expect(html).toContain("Open lead chat");
    expect(html).not.toContain('role="dialog"');
  });
});

describe("LeadChatHost panel", () => {
  it("opens on tap with the lead-session header and a composer", () => {
    render(<LeadChatHost />);
    openLeadChat();
    const panel = screen.getByRole("dialog", { name: /lead chat/i });
    expect(panel.textContent).toContain("Lead chat");
    expect(panel.textContent).toContain(
      "The lead session starts with your first message",
    );
    expect(screen.getByPlaceholderText(/message your agent/i)).toBeTruthy();
  });

  it("renders its history in the shared chat transcript", async () => {
    leadFetch({
      "/api/chat/messages": {
        messages: [
          { id: 1, role: "user", content: "hello coral" },
          { id: 2, role: "assistant", content: "" },
          { id: 3, role: "assistant", content: "hi there" },
        ],
      },
    });
    render(<LeadChatHost />);
    openLeadChat();
    const panel = screen.getByRole("dialog", { name: /lead chat/i });
    await waitFor(() => expect(panel.textContent).toContain("hi there"));
    const transcript = panel.querySelector('[data-component="ChatTranscript"]');
    expect(transcript?.classList.contains("leadchat-scroll")).toBe(true);
    expect(transcript?.textContent).toContain("hello coral");
    expect(transcript?.querySelectorAll('[data-component="MessageBubble"]').length).toBe(2);
  });

  it("offers a jump to the Chats page", () => {
    render(<LeadChatHost />);
    openLeadChat();
    const link = screen.getByRole("link", { name: /chats/i });
    expect(link.getAttribute("href")).toBe("/chat");
  });

  it("closes on the Close button", () => {
    render(<LeadChatHost />);
    openLeadChat();
    expect(screen.queryByRole("dialog")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^close$/i }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes on Escape", () => {
    render(<LeadChatHost />);
    openLeadChat();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("hides the floating button while the panel is open", () => {
    render(<LeadChatHost />);
    openLeadChat();
    expect(screen.getByRole("dialog", { name: /lead chat/i })).toBeTruthy();
    // The FAB carries aria-label "Close lead chat" when open, but it is
    // hidden — role queries skip hidden elements, so nothing matches.
    expect(screen.queryByRole("button", { name: /open lead chat/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /close lead chat/i })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^close$/i }));
    expect(screen.getByRole("button", { name: /open lead chat/i })).toBeTruthy();
  });

  it("asks for nothing until it is opened, and stops watching once closed", async () => {
    const fetchMock = leadFetch();
    render(<LeadChatHost />);
    expect(fetchMock).not.toHaveBeenCalled();

    openLeadChat();
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith("/api/chat/active"))).toBe(true);
    });
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fetchMock.mockClear();
    window.dispatchEvent(new Event("focus"));
    await new Promise((r) => setTimeout(r, 20));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("loads the server's lead session, and its history, on open", async () => {
    const fetchMock = leadFetch({
      "/api/chat/messages": {
        messages: [{ role: "assistant", content: "Earlier answer" }],
      },
    });

    render(<LeadChatHost />);
    openLeadChat();

    await waitFor(() => {
      expect(screen.getByRole("dialog").textContent).toContain("Earlier answer");
    });
    expect(fetchMock.mock.calls.map((c) => c[0])).toContain("/api/chat/lead");
    expect(fetchMock.mock.calls.map((c) => c[0])).toContain(
      "/api/chat/messages?sessionId=lead-abc&visible=1&limit=40",
    );
  });

  it("pages back past a compaction, one older page at a time", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      const body = url.startsWith("/api/chat/lead")
        ? { sessionId: "lead-abc" }
        : url.startsWith("/api/chat/active")
          ? { runId: null }
          : url.includes("before=10")
            ? { messages: [{ id: 3, role: "user", content: "Before the compaction" }], has_more: false }
            : {
                messages: [
                  { id: 10, role: "user", content: "Latest question" },
                  { id: 11, role: "assistant", content: "Latest answer" },
                ],
                has_more: true,
              };
      return { ok: true, json: async () => body };
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<LeadChatHost />);
    openLeadChat();
    const load = await screen.findByRole("button", { name: /load earlier messages/i });
    expect(screen.getByRole("dialog").textContent).not.toContain("Before the compaction");

    fireEvent.click(load);

    await waitFor(() => {
      expect(screen.getByRole("dialog").textContent).toContain("Before the compaction");
    });
    expect(fetchMock.mock.calls.map((c) => c[0])).toContain(
      "/api/chat/messages?sessionId=lead-abc&visible=1&limit=40&before=10",
    );
    const text = screen.getByRole("dialog").textContent ?? "";
    expect(text.indexOf("Before the compaction")).toBeLessThan(text.indexOf("Latest question"));
    expect(screen.queryByRole("button", { name: /load earlier messages/i })).toBeNull();
  });

  it("shows a steer delivered mid-turn as the user's own bubble after reload", async () => {
    leadFetch({
      "/api/chat/messages": {
        messages: [
          { id: 1, role: "user", content: "Draft the plan" },
          { id: 2, role: "assistant", content: "" },
          { id: 3, role: "tool", content: `TOOL-OUTPUT${steerBlock("Make it shorter")}` },
          { id: 4, role: "assistant", content: "Here is a shorter plan." },
        ],
      },
    });

    render(<LeadChatHost />);
    openLeadChat();

    await waitFor(() => {
      expect(screen.getByRole("dialog").textContent).toContain("Here is a shorter plan.");
    });
    const bubbles = [...screen.getByRole("dialog").querySelectorAll("[data-component=MessageBubble]")];
    expect(bubbles.map((b) => [b.getAttribute("data-role"), b.querySelector("[data-bubble]")?.textContent])).toEqual([
      ["user", "Draft the plan"],
      ["user", "Sent while workingMake it shorter"],
      ["assistant", "Here is a shorter plan."],
    ]);
    expect(screen.getByRole("dialog").textContent).not.toContain("TOOL-OUTPUT");
    // Same gap between bubbles as the main chat thread.
    expect(bubbles[0].parentElement?.classList.contains("space-y-3")).toBe(true);
  });

  it("sends every turn on the server's lead session, never a fresh one", async () => {
    leadFetch();
    const mocked = vi.mocked(streamChatTurn);
    mocked.mockImplementation(async (_params, handlers: ChatStreamHandlers) => {
      // A compacted conversation answers under a continuation id; adopting
      // it here would fork this browser off the shared lead session.
      handlers.onCompleted?.("Hi there", "resume-99");
      return { sessionId: "resume-99" };
    });

    render(<LeadChatHost />);
    openLeadChat();
    await waitFor(() => {
      expect(screen.getByPlaceholderText(/message your agent/i)).toBeTruthy();
    });
    await sendMessage("Hello");
    await waitFor(() => {
      expect(screen.getByRole("dialog").textContent).toContain("Hi there");
    });
    expect(mocked.mock.calls[0][0].sessionId).toBe("lead-abc");

    await sendMessage("More");
    await waitFor(() => {
      expect(mocked).toHaveBeenCalledTimes(2);
    });
    expect(mocked.mock.calls[1][0].sessionId).toBe("lead-abc");
  });

  it("streams a turn another device starts into its own bubble, under its prompt", async () => {
    const first = [
      { id: 1, role: "user", content: "First question" },
      { id: 2, role: "assistant", content: "First answer" },
    ];
    const later = [...first, { id: 3, role: "user", content: "Asked on the phone" }];
    let pages = 0;
    let active = false;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.startsWith("/api/chat/lead")) return { ok: true, json: async () => ({ sessionId: "lead-abc" }) };
        if (url.startsWith("/api/chat/messages")) {
          pages += 1;
          return { ok: true, json: async () => ({ messages: pages === 1 ? first : later }) };
        }
        return { ok: true, json: async () => ({ runId: active ? "run-9" : null }) };
      }),
    );
    vi.mocked(attachChatStream).mockImplementation(async (_params, handlers) => {
      handlers.onDelta?.("Phone answer");
      await new Promise(() => undefined);
    });

    render(<LeadChatHost />);
    openLeadChat();
    await screen.findByText("First answer");
    active = true;
    window.dispatchEvent(new Event("focus"));

    await waitFor(() => expect(screen.getByRole("dialog").textContent).toContain("Phone answer"));
    const text = screen.getByRole("dialog").textContent ?? "";
    expect(text).toContain("First answer");
    expect(text.indexOf("Asked on the phone")).toBeLessThan(text.indexOf("Phone answer"));
  });

  it("re-reads the conversation on reopen, for turns other devices finished meanwhile", async () => {
    const first = [{ id: 1, role: "user", content: "First question" }, { id: 2, role: "assistant", content: "First answer" }];
    let pages = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.startsWith("/api/chat/lead")) return { ok: true, json: async () => ({ sessionId: "lead-abc" }) };
        if (url.startsWith("/api/chat/messages")) {
          pages += 1;
          const extra = pages > 1 ? [{ id: 3, role: "user", content: "Phone question" }, { id: 4, role: "assistant", content: "Phone answer" }] : [];
          return { ok: true, json: async () => ({ messages: [...first, ...extra] }) };
        }
        return { ok: true, json: async () => ({ runId: null }) };
      }),
    );

    render(<LeadChatHost />);
    openLeadChat();
    await screen.findByText("First answer");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    openLeadChat();

    await screen.findByText("Phone answer");
  });

  it("re-attaches to a turn another device left running", async () => {
    leadFetch({ "/api/chat/active": { runId: "run-7" } });
    vi.mocked(attachChatStream).mockImplementation(async (_params, handlers) => {
      handlers.onDelta?.("…still going");
    });

    render(<LeadChatHost />);
    openLeadChat();

    await waitFor(() => {
      expect(vi.mocked(attachChatStream)).toHaveBeenCalledTimes(1);
    });
    expect(vi.mocked(attachChatStream).mock.calls[0][0]).toMatchObject({
      sessionId: "lead-abc",
      runId: "run-7",
    });
    expect(vi.mocked(attachChatStream).mock.calls[0][0].signal).toBeInstanceOf(
      AbortSignal,
    );
  });

  it("shows the shared phase indicator: sending until the server ack, then thinking with a clock", async () => {
    leadFetch();
    let handlers: ChatStreamHandlers | null = null;
    vi.mocked(streamChatTurn).mockImplementation(
      (_params, h) =>
        new Promise(() => {
          handlers = h;
        }),
    );

    render(<LeadChatHost />);
    openLeadChat();
    await waitFor(() => {
      expect(screen.getByPlaceholderText(/message your agent/i)).toBeTruthy();
    });
    await sendMessage("Long task");

    const status = () => screen.getByRole("status");
    await waitFor(() => {
      expect(status().getAttribute("data-activity")).toBe("sending");
    });
    handlers!.onAccepted?.("run-1", "lead-abc");
    await waitFor(() => {
      expect(status().getAttribute("data-activity")).toBe("thinking");
    });
    handlers!.onToolStart?.({ id: "t1", name: "web_search" });
    await waitFor(() => {
      expect(status().getAttribute("data-activity")).toBe("tool");
      expect(status().textContent).toContain("web_search");
    });
    expect(screen.getByRole("button", { name: /stop the agent/i })).toBeTruthy();
  });

  it("names the session's profile in the thinking label, and follows a switch", async () => {
    leadFetch();
    let handlers: ChatStreamHandlers | null = null;
    vi.mocked(streamChatTurn).mockImplementation(
      (_params, h) =>
        new Promise(() => {
          handlers = h;
        }),
    );

    const { rerender } = render(<LeadChatHost profile="finance" />);
    openLeadChat();
    await waitFor(() => {
      expect(screen.getByPlaceholderText(/message your agent/i)).toBeTruthy();
    });
    await sendMessage("Long task");
    await waitFor(() => {
      expect(handlers).not.toBeNull();
    });
    handlers!.onAccepted?.("run-1", "lead-abc");

    const status = () => screen.getByRole("status");
    await waitFor(() => {
      expect(status().textContent).toContain("Agent finance is thinking…");
    });
    rerender(<LeadChatHost profile="hr" />);
    expect(status().textContent).toContain("Agent hr is thinking…");
  });

  it("Stop asks the server to cancel the run instead of only closing the stream", async () => {
    leadFetch();
    let handlers: ChatStreamHandlers | null = null;
    let receivedSignal: AbortSignal | undefined;
    vi.mocked(streamChatTurn).mockImplementation(
      (params, h) =>
        new Promise(() => {
          handlers = h;
          receivedSignal = params.signal;
        }),
    );

    render(<LeadChatHost />);
    openLeadChat();
    await waitFor(() => {
      expect(screen.getByPlaceholderText(/message your agent/i)).toBeTruthy();
    });
    await sendMessage("Long task");
    await waitFor(() => expect(handlers).not.toBeNull());
    handlers!.onAccepted?.("run-1", "lead-abc");
    await waitFor(() => {
      expect(screen.getByRole("status").getAttribute("data-activity")).toBe("thinking");
    });

    fireEvent.click(screen.getByRole("button", { name: /stop the agent/i }));
    await waitFor(() => {
      expect(vi.mocked(cancelChatTurn)).toHaveBeenCalledWith({
        sessionId: "lead-abc",
        runId: "run-1",
      });
    });
    // The stream stays open so the partial reply still lands.
    expect(receivedSignal?.aborted).toBe(false);
    expect(screen.getByRole("button", { name: /stopping the agent/i })).toBeTruthy();
    handlers!.onCancelled?.();
    await waitFor(() => {
      expect(screen.getByRole("dialog").textContent).toContain("Stopped");
    });
  });

  it("Stop before the server ack aborts the request", async () => {
    leadFetch();
    let receivedSignal: AbortSignal | undefined;
    vi.mocked(streamChatTurn).mockImplementation(
      (params) =>
        new Promise((_resolve, reject) => {
          receivedSignal = params.signal;
          params.signal?.addEventListener("abort", () =>
            reject(new DOMException("aborted", "AbortError")),
          );
        }),
    );

    render(<LeadChatHost />);
    openLeadChat();
    await waitFor(() => {
      expect(screen.getByPlaceholderText(/message your agent/i)).toBeTruthy();
    });
    await sendMessage("Long task");
    await waitFor(() => expect(receivedSignal).toBeDefined());

    fireEvent.click(screen.getByRole("button", { name: /stop the agent/i }));
    expect(receivedSignal?.aborted).toBe(true);
    expect(vi.mocked(cancelChatTurn)).not.toHaveBeenCalled();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^send$/i })).toBeTruthy();
    });
  });

  it("refuses to send rather than fork a private conversation", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ ok: false, json: async () => ({}) }),
    );
    const mocked = vi.mocked(streamChatTurn);

    render(<LeadChatHost />);
    openLeadChat();
    await sendMessage("Hello");

    await waitFor(() => {
      expect(screen.getByRole("dialog").textContent).toContain(
        "could not be reached",
      );
    });
    expect(mocked).not.toHaveBeenCalled();
  });
});

describe("LeadChatHost move & resize", () => {
  it("persists a new position after dragging the header", () => {
    render(<LeadChatHost />);
    openLeadChat();
    const grip = document.querySelector(".leadchat-drag") as Element;
    fireEvent.pointerDown(grip, { clientX: 100, clientY: 400, button: 0 });
    fireEvent.pointerMove(window, { clientX: 140, clientY: 300 });
    fireEvent.pointerUp(window, { clientX: 140, clientY: 300 });

    const stored = JSON.parse(
      localStorage.getItem("agent-home:leadchat-rect") ?? "null",
    ) as { x: number; y: number; w: number; h: number } | null;
    expect(stored).toBeTruthy();
    expect(typeof stored?.x).toBe("number");
    expect(typeof stored?.y).toBe("number");
    expect(stored?.w).toBeGreaterThanOrEqual(260);
    expect(stored?.h).toBeGreaterThanOrEqual(240);
  });

  it("persists a new size after dragging the corner grip", () => {
    render(<LeadChatHost />);
    openLeadChat();
    const handle = document.querySelector(".leadchat-resize") as Element;
    fireEvent.pointerDown(handle, { clientX: 300, clientY: 400, button: 0 });
    fireEvent.pointerMove(window, { clientX: 400, clientY: 480 });
    fireEvent.pointerUp(window, { clientX: 400, clientY: 480 });

    const stored = JSON.parse(
      localStorage.getItem("agent-home:leadchat-rect") ?? "null",
    ) as { w: number; h: number } | null;
    expect(stored).toBeTruthy();
    expect(stored?.w).toBeGreaterThanOrEqual(260);
    expect(stored?.h).toBeGreaterThanOrEqual(240);
  });

  it("persists a new size after dragging the upper-left grip", () => {
    // Seed a known box so the math is deterministic: dragging the top-left
    // corner outward 30x20 grows the panel while anchoring bottom-right.
    localStorage.setItem(
      "agent-home:leadchat-rect",
      JSON.stringify({ x: 100, y: 100, w: 300, h: 300 }),
    );
    render(<LeadChatHost />);
    openLeadChat();
    const handle = document.querySelector(".leadchat-resize-tl") as Element;
    fireEvent.pointerDown(handle, { clientX: 100, clientY: 100, button: 0 });
    fireEvent.pointerMove(window, { clientX: 70, clientY: 80 });
    fireEvent.pointerUp(window, { clientX: 70, clientY: 80 });

    const stored = JSON.parse(
      localStorage.getItem("agent-home:leadchat-rect") ?? "null",
    );
    expect(stored).toEqual({ x: 70, y: 80, w: 330, h: 320 });
  });

  it("restores the persisted rect on the next open", () => {
    localStorage.setItem(
      "agent-home:leadchat-rect",
      JSON.stringify({ x: 33, y: 77, w: 300, h: 330 }),
    );
    render(<LeadChatHost />);
    openLeadChat();
    const panel = screen.getByRole("dialog", { name: /lead chat/i });
    expect(panel.style.left).toBe("33px");
    expect(panel.style.top).toBe("77px");
    expect(panel.style.width).toBe("300px");
    expect(panel.style.height).toBe("330px");
  });
});

describe("LeadChatHost while the agent works", () => {
  it("steers a second message into the running turn and follows run.chained", async () => {
    leadFetch();
    let handlers: ChatStreamHandlers | null = null;
    let finish: () => void = () => {};
    vi.mocked(streamChatTurn).mockImplementation(
      (_params, h) =>
        new Promise((resolve) => {
          handlers = h;
          finish = () => resolve({ sessionId: "lead-abc" });
        }),
    );
    vi.mocked(steerChatTurn).mockResolvedValue({ itemId: "i1", mode: "steer", status: "pending" });
    let chainedHandlers: ChatStreamHandlers | null = null;
    vi.mocked(attachChatStream).mockImplementation(
      (_params, h) =>
        new Promise(() => {
          chainedHandlers = h;
        }),
    );

    render(<LeadChatHost />);
    openLeadChat();
    await waitFor(() => expect(screen.getByPlaceholderText(/message your agent/i)).toBeTruthy());
    await sendMessage("Plan the week");
    await waitFor(() => expect(handlers).not.toBeNull());
    handlers!.onAccepted?.("run-1", "lead-abc");

    const box = await openSteerBox();
    fireEvent.input(box, { target: { value: "include Friday" } });
    fireEvent.click(screen.getByRole("button", { name: /^steer$/i }));
    await waitFor(() =>
      expect(vi.mocked(steerChatTurn)).toHaveBeenCalledWith({
        sessionId: "lead-abc",
        runId: "run-1",
        text: "include Friday",
        mode: "steer",
      }),
    );
    expect(vi.mocked(streamChatTurn)).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(screen.getByRole("list", { name: /sent while working/i }).textContent).toContain(
        "will be read after the current step",
      ),
    );

    handlers!.onInputSteered?.("i1");
    await waitFor(() =>
      expect(document.querySelector('[data-sent-while-working="true"]') ?? screen.getByText("include Friday")).toBeTruthy(),
    );
    await waitFor(() =>
      expect(screen.getByRole("list", { name: /sent while working/i }).textContent).toContain(
        "Delivered",
      ),
    );
    await waitFor(
      () => expect(screen.queryByRole("list", { name: /sent while working/i })).toBeNull(),
      { timeout: 3000 },
    );

    handlers!.onRunChained?.({ nextRunId: "run-2", itemId: "q1", itemIds: ["q1"], text: "then email it", source: "queue" });
    finish();
    await waitFor(() =>
      expect(vi.mocked(attachChatStream).mock.calls[0]?.[0]).toMatchObject({
        sessionId: "lead-abc",
        runId: "run-2",
      }),
    );
    expect(chainedHandlers).not.toBeNull();
    expect(screen.getByRole("dialog").textContent).toContain("then email it");
    // Still working: Stop is there and Send still steers.
    expect(screen.getByRole("button", { name: /stop the agent/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^steer$/i })).toBeTruthy();
  });

  it("redraws chips from /api/chat/active on reopen", async () => {
    leadFetch({
      "/api/chat/active": {
        runId: "run-7",
        pending: [{ itemId: "q1", mode: "queue", text: "then email it", status: "queued" }],
      },
    });
    vi.mocked(attachChatStream).mockImplementation(() => new Promise(() => {}));
    render(<LeadChatHost />);
    openLeadChat();
    const chips = await screen.findByRole("list", { name: /sent while working/i });
    expect(chips.textContent).toContain("then email it");
    expect(screen.getByRole("button", { name: /remove queued message/i })).toBeTruthy();
  });
});

describe("LeadChatHost: sends that do not get through", () => {
  /** Start a lead turn whose stream stays open; returns its handlers. */
  async function startTurn(): Promise<ChatStreamHandlers> {
    let handlers: ChatStreamHandlers | null = null;
    vi.mocked(streamChatTurn).mockImplementation(
      (_params, h) =>
        new Promise(() => {
          handlers = h;
        }),
    );
    render(<LeadChatHost />);
    openLeadChat();
    await waitFor(() => expect(screen.getByPlaceholderText(/message your agent/i)).toBeTruthy());
    await sendMessage("Plan the week");
    await waitFor(() => expect(handlers).not.toBeNull());
    return handlers!;
  }

  const steerBox = openSteerBox;

  it("fits the panel while working: a full-width input with the actions on a row below it", async () => {
    leadFetch();
    await startTurn();
    const box = await steerBox();
    expect(box.classList.contains("w-full")).toBe(true);
    const card = box.parentElement as HTMLElement;
    expect(card.dataset.panelCard).toBe("true");
    const actions = card.querySelector('[data-component="ComposerActions"]') as HTMLElement;
    expect(actions.contains(screen.getByRole("button", { name: /stop the agent/i }))).toBe(true);
    expect(actions.contains(screen.getByRole("button", { name: /choose how to send/i }))).toBe(true);
  });

  it("keeps the composer controls above the corner resize grip", async () => {
    leadFetch();
    await startTurn();
    await steerBox();
    const layer = document.querySelector('[data-component="LeadChatComposer"]') as HTMLElement;
    expect(layer.classList.contains("relative")).toBe(true);
    expect(layer.classList.contains("z-[1]")).toBe(true);
    expect(layer.contains(screen.getByRole("button", { name: /choose how to send/i }))).toBe(true);
    expect(layer.contains(document.querySelector(".leadchat-resize"))).toBe(false);
  });

  it("lifts the panel above the floating launchers while the mode sheet is open", async () => {
    leadFetch();
    await startTurn();
    await steerBox();
    const panel = screen.getByRole("dialog", { name: /lead chat/i });
    expect(panel.style.zIndex).toBe("");
    fireEvent.click(screen.getByRole("button", { name: /choose how to send/i }));
    await waitFor(() => expect(panel.style.zIndex).toBe("70"));
    expect(panel.contains(document.querySelector('[data-component="SendModeBackdrop"]'))).toBe(true);
    fireEvent.click(screen.getByRole("menuitemradio", { name: /queue/i }));
    await waitFor(() => expect(panel.style.zIndex).toBe(""));
  });

  it("gives the draft back while the run id is still pending", async () => {
    leadFetch();
    await startTurn();
    const box = await steerBox();
    fireEvent.input(box, { target: { value: "include Friday" } });
    fireEvent.click(screen.getByRole("button", { name: /^steer$/i }));
    await screen.findByText(/still starting/i);
    await waitFor(() => expect(box.value).toBe("include Friday"));
    expect(vi.mocked(steerChatTurn)).not.toHaveBeenCalled();
  });

  it("gives the draft back when the steer fails", async () => {
    leadFetch();
    const h = await startTurn();
    h.onAccepted?.("run-1", "lead-abc");
    vi.mocked(steerChatTurn).mockRejectedValue(new Error("Steer failed."));
    const box = await steerBox();
    fireEvent.input(box, { target: { value: "include Friday" } });
    fireEvent.click(screen.getByRole("button", { name: /^steer$/i }));
    await screen.findByText("Steer failed.");
    await waitFor(() => expect(box.value).toBe("include Friday"));
  });

  it("keeps the files when a send joins a turn already running", async () => {
    leadFetch();
    sessionStorage.setItem(
      "agent-home:pending-attachments",
      JSON.stringify([
        { path: "/uploads/report.pdf", name: "report.pdf", content_type: "application/pdf", size: 10 },
      ]),
    );
    vi.mocked(streamChatTurn).mockRejectedValue(new TurnInProgressError("run-5"));
    vi.mocked(attachChatStream).mockImplementation(() => new Promise(() => {}));
    vi.mocked(steerChatTurn).mockResolvedValue({ itemId: "i1", mode: "steer", status: "pending" });
    render(<LeadChatHost />);
    openLeadChat();
    await screen.findByText("report.pdf");
    await sendMessage("look at this");
    await waitFor(() =>
      expect(vi.mocked(steerChatTurn)).toHaveBeenCalledWith({
        sessionId: "lead-abc",
        runId: "run-5",
        text: "look at this",
        mode: "steer",
      }),
    );
    const box = await steerBox();
    await waitFor(() => expect(screen.getByText("report.pdf")).toBeTruthy());
    expect(box.value).toBe("");
  });

  it("says which message was not sent when the server removes it", async () => {
    leadFetch();
    const h = await startTurn();
    h.onAccepted?.("run-1", "lead-abc");
    h.onInputAccepted?.({ itemId: "q1", mode: "queue", text: "then email it" });
    await screen.findByRole("list", { name: /sent while working/i });
    h.onInputRemoved?.("q1");
    await screen.findByText(/Not sent: \u201cthen email it\u201d/);
    expect(screen.queryByRole("list", { name: /sent while working/i })).toBeNull();
  });
});

describe("LeadChatHost launcher and the composer", () => {
  it("floats above a composer docked under it, and returns once it goes", async () => {
    leadFetch();
    vi.stubGlobal("innerWidth", 1280);
    vi.stubGlobal("innerHeight", 820);
    const rect = vi
      .spyOn(HTMLElement.prototype, "getBoundingClientRect")
      .mockImplementation(function (this: HTMLElement) {
        return this.dataset.component === "Composer"
          ? ({ top: 700, bottom: 820, left: 300, right: 1260, width: 960, height: 120 } as DOMRect)
          : ({ top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 } as DOMRect);
      });
    const { rerender } = render(
      <>
        <Composer sending={false} storageEnabled={false} sessionId="s1" onSend={() => true} />
        <LeadChatHost />
      </>,
    );
    const fab = screen.getByRole("button", { name: /open lead chat/i });
    await waitFor(() => expect(fab.style.bottom).toBe("calc(120px + 0.5rem)"));
    rerender(
      <>
        {null}
        <LeadChatHost />
      </>,
    );
    await waitFor(() => expect(fab.style.bottom).toBe("calc(var(--safe-bottom) + 1rem)"));
    rect.mockRestore();
  });
});
