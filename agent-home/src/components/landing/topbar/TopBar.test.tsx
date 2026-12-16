// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { resetActivityRunningCache } from "@/components/ui/useActivityRunning";
import { resetStatusSummaryCache } from "@/components/ui/useStatusSummary";

import {
  MOCK_ACTIVITY,
  MOCK_NEEDS_YOU,
  MOCK_SCHEDULED,
  MOCK_SUMMARY,
  mockActivity,
  mockStatus,
} from "./mockData";
import { TopBar, TopBarView } from "./TopBar";
import { resetNeedsYouCache } from "./useNeedsYou";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), refresh: vi.fn(), push: vi.fn() }) }));

afterEach(() => {
  cleanup();
  resetStatusSummaryCache();
  resetActivityRunningCache();
  resetNeedsYouCache();
  vi.restoreAllMocks();
});

const needsYou = { count: 3, blocking: 1, items: MOCK_NEEDS_YOU, stale: false };

describe("TopBarView", () => {
  it("has the mark, health, needs-you badge and account control", () => {
    const onOpen = vi.fn();
    render(
      <TopBarView status={mockStatus()} activity={mockActivity()} needsYou={needsYou} onOpenNeedsYou={onOpen} />,
    );
    const header = screen.getByRole("banner");
    expect(within(header).getByText("Aquarium")).toBeTruthy();
    expect(within(header).getByRole("link", { name: "Open the Aquarium dashboard" }).getAttribute("href")).toBe("/aquarium");
    expect(header.querySelectorAll('[data-component="HealthPill"]')).toHaveLength(3);
    expect(header.querySelector('[data-fit-show="health"] [data-component="HealthPill"]')?.getAttribute("data-variant")).toBe(
      "compact",
    );
    for (const step of ["updated", "aquarium-label", "health", "needs-text", "identity", "brand-label"]) {
      expect(header.querySelector(`[data-fit-hide="${step}"]`), step).toBeTruthy();
    }
    expect(within(header).getByRole("button", { name: /Account/ })).toBeTruthy();
    const badges = header.querySelectorAll<HTMLButtonElement>('[data-component="NeedsYouBadge"]');
    expect(badges).toHaveLength(2);
    badges.forEach((b) => fireEvent.click(b));
    fireEvent.click(screen.getByText("See all"));
    expect(onOpen).toHaveBeenCalledTimes(3);
  });

  it("renders RunningView and attention banner below the bar", () => {
    render(<TopBarView status={mockStatus()} activity={mockActivity()} needsYou={needsYou} />);
    expect(screen.getByTestId("running-count").textContent).toBe(String(MOCK_ACTIVITY.length));
    expect(document.querySelector('[data-component="AttentionBanner"][data-blocking]')).toBeTruthy();
  });

  it("has no bars tab without a bars prop, and shows every bar", () => {
    render(<TopBarView status={mockStatus()} activity={mockActivity()} needsYou={needsYou} pinned={<div data-component="Pinned" />} />);
    expect(screen.queryByRole("button", { name: /running, finished and pinned bars/ })).toBeNull();
    expect(document.querySelector('[data-component="Pinned"]')).toBeTruthy();
  });

  it("puts a small arrow tab under the logo that hides and shows the bars", () => {
    const onToggle = vi.fn();
    const { rerender } = render(
      <TopBarView
        status={mockStatus()}
        activity={mockActivity()}
        needsYou={needsYou}
        bars={{ open: true, onToggle }}
        pinned={<div data-component="Pinned" />}
        hasPinned
      />,
    );
    const tab = screen.getByRole("button", { name: "Hide running, finished and pinned bars" });
    expect(tab.textContent).toBe("▴");
    expect(tab.getAttribute("aria-expanded")).toBe("true");
    expect(tab.closest('[data-testid="top-bar-row"]')).toBeTruthy();
    expect(screen.getByTestId("running-count")).toBeTruthy();
    fireEvent.click(tab);
    expect(onToggle).toHaveBeenCalledOnce();
    rerender(
      <TopBarView
        status={mockStatus()}
        activity={mockActivity()}
        needsYou={needsYou}
        bars={{ open: false, onToggle }}
        pinned={<div data-component="Pinned" />}
        hasPinned
      />,
    );
    const closed = screen.getByRole("button", { name: "Show running, finished and pinned bars" });
    expect(closed.textContent).toBe("▾");
    expect(screen.queryByTestId("running-count")).toBeNull();
    expect(document.querySelector('[data-component="Pinned"]')).toBeNull();
    expect(document.querySelector('[data-component="AttentionBanner"]')).toBeTruthy();
  });

  it("shows the tab only on wide screens in phone chat when running work is the only bar", () => {
    const { rerender } = render(
      <TopBarView compact status={mockStatus()} activity={mockActivity()} needsYou={needsYou} bars={{ open: false, onToggle: () => {} }} />,
    );
    const tab = () => screen.getByRole("button", { name: /running, finished and pinned bars/ });
    expect(tab().className).toContain("hidden lg:inline-flex");
    rerender(
      <TopBarView compact status={mockStatus()} activity={mockActivity()} needsYou={needsYou} bars={{ open: false, onToggle: () => {} }} hasPinned />,
    );
    expect(tab().className).not.toContain("hidden");
  });

  it("hides the tab when every bar is empty", () => {
    render(
      <TopBarView
        status={mockStatus()}
        activity={mockActivity({ items: [] })}
        needsYou={needsYou}
        bars={{ open: false, onToggle: () => {} }}
      />,
    );
    expect(screen.queryByRole("button", { name: /running, finished and pinned bars/ })).toBeNull();
  });

  it("places ScheduledButton in the top bar between HealthPill and Aquarium dashboard, and renders RunningView below", () => {
    render(
      <TopBarView status={mockStatus()} activity={mockActivity({ scheduled: MOCK_SCHEDULED })} needsYou={needsYou} />,
    );
    const header = screen.getByRole("banner");
    const strip = document.querySelector('[data-component="RunningView"]')!;
    expect(strip.className).toContain("flex");
    expect(header.contains(strip)).toBe(false);
    expect(strip.querySelectorAll('[role="listitem"]')).toHaveLength(MOCK_ACTIVITY.length);
    expect(strip.querySelector('[data-component="ScheduledButton"]')).toBeNull();

    const buttons = header.querySelectorAll('[data-component="ScheduledButton"]');
    expect([...buttons].map((b) => b.getAttribute("data-variant"))).toEqual(["full", "compact"]);

    const health = header.querySelector('[data-fit-hide="health"]')!;
    const fullScheduled = buttons[0];
    const aquarium = within(header).getByRole("link", { name: "Open the Aquarium dashboard" });
    expect(health.compareDocumentPosition(fullScheduled) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(fullScheduled.compareDocumentPosition(aquarium) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("hides ScheduledButton when scheduled total and paused are both zero", () => {
    render(
      <TopBarView
        status={mockStatus()}
        activity={mockActivity({ scheduled: { ...MOCK_SCHEDULED, total: 0, projects: 0, cards: 0, cron_jobs: 0, paused: 0 } })}
        needsYou={needsYou}
      />,
    );
    expect(document.querySelector('[data-component="ScheduledButton"]')).toBeNull();
  });

  it("shows ScheduledButton when active total is zero but paused schedules exist", () => {
    render(
      <TopBarView
        status={mockStatus()}
        activity={mockActivity({
          scheduled: { ...MOCK_SCHEDULED, total: 0, projects: 0, cards: 0, cron_jobs: 0, paused: 1, next_run_at: null },
        })}
        needsYou={needsYou}
      />,
    );
    const buttons = document.querySelectorAll('[data-component="ScheduledButton"]');
    expect(buttons).toHaveLength(2);
    expect(buttons[0].getAttribute("data-paused")).toBe("1");
  });

  it("uses a supplied account slot", () => {
    render(
      <TopBarView
        status={mockStatus()}
        activity={mockActivity({ items: [] })}
        needsYou={{ count: 0, blocking: 0, items: [], stale: false }}
        account={<span>custom account</span>}
      />,
    );
    expect(screen.getByText("custom account")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Account/ })).toBeNull();
    expect(document.querySelector('[data-component="RunningView"]')).toBeNull();
    expect(document.querySelector('[data-component="AttentionBanner"]')).toBeNull();
  });

  it("has no panel toggle beside the logo and shows the account name and role", () => {
    render(
      <TopBarView
        status={mockStatus()}
        activity={mockActivity()}
        needsYou={needsYou}
        accountName="Yan"
        accountRole="owner"
      />,
    );
    const brand = document.querySelector('[data-component="brand"]')!;
    expect(brand.querySelectorAll("button")).toHaveLength(0);
    expect(document.querySelector('[data-action="toggle-sidebar"]')).toBeNull();
    expect(screen.getByRole("button", { name: "Account: Yan, Owner" })).toBeTruthy();
    expect(screen.getByTestId("account-identity").textContent).toBe("YanOwner");
  });
});

describe("TopBar", () => {
  it("reads status, activity and needs-you through the shared hooks", async () => {
    const json = (body: unknown) =>
      new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith("/api/status/summary")) return json(MOCK_SUMMARY);
      if (url.startsWith("/api/activity/running")) return json({ items: MOCK_ACTIVITY, scheduled: MOCK_SCHEDULED });
      if (url.startsWith("/api/needs-you"))
        return json({ items: MOCK_NEEDS_YOU, count: 3, by_severity: { blocking: 1, approval: 1, review: 1, fyi: 0 }, collected_at: 1 });
      return new Response("nope", { status: 404 });
    });
    render(<TopBar />);
    expect((await screen.findAllByRole("button", { name: /^3 items need you/ })).map((b) => b.textContent)).toContain(
      "3 need you",
    );
    expect(await screen.findByText("23%")).toBeTruthy();
    expect((await screen.findByTestId("running-count")).textContent).toBe(String(MOCK_ACTIVITY.length));
    expect(screen.getAllByTestId("scheduled-count").map((n) => n.textContent)).toEqual(["6", "6"]);
    const urls = fetchSpy.mock.calls.map((c) => String(c[0]));
    expect(urls.filter((u) => u.startsWith("/api/status/summary"))).toHaveLength(1);
    expect(urls.filter((u) => u.startsWith("/api/activity/running"))).toHaveLength(1);
  });

  it("still renders the bar when the needs-you route is missing", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response("nope", { status: 404 }));
    render(<TopBar />);
    await waitFor(() =>
      expect(document.querySelector('[data-component="NeedsYouBadge"]')!.getAttribute("data-stale")).toBe("true"),
    );
    expect(screen.getByRole("banner")).toBeTruthy();
  });
});

