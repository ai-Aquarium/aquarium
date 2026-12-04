// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PromptNavigator, type PromptNavigatorOlder } from "@/components/chat/PromptNavigator";

type Row = { role: "user" | "assistant"; text: string; top: number; other?: boolean };

function Transcript({ rows, older, inline = false }: { rows: Row[]; older?: PromptNavigatorOlder; inline?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  return (
    <>
      {inline ? <PromptNavigator scrollRef={ref} older={older} inline /> : null}
      <div ref={ref} data-testid="scroll">
        {inline ? null : <PromptNavigator scrollRef={ref} older={older} />}
        {rows.map((r, i) => (
          <div
            key={i}
            data-component="MessageBubble"
            data-role={r.role}
            data-from-other={r.other ? "true" : undefined}
            data-top={r.top}
          >
            <div data-bubble="">{r.text}</div>
          </div>
        ))}
      </div>
    </>
  );
}

const rows: Row[] = [
  { role: "user", text: "First prompt", top: -400 },
  { role: "assistant", text: "Answer one", top: -300 },
  { role: "user", text: "A teammate asks", top: -200, other: true },
  { role: "user", text: "Second prompt", top: 20 },
  { role: "user", text: "Third prompt", top: 300 },
];

let scrollTo: ReturnType<typeof vi.fn>;

beforeEach(() => {
  scrollTo = vi.fn();
  HTMLElement.prototype.scrollTo = scrollTo as unknown as HTMLElement["scrollTo"];
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const bubble = this.closest<HTMLElement>("[data-top]");
    const top = bubble ? Number(bubble.dataset.top) : 0;
    return { top, bottom: top + 40, left: 0, right: 0, width: 0, height: 40, x: 0, y: top, toJSON() {} } as DOMRect;
  });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 600 });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("PromptNavigator", () => {
  it("counts only the reader's own prompts and shows where the view is", () => {
    render(<Transcript rows={rows} />);
    expect(screen.getByTestId("prompt-nav-position").textContent).toBe("2 / 3");
  });

  it("lists the prompts newest first and jumps to the one picked", () => {
    render(<Transcript rows={rows} />);
    fireEvent.click(screen.getByRole("button", { name: /show your prompts/i }));
    const items = screen.getAllByRole("button").filter((b) => b.dataset.action === "prompt-nav-jump");
    expect(items.map((b) => b.textContent)).toEqual(["Third prompt", "Second prompt", "First prompt"]);
    fireEvent.click(items[2]);
    expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 0 }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("filters the list by what is typed", () => {
    render(<Transcript rows={rows} />);
    fireEvent.click(screen.getByRole("button", { name: /show your prompts/i }));
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "third" } });
    const items = screen.getAllByRole("button").filter((b) => b.dataset.action === "prompt-nav-jump");
    expect(items.map((b) => b.textContent)).toEqual(["Third prompt"]);
  });

  it("steps to the prompt above and below the top of the view", () => {
    render(<Transcript rows={rows} />);
    fireEvent.click(screen.getByRole("button", { name: /previous prompt/i }));
    expect(scrollTo).toHaveBeenLastCalledWith(expect.objectContaining({ top: 0 }));
    fireEvent.click(screen.getByRole("button", { name: /next prompt/i }));
    expect(scrollTo).toHaveBeenLastCalledWith(expect.objectContaining({ top: 300 - 48 }));
  });

  it("loads an older page when ▲ is pressed at the first prompt", () => {
    const onLoad = vi.fn();
    const top: Row[] = [{ role: "user", text: "Only prompt", top: 100 }];
    render(<Transcript rows={top} older={{ hasMore: true, loading: false, onLoad }} />);
    expect(screen.getByTestId("prompt-nav-position").textContent).toBe("1 / 1+");
    fireEvent.click(screen.getByRole("button", { name: /previous prompt/i }));
    expect(onLoad).toHaveBeenCalledTimes(1);
    expect(scrollTo).not.toHaveBeenCalled();
  });

  it("sits above the transcript when inline, clear of the replies' pinned buttons", () => {
    render(<Transcript rows={rows} inline />);
    const nav = document.querySelector<HTMLElement>('[data-component="PromptNavigator"]')!;
    expect(nav.dataset.placement).toBe("inline");
    expect(nav.className).not.toMatch(/\bsticky\b/);
    expect(screen.getByTestId("scroll").contains(nav)).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: /next prompt/i }));
    expect(scrollTo).toHaveBeenLastCalledWith(expect.objectContaining({ top: 20 - 12 }));
  });

  it("is hidden when there are no prompts and nothing older", () => {
    render(<Transcript rows={[{ role: "assistant", text: "Hi", top: 0 }]} />);
    expect(screen.queryByRole("button", { name: /show your prompts/i })).toBeNull();
  });
});
