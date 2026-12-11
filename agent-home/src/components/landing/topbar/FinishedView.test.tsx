// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  resetActivityFinishedCache,
  setFinishedCache,
  type FinishedItem,
} from "@/lib/activity/finished";
import { FinishedView } from "./FinishedView";
import { mockActivity, mockStatus } from "./mockData";
import { TopBarView } from "./TopBar";

const NOW_SEC = 1_700_000_600;
const NOW = NOW_SEC * 1000;

const ITEM = (over: Partial<FinishedItem> = {}): FinishedItem => ({
  kind: "chat",
  id: "sess_1",
  name: "Q4 memo draft",
  finished_at: NOW_SEC - 360,
  href: "/?chat=sess_1",
  profile: "default",
  outcome: "done",
  ...over,
});

afterEach(() => {
  cleanup();
  resetActivityFinishedCache();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("FinishedView", () => {
  it("hides entirely when there are no finished items", () => {
    const { container } = render(<FinishedView items={[]} now={NOW} />);
    expect(container.querySelector('[data-component="FinishedView"]')).toBeNull();
  });

  it("renders count, kind labels, relative completion time, and outcome states", () => {
    const items: FinishedItem[] = [
      ITEM({ kind: "chat", id: "c1", name: "Daily standup", finished_at: NOW_SEC - 360, outcome: "done" }),
      ITEM({
        kind: "project_chat",
        id: "pc1",
        name: "Digest chat",
        finished_at: NOW_SEC - 120,
        href: "/projects/digest?chat=open",
        outcome: "error",
      }),
      ITEM({
        kind: "project_run",
        id: "r1",
        name: "Monday digest #4",
        finished_at: NOW_SEC - 60,
        href: "/projects/digest/runs/4",
        outcome: "failed",
      }),
      ITEM({
        kind: "project_run",
        id: "r2",
        name: "Friday brief #2",
        finished_at: NOW_SEC - 180,
        href: "/projects/brief/runs/2",
        outcome: "cancelled",
      }),
    ];

    const { container } = render(<FinishedView items={items} now={NOW} />);
    const bar = container.querySelector('[data-component="FinishedView"]')!;
    expect(bar.getAttribute("data-stale")).toBeNull();
    expect(within(bar as HTMLElement).getByTestId("finished-count").textContent).toBe("4");
    expect(bar.textContent).toContain("Finished");
    expect(bar.textContent).toContain("not yet viewed");

    const chips = container.querySelectorAll('[data-component="FinishedChip"]');
    expect(chips).toHaveLength(4);
    expect(chips[0]!.getAttribute("data-outcome")).toBe("done");
    expect(chips[0]!.textContent).toContain("Chat");
    expect(chips[0]!.textContent).toContain("Daily standup");
    expect(chips[0]!.textContent).toContain("done 6m ago");

    expect(chips[1]!.getAttribute("data-outcome")).toBe("error");
    expect(chips[1]!.textContent).toContain("Project chat");
    expect(chips[1]!.textContent).toContain("error 2m ago");

    expect(chips[2]!.getAttribute("data-outcome")).toBe("failed");
    expect(chips[2]!.textContent).toContain("Project run");
    expect(chips[2]!.textContent).toContain("failed 1m ago");

    expect(chips[3]!.getAttribute("data-outcome")).toBe("cancelled");
    expect(chips[3]!.textContent).toContain("cancelled 3m ago");
  });

  it("marks an item seen when its chip is clicked", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const item = ITEM();
    setFinishedCache([item]);

    render(<FinishedView items={[item]} now={NOW} />);
    const link = screen.getByRole("link", { name: /Q4 memo draft/ });
    expect(link.getAttribute("href")).toBe("/?chat=sess_1");
    fireEvent.click(link);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/activity/finished/seen");
    expect((init as RequestInit).method).toBe("POST");
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ kind: "chat", id: "sess_1" });
  });

  it("dismisses a single item when its × button is clicked", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const item = ITEM();
    setFinishedCache([item]);

    render(<FinishedView items={[item]} now={NOW} />);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss Q4 memo draft" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/activity/finished/dismiss");
    expect((init as RequestInit).method).toBe("POST");
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ kind: "chat", id: "sess_1" });
  });

  it("clears all items when Clear all is clicked", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const items = [ITEM({ id: "a" }), ITEM({ id: "b", name: "Second" })];
    setFinishedCache(items);

    render(<FinishedView items={items} now={NOW} />);
    fireEvent.click(screen.getByRole("button", { name: "Clear all" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/activity/finished/clear");
    expect((init as RequestInit).method).toBe("POST");
  });

  it("mounts below RunningStripView inside TopBarView when items exist", () => {
    const { container } = render(
      <TopBarView
        status={mockStatus()}
        activity={mockActivity()}
        finished={{
          items: [ITEM()],
          loaded: true,
          stale: false,
          now: NOW,
          refresh: vi.fn(),
        }}
        needsYou={{ count: 0, blocking: 0, items: [], stale: false }}
        onOpenNeedsYou={vi.fn()}
      />,
    );
    const header = container.querySelector('[data-component="TopBar"]')!;
    const running = header.querySelector('[data-component="RunningStrip"]');
    const finished = header.querySelector('[data-component="FinishedView"]');
    expect(running).not.toBeNull();
    expect(finished).not.toBeNull();
    expect(running!.compareDocumentPosition(finished!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