describe("TopBarView compact (phone chat page)", () => {
  it("folds the running bar and attention card into the compact top bar, keeping one blocking line", () => {
    const onOpen = vi.fn();
    render(
      <TopBarView
        compact
        status={mockStatus()}
        activity={mockActivity({ scheduled: MOCK_SCHEDULED })}
        needsYou={needsYou}
        onOpenNeedsYou={onOpen}
      />,
    );
    expect(document.querySelector('[data-component="RunningView"]')!.className).toContain("hidden lg:flex");
    expect(document.querySelector('[data-component="AttentionBanner"]')).toBeNull();
    const pill = screen.getByRole("button", { name: "4 working — show what's running" });
    expect(pill.textContent).toContain("4");
    expect(screen.getByRole("button", { name: "Open Aquarium menu" })).toBeTruthy();
    expect(document.querySelector('header [data-component="ScheduledButton"][data-variant="compact"]')).toBeTruthy();
    const strip = document.querySelector<HTMLButtonElement>('[data-component="AttentionStrip"]')!;
    expect(strip.textContent).toContain("1 blocking");
    expect(strip.className).toContain("h-11");
    fireEvent.click(strip);
    expect(onOpen).toHaveBeenCalledTimes(1);
    fireEvent.click(pill);
    expect(document.querySelector('[data-component="ActivitySheet"]')).toBeTruthy();
  });

  it("shows no strip when nothing blocks — the bell carries the count", () => {
    const calm = { ...needsYou, blocking: 0, items: MOCK_NEEDS_YOU.filter((i) => i.severity !== "blocking") };
    render(<TopBarView compact status={mockStatus()} activity={mockActivity()} needsYou={calm} />);
    expect(document.querySelector('[data-component="AttentionStrip"]')).toBeNull();
    expect(document.querySelectorAll('[data-component="NeedsYouBadge"]').length).toBeGreaterThan(0);
  });

  it("keeps the full layout when not compact", () => {
    render(<TopBarView status={mockStatus()} activity={mockActivity()} needsYou={needsYou} />);
    expect(document.querySelector('[data-component="ActivityPill"]')).toBeNull();
    expect(document.querySelector('[data-component="CoralMenuButton"]')).toBeNull();
    expect(document.querySelector('[data-component="AttentionStrip"]')).toBeNull();
  });
});
