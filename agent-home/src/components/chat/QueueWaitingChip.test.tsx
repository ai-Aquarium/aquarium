// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { Composer } from "@/components/chat/Composer";
import { QueueWaitingChip } from "@/components/chat/QueueWaitingChip";
import { StatusIndicator } from "@/components/chat/StatusIndicator";
import { I18nProvider } from "@/i18n/client";
import { loadMessages } from "@/i18n/load";
import { streamChatTurn } from "@/lib/chat/stream";
import { deriveActivity, emptyActivity } from "@/lib/chat/turn-activity";

const MESSAGES = loadMessages("en");

function sseResponse(frames: string[]): Response {
  const payload = frames.join("\n\n") + "\n\n";
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(payload));
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

describe("QueueWaitingChip & queue SSE events", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders waiting position, capacity explanation, info tip, and cancel button", () => {
    const onCancel = vi.fn();
    render(
      <I18nProvider locale="en" messages={MESSAGES}>
        <QueueWaitingChip
          queued={{ position: 2, ahead: 1, waiting: 3, capacity: 4 }}
          stopping={false}
          onCancel={onCancel}
        />
      </I18nProvider>,
    );

    const link = screen.getByRole("link", { name: /Waiting · #2 in Model work/i });
    expect(link.getAttribute("href")).toBe("/queue#model");
    expect(screen.getByText(/running 4 things at once/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("dispatches queued, queue_started, and queue_cancelled SSE frames in streamChat", async () => {
    const onQueued = vi.fn();
    const onQueueStarted = vi.fn();
    const onQueueCancelled = vi.fn();
    const onCompleted = vi.fn();

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse([
          'event: run.accepted\ndata: {"run_id":"r-1","session_id":"s-1"}',
          'event: queued\ndata: {"position":2,"ahead":1,"waiting":3,"capacity":4}',
          'event: queued\ndata: {"position":1,"ahead":0,"waiting":2,"capacity":4}',
          'event: queue_started\ndata: {}',
          'event: assistant.completed\ndata: {"content":"Done"}',
          'event: run.completed\ndata: {"session_id":"s-1"}',
        ]),
      ),
    );

    await streamChatTurn(
      { message: "hi", sessionId: "s-1", profile: "default", attachments: [] },
      { onQueued, onQueueStarted, onQueueCancelled, onCompleted },
    );

    expect(onQueued).toHaveBeenNthCalledWith(1, { position: 2, ahead: 1, waiting: 3, capacity: 4 });
    expect(onQueued).toHaveBeenNthCalledWith(2, { position: 1, ahead: 0, waiting: 2, capacity: 4 });
    expect(onQueueStarted).toHaveBeenCalledTimes(1);
    expect(onQueueCancelled).not.toHaveBeenCalled();
    expect(onCompleted).toHaveBeenCalledWith("Done", "s-1");

    // Now test queue_cancelled frame
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse([
          'event: run.accepted\ndata: {"run_id":"r-2","session_id":"s-1"}',
          'event: queued\ndata: {"position":3,"ahead":2,"waiting":3,"capacity":4}',
          'event: queue_cancelled\ndata: {"by":"admin","message":"An admin cancelled this request while it was waiting."}',
        ]),
      ),
    );

    await streamChatTurn(
      { message: "hi again", sessionId: "s-1", profile: "default", attachments: [] },
      { onQueued, onQueueStarted, onQueueCancelled },
    );

    expect(onQueueCancelled).toHaveBeenCalledWith({
      by: "admin",
      message: "An admin cancelled this request while it was waiting.",
    });
  });

  it("parses queue_cancelled by user and input.removed with reason on queue abort", async () => {
    const sse = [
      'event: run.accepted\ndata: {"run_id":"r-3","session_id":"s-3"}\n\n',
      'event: queue_cancelled\ndata: {"by":"user","message":"Cancelled while waiting in queue.","run_id":"r-3"}\n\n',
      'event: input.removed\ndata: {"item_id":"inp_1","text":"follow up","reason":"queue_cancelled","run_id":"r-3"}\n\n',
      'event: input.removed\ndata: {"item_id":"inp_2","text":"second","reason":"queue_full","run_id":"r-3"}\n\n',
    ].join("");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          new ReadableStream({
            start(c) {
              c.enqueue(new TextEncoder().encode(sse));
              c.close();
            },
          }),
          { status: 200, headers: { "content-type": "text/event-stream" } },
        ),
      ),
    );
    const onQueueCancelled = vi.fn();
    const onInputRemoved = vi.fn();
    await streamChatTurn(
      { sessionId: "s-3", message: "hello", attachments: [] },
      { onQueueCancelled, onInputRemoved },
    );

    expect(onQueueCancelled).toHaveBeenCalledWith({
      by: "user",
      message: "Cancelled while waiting in queue.",
    });
    expect(onInputRemoved).toHaveBeenCalledWith("inp_1", {
      text: "follow up",
      reason: "queue_cancelled",
    });
    expect(onInputRemoved).toHaveBeenCalledWith("inp_2", {
      text: "second",
      reason: "queue_full",
    });
  });

  it("derives queued activity instead of thinking while turn.queued is set", () => {
    const turn = {
      ...emptyActivity("r-1"),
      accepted: true,
      queued: { position: 3, ahead: 2, waiting: 6, capacity: 4 },
    };
    expect(deriveActivity({ busy: true, turn, approval: false, hasOutput: false })).toBe("queued");

    const started = { ...turn, queued: null };
    expect(deriveActivity({ busy: true, turn: started, approval: false, hasOutput: false })).toBe(
      "thinking",
    );
  });

  it("renders waiting copy with no thinking wording or spinner in StatusIndicator while queued", () => {
    const { container } = render(
      <I18nProvider locale="en" messages={MESSAGES}>
        <StatusIndicator
          activity="queued"
          profileName="default"
          elapsedMs={120_000}
          quietMs={120_000}
        />
      </I18nProvider>,
    );
    expect(screen.getByText("Waiting for a free slot…")).toBeTruthy();
    expect(container.textContent).not.toMatch(/thinking/i);
    expect(container.querySelector('[data-component="Spinner"]')).toBeNull();
    expect(container.querySelector('[data-component="StatusStallWarning"]')).toBeNull();
    expect(container.querySelector('[data-component="StatusLongTaskHint"]')).toBeNull();
  });

  it("shows queue-waiting copy in Composer while still allowing steer/queue follow-ups", () => {
    const onSend = vi.fn().mockReturnValue(true);
    render(
      <I18nProvider locale="en" messages={MESSAGES}>
        <Composer
          sending
          queued
          storageEnabled={false}
          sessionId="s-1"
          onSend={onSend}
          onStop={vi.fn()}
        />
      </I18nProvider>,
    );
    expect(screen.getByPlaceholderText("Waiting in queue… steer or queue a follow-up")).toBeTruthy();
    expect(screen.getByText(/Waiting in queue · Enter steers/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Minimize the message box" }));
    const bar = screen.getByRole("button", { name: /Waiting in queue/i });
    expect(bar.textContent).toContain("Waiting in queue… · tap to steer or queue a follow-up");
    expect(bar.textContent).not.toContain("Agent is replying");
  });

  it("links to the resource anchor and renders the info tip", () => {
    const { container } = render(
      <I18nProvider locale="en" messages={MESSAGES}>
        <QueueWaitingChip
          queued={{
            position: 3,
            ahead: 2,
            waiting: 6,
            capacity: 4,
            resource: "app-build",
            resource_label_key: "queue.resource.appBuild",
          }}
          stopping={false}
          onCancel={vi.fn()}
        />
      </I18nProvider>,
    );
    const link = screen.getByRole("link", { name: /Waiting · #3 in App builds/i });
    expect(link.getAttribute("href")).toBe("/queue#app-build");
    expect(container.querySelector('[data-component="InfoTip"]')).toBeTruthy();
  });
});
