/**
 * A deploy restarts agent-home and the AI layer: a send rides it out — resent
 * when it never reached the server, re-attached when its reply was running —
 * and says what it is doing via `onReconnect`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { REPLY_LOST_TEXT, streamChatTurn, type ReconnectState } from "@/lib/chat/stream";

function sse(frames: string[], opts: { cut?: boolean; sessionId?: string } = {}): Response {
  const bytes = new TextEncoder().encode(frames.map((f) => `${f}\n\n`).join(""));
  let sent = false;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (!sent) {
        sent = true;
        controller.enqueue(bytes);
      } else if (opts.cut) controller.error(new TypeError("Load failed"));
      else controller.close();
    },
  });
  return new Response(body, {
    status: 200,
    headers: { "content-type": "text/event-stream", "x-hermes-session-id": opts.sessionId ?? "s1" },
  });
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const accepted = 'event: run.accepted\ndata: {"run_id":"run_1","session_id":"s1"}';
const delta = (d: string) => `event: assistant.delta\ndata: ${JSON.stringify({ delta: d })}`;
const done = [
  'event: assistant.completed\ndata: {"content":"Hello"}',
  'event: run.completed\ndata: {"session_id":"s1"}',
];

type Route = (url: string) => Response | Promise<Response>;
function stubFetch(routes: Record<string, Route[]>) {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const key = Object.keys(routes).find((k) => url.startsWith(k))!;
      calls.push(key);
      const next = routes[key].length > 1 ? routes[key].shift()! : routes[key][0];
      return next(url);
    }),
  );
  return calls;
}

function handlers() {
  const states: (ReconnectState | null)[] = [];
  const deltas: string[] = [];
  const errors: string[] = [];
  return {
    states,
    deltas,
    errors,
    h: {
      onDelta: (d: string) => deltas.push(d),
      onError: (m: string) => errors.push(m),
      onReconnect: (s: ReconnectState | null) => states.push(s),
    },
  };
}

beforeEach(() => {
  vi.useFakeTimers();
});

/** Run the turn while stepping the fake clock through its retry waits. */
async function run<T>(p: Promise<T>): Promise<T> {
  let settled = false;
  const tracked = p.finally(() => {
    settled = true;
  });
  tracked.catch(() => {});
  while (!settled) await vi.advanceTimersByTimeAsync(1000);
  return tracked;
}
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const offline: Route = () => Promise.reject(new TypeError("Load failed"));

describe("streamChatTurn across a server restart", () => {
  it("resends a message that never reached the server", async () => {
    const calls = stubFetch({
      "/api/chat/stream": [offline, () => sse([accepted, delta("Hello"), ...done])],
      "/api/chat/active": [() => json({}, 502), () => json({ runId: null })],
    });
    const t = handlers();
    const res = await run(streamChatTurn({ sessionId: "s1", message: "hi", attachments: [] }, t.h));
    expect(t.deltas.join("")).toBe("Hello");
    expect(t.states).toEqual(["waiting", "resending", null]);
    expect(calls.filter((c) => c === "/api/chat/stream")).toHaveLength(2);
    expect(res.interrupted).toBeUndefined();
  });

  it("follows the run instead of resending when the send did reach the server", async () => {
    const calls = stubFetch({
      "/api/chat/stream": [() => json({}, 502)],
      "/api/chat/active": [() => json({ runId: "run_1" })],
      "/api/chat/attach": [() => sse([accepted, delta("Hello"), ...done])],
    });
    const t = handlers();
    await run(streamChatTurn({ sessionId: "s1", message: "hi", attachments: [] }, t.h));
    expect(t.deltas.join("")).toBe("Hello");
    expect(t.states).toEqual(["waiting", "reconnecting", null]);
    expect(calls.filter((c) => c === "/api/chat/stream")).toHaveLength(1);
  });

  it("re-attaches a cut reply without repeating what already streamed", async () => {
    stubFetch({
      "/api/chat/stream": [() => sse([accepted, delta("Hel")], { cut: true })],
      "/api/chat/active": [() => json({ runId: "run_1" })],
      "/api/chat/attach": [() => sse([accepted, delta("Hel"), delta("lo"), ...done])],
    });
    const t = handlers();
    const res = await run(streamChatTurn({ sessionId: "s1", message: "hi", attachments: [] }, t.h));
    expect(t.deltas.join("")).toBe("Hello");
    expect(t.states).toEqual(["reconnecting", null]);
    expect(res).toEqual({ sessionId: "s1" });
  });

  it("reports a reply lost to the restart and keeps the turn", async () => {
    stubFetch({
      "/api/chat/stream": [() => sse([accepted, delta("Hel")], { cut: true })],
      "/api/chat/active": [() => json({ runId: null })],
    });
    const t = handlers();
    const res = await run(streamChatTurn({ sessionId: "s1", message: "hi", attachments: [] }, t.h));
    expect(res).toEqual({ sessionId: "s1", interrupted: true });
    expect(t.errors).toEqual([REPLY_LOST_TEXT]);
    expect(t.states).toEqual(["reconnecting", null]);
  });

  it("still fails a send whose server never comes back", async () => {
    stubFetch({ "/api/chat/stream": [offline], "/api/chat/profiles": [offline] });
    const t = handlers();
    await expect(
      run(streamChatTurn({ sessionId: null, message: "hi", attachments: [] }, t.h)),
    ).rejects.toBeInstanceOf(TypeError);
    expect(t.states).toEqual(["waiting", null]);
  });
});
