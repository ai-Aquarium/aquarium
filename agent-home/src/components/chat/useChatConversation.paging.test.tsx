// @vitest-environment jsdom
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useChatConversation } from "@/components/chat/useChatConversation";

const json = (body: unknown) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });

const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
  const url = String(input);
  if (!url.startsWith("/api/chat/messages")) return json({});
  return url.includes("before=3")
    ? json({
        messages: [
          { id: 1, role: "user", content: "first question" },
          { id: 2, role: "assistant", content: "first answer" },
        ],
        has_more: false,
      })
    : json({
        messages: [
          { id: 3, role: "user", content: "second question" },
          { id: 4, role: "assistant", content: "second answer" },
        ],
        has_more: true,
      });
});

beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  fetchMock.mockClear();
  vi.unstubAllGlobals();
});

describe("useChatConversation — paged history", () => {
  it("opens on the newest page and prepends older pages on demand", async () => {
    const { result } = renderHook(() =>
      useChatConversation({
        profile: "default",
        initialSessionId: null,
        initialMessages: [],
        findSession: () => undefined,
        onSessionsStale: () => {},
      }),
    );
    await act(() => result.current.openConversation("s1"));
    expect(result.current.messages.map((m) => m.id)).toEqual([3, 4]);
    expect(result.current.older.hasMore).toBe(true);
    const first = fetchMock.mock.calls.map((c) => String(c[0])).find((u) => u.startsWith("/api/chat/messages"));
    expect(first).toContain("visible=1&limit=40");

    await act(async () => result.current.older.onLoad());
    await waitFor(() => expect(result.current.messages.map((m) => m.id)).toEqual([1, 2, 3, 4]));
    expect(result.current.older.hasMore).toBe(false);
  });

  it("pages back from a server-rendered newest page", async () => {
    const { result } = renderHook(() =>
      useChatConversation({
        profile: "default",
        initialSessionId: "s1",
        initialMessages: [
          { id: 3, role: "user", content: "second question" },
          { id: 4, role: "assistant", content: "second answer" },
        ],
        initialHasOlder: true,
        findSession: () => undefined,
        onSessionsStale: () => {},
      }),
    );
    expect(result.current.older.hasMore).toBe(true);
    await act(async () => result.current.older.onLoad());
    await waitFor(() => expect(result.current.messages.map((m) => m.id)).toEqual([1, 2, 3, 4]));
    expect(result.current.older.hasMore).toBe(false);
  });
});
