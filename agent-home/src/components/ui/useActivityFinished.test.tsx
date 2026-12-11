// @vitest-environment jsdom
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useMarkFinishedSeen } from "@/lib/activity/useMarkFinishedSeen";
import type { ActivityItem } from "@/types";
import { resetActivityFinishedCache, useActivityFinished } from "./useActivityFinished";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

afterEach(() => {
  cleanup();
  resetActivityFinishedCache();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Probe({ running }: { running?: ActivityItem[] }) {
  const state = useActivityFinished(running);
  return (
    <div
      data-count={state.items.length}
      data-stale={state.stale ? "true" : "false"}
      data-loaded={state.loaded ? "true" : "false"}
      data-names={state.items.map((i) => i.name).join(",")}
    />
  );
}

describe("useActivityFinished", () => {
  it("loads finished items and degrades gracefully on 404", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response("Not found", { status: 404 }));
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(<Probe />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await waitFor(() => {
      const el = container.firstElementChild!;
      expect(el.getAttribute("data-count")).toBe("0");
      expect(el.getAttribute("data-stale")).toBe("false");
      expect(el.getAttribute("data-loaded")).toBe("true");
    });
  });

  it("keeps last good items and marks stale on subsequent error", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        json({
          items: [
            {
              kind: "chat",
              id: "c1",
              name: "Memo",
              finished_at: 1_700_000_000,
              href: "/?chat=c1",
              profile: "default",
              outcome: "done",
            },
          ],
        }),
      )
      .mockResolvedValueOnce(new Response("boom", { status: 500 }));
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(<Probe />);
    await waitFor(() => expect(container.firstElementChild!.getAttribute("data-names")).toBe("Memo"));

    window.dispatchEvent(new Event("focus"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await waitFor(() => {
      const el = container.firstElementChild!;
      expect(el.getAttribute("data-names")).toBe("Memo");
      expect(el.getAttribute("data-stale")).toBe("true");
    });
  });

  it("refetches immediately when a running item disappears", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json({ items: [] }))
      .mockResolvedValueOnce(
        json({
          items: [
            {
              kind: "chat",
              id: "c1",
              name: "Just finished",
              finished_at: 1_700_000_100,
              href: "/?chat=c1",
              profile: "default",
              outcome: "done",
            },
          ],
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const runningItem: ActivityItem = {
      kind: "chat",
      id: "c1",
      name: "Working",
      started_at: 1_700_000_000,
      href: "/?chat=c1",
      profile: "default",
      status: "running",
    };

    const { container, rerender } = render(<Probe running={[runningItem]} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    rerender(<Probe running={[]} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(container.firstElementChild!.getAttribute("data-names")).toBe("Just finished"));
  });
});

function SeenProbe({ id, active, busy }: { id: string | null; active: boolean; busy: boolean }) {
  useMarkFinishedSeen("chat", id, active, busy);
  return null;
}

describe("useMarkFinishedSeen", () => {
  it("marks seen on open and again when a turn finishes while open", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const { rerender } = render(<SeenProbe id="c1" active busy={false} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    // Starts a new turn -> no seen call while busy.
    rerender(<SeenProbe id="c1" active busy />);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Turn completes while page is still open -> marks seen again.
    rerender(<SeenProbe id="c1" active busy={false} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe("/api/activity/finished/seen");
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ kind: "chat", id: "c1" });
  });
});
