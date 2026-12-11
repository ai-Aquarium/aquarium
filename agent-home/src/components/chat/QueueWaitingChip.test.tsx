// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { QueueWaitingChip } from "@/components/chat/QueueWaitingChip";
import { I18nProvider } from "@/i18n/client";
import { loadMessages } from "@/i18n/load";
import { streamChatTurn } from "@/lib/chat/stream";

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

    expect(screen.getByText("Waiting in queue · position 2 of 3")).toBeTruthy();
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
});
