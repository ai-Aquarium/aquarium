// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Composer } from "@/components/chat/Composer";

const expandButton = () => screen.queryByRole("button", { name: /expand the message box/i });
const textbox = () => screen.queryByRole("textbox") as HTMLTextAreaElement | null;

function setup(sending = false) {
  let finish: (v: boolean) => void = () => {};
  const onSend = vi.fn(() => new Promise<boolean>((r) => (finish = r)));
  const view = render(<Composer sending={sending} storageEnabled={false} sessionId="s1" onSend={onSend} />);
  const rerender = (busy: boolean) =>
    view.rerender(<Composer sending={busy} storageEnabled={false} sessionId="s1" onSend={onSend} />);
  return { onSend, rerender, finish: (v: boolean) => finish(v) };
}

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

describe("Composer minimize / restore", () => {
  it("minimizes to a one-line bar by hand and keeps the draft", () => {
    setup();
    fireEvent.input(textbox()!, { target: { value: "half a thought" } });
    fireEvent.click(screen.getByRole("button", { name: /minimize the message box/i }));
    expect(textbox()).toBeNull();
    expect(screen.getByRole("button", { name: "half a thought" })).toBeTruthy();
    fireEvent.click(expandButton()!);
    expect(textbox()!.value).toBe("half a thought");
    expect(document.activeElement).toBe(textbox());
  });

  it("typing on the bar opens the box with that key", () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: /minimize the message box/i }));
    fireEvent.keyDown(screen.getByRole("button", { name: /message your agent/i }), { key: "h" });
    expect(textbox()!.value).toBe("h");
  });

  it("remembers a hand-minimized box for the next visit", async () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: /minimize the message box/i }));
    cleanup();
    setup();
    await act(async () => {});
    expect(expandButton()).toBeTruthy();
  });

  it("minimizes itself while the reply streams and comes back when it ends", async () => {
    const { rerender } = setup();
    fireEvent.input(textbox()!, { target: { value: "go" } });
    fireEvent.keyDown(textbox()!, { key: "Enter" });
    await act(async () => {});
    rerender(true);
    expect(textbox()).toBeNull();
    expect(screen.getByRole("button", { name: /agent is replying/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /stop the agent/i })).toBeTruthy();
    rerender(false);
    expect(textbox()).not.toBeNull();
  });

  it("stays minimized after the reply when it was minimized by hand", async () => {
    const { rerender } = setup();
    fireEvent.input(textbox()!, { target: { value: "go" } });
    fireEvent.keyDown(textbox()!, { key: "Enter" });
    await act(async () => {});
    rerender(true);
    fireEvent.click(expandButton()!);
    fireEvent.click(screen.getByRole("button", { name: /minimize the message box/i }));
    rerender(false);
    expect(textbox()).toBeNull();
  });

  it("opens a handed-over draft even when minimized last time", async () => {
    window.localStorage.setItem("aquarium.composer.minimized", "1");
    render(
      <Composer
        sending={false}
        storageEnabled={false}
        sessionId="s1"
        onSend={vi.fn()}
        draft={{ text: "carried over", seq: 1 }}
      />,
    );
    await act(async () => {});
    expect(textbox()!.value).toContain("carried over");
  });

  it("does not minimize for a turn it did not start", () => {
    setup(true);
    expect(textbox()).not.toBeNull();
  });
});
