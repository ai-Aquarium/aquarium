// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { MessageBubble } from "@/components/chat/MessageBubble";
import { ReplyReader } from "@/components/chat/ReplyReader";

afterEach(cleanup);

const thread = (msgs: { role: "user" | "assistant"; content: string }[]) =>
  render(
    <div>
      {msgs.map((m, i) => (
        <MessageBubble key={i} msgIndex={i} message={m} />
      ))}
    </div>,
  );

const reader = () => document.querySelector('[data-reply-reader="true"][data-maximized="true"]');

describe("MessageBubble reply reader", () => {
  it("maximizes a reply into a reading dialog and restores it with Esc", () => {
    thread([{ role: "assistant", content: "Long answer" }]);
    fireEvent.click(screen.getByRole("button", { name: /maximize reply/i }));
    expect(screen.getByRole("dialog").textContent).toContain("Long answer");
    expect(reader()).not.toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(reader()).toBeNull();
  });

  it("restores on the browser's Back button", async () => {
    thread([{ role: "assistant", content: "Answer" }]);
    fireEvent.click(screen.getByRole("button", { name: /maximize reply/i }));
    expect(window.history.state?.aquariumMaximized).toBeTruthy();
    await act(async () => {
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(reader()).toBeNull();
  });

  it("does not offer maximize on the user's own messages", () => {
    thread([{ role: "user", content: "Question" }]);
    expect(screen.queryByRole("button", { name: /maximize reply/i })).toBeNull();
  });

  it("steps to the next reply with Next", async () => {
    thread([
      { role: "assistant", content: "First" },
      { role: "user", content: "More" },
      { role: "assistant", content: "Second" },
    ]);
    fireEvent.click(screen.getAllByRole("button", { name: /maximize reply/i })[0]);
    await act(async () => {});
    const prev = screen.getByRole("button", { name: /previous reply/i }) as HTMLButtonElement;
    expect(prev.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /next reply/i }));
    await act(async () => {
      await new Promise((r) => requestAnimationFrame(() => r(null)));
    });
    expect(screen.getByRole("dialog").textContent).toContain("Second");
    expect(screen.getByRole("dialog").textContent).not.toContain("First");
  });

  it("a click on the scrim restores without reaching the parent", () => {
    let parentClicks = 0;
    render(
      <div onClick={() => parentClicks++}>
        <MessageBubble msgIndex={0} message={{ role: "assistant", content: "Answer" }} />
      </div>,
    );
    fireEvent.click(screen.getByRole("button", { name: /maximize reply/i }));
    parentClicks = 0;
    fireEvent.click(document.querySelector('[data-component="ReplyReaderScrim"]')!);
    expect(reader()).toBeNull();
    expect(parentClicks).toBe(0);
  });

  it("a live reply maximized while streaming hands over to the finished reply", async () => {
    const view = render(
      <div>
        <MessageBubble msgIndex={0} message={{ role: "user", content: "Q" }} />
        <ReplyReader component="LiveReply" live text="Partial" bubble={<div>Partial</div>} body={<div>Partial</div>} />
      </div>,
    );
    fireEvent.click(screen.getByRole("button", { name: /maximize reply/i }));
    expect(screen.getByRole("dialog").textContent).toContain("Partial");
    view.rerender(
      <div>
        <MessageBubble msgIndex={0} message={{ role: "user", content: "Q" }} />
        <MessageBubble msgIndex={1} message={{ role: "assistant", content: "Final answer" }} />
      </div>,
    );
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(screen.getByRole("dialog").textContent).toContain("Final answer");
  });

  it("restores a live reply when the turn asks for the person", () => {
    const live = (interrupt: boolean) => (
      <div>
        <MessageBubble msgIndex={0} message={{ role: "user", content: "Q" }} />
        <ReplyReader component="LiveReply" live interrupt={interrupt} text="Partial" bubble={<div>Partial</div>} body={<div>Partial</div>} />
      </div>
    );
    const view = render(live(false));
    fireEvent.click(screen.getByRole("button", { name: /maximize reply/i }));
    expect(screen.queryByRole("dialog")).not.toBeNull();
    view.rerender(live(true));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /maximize reply/i }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("steps from the last finished reply to the live one", async () => {
    render(
      <div>
        <MessageBubble msgIndex={0} message={{ role: "assistant", content: "Earlier" }} />
        <div>
          <ReplyReader component="LiveReply" live text="Streaming" bubble={<div>Streaming</div>} body={<div>Streaming</div>} />
        </div>
      </div>,
    );
    fireEvent.click(screen.getAllByRole("button", { name: /maximize reply/i })[0]);
    await act(async () => {});
    fireEvent.click(screen.getByRole("button", { name: /next reply/i }));
    await act(async () => {
      await new Promise((r) => requestAnimationFrame(() => r(null)));
    });
    expect(screen.getByRole("dialog").textContent).toContain("Streaming");
  });
});
