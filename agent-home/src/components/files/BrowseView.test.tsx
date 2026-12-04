// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  usePathname: () => "/files/browse",
}));

import { BrowseView, formatSize, previewKind, serverFileUrl } from "@/components/files/BrowseView";
import { SLOW_WAIT_MS } from "@/components/ui/SlowHint";
import { takePendingAttachments } from "@/lib/chat/pending-attachments";
import type { BrowseEntry, BrowsePlace } from "@/types";

const PLACES: BrowsePlace[] = [
  { id: "net-jensen", kind: "network", name: "Jensen-New", vpn: "HSD", shared: false,
    trusted_for_import: false, mounted: true, error: null },
  { id: "workspace", kind: "workspace", name: "Workspace" },
];

function entry(over: Partial<BrowseEntry>): BrowseEntry {
  return { name: "a", path: "a", kind: "file", size: 10, modified_at: "2026-10-17T00:00:00Z", ...over };
}

const LISTINGS: Record<string, BrowseEntry[]> = {
  "net-jensen:": [
    entry({ name: "Offers", path: "Offers", kind: "directory", size: null }),
    entry({ name: "quote.zip", path: "quote.zip", size: 2048 }),
  ],
  "net-jensen:Offers": [entry({ name: "offer.pdf", path: "Offers/offer.pdf", size: 412 * 1024 })],
};

let calls: { url: string; init?: RequestInit }[];

beforeEach(() => {
  calls = [];
  push.mockReset();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      const u = new URL(url, "http://x");
      if (u.pathname === "/api/browse/places") return Response.json({ places: PLACES });
      if (u.pathname === "/api/browse/list") {
        const key = `${u.searchParams.get("place")}:${u.searchParams.get("path")}`;
        return Response.json({ place: "x", path: "", entries: LISTINGS[key] ?? [], truncated: false });
      }
      if (u.pathname === "/api/browse/save") return Response.json({ ok: true, assetId: "f1" });
      if (u.pathname === "/api/browse/attach")
        return Response.json({ path: "mia/x/offer.pdf", name: "offer.pdf", content_type: "application/pdf", size: 3 });
      return new Response("nope", { status: 404 });
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  sessionStorage.clear();
});

/** The CSS-timed "Still working…" line under a loading state (components/ui/SlowHint). */
function expectStillWorking() {
  const hint = screen.getByText(/Still working… a busy server can take a few more seconds/);
  expect(hint.getAttribute("data-component")).toBe("SlowHint");
  expect(hint.style.animationDelay).toBe(`${SLOW_WAIT_MS}ms`);
}

async function openJensen() {
  render(<BrowseView />);
  const btn = await screen.findAllByRole("button", { name: /Jensen-New/ });
  fireEvent.click(btn[0]);
  await screen.findAllByText("Offers");
}

describe("BrowseView", () => {
  it("lists places by group and says computer folders need Chrome/Edge here", async () => {
    render(<BrowseView />);
    expect((await screen.findAllByText("Jensen-New")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Workspace").length).toBeGreaterThan(0);
    expect(screen.getByText(/work in Chrome or Edge/)).toBeTruthy();
    expect(screen.getByText("via HSD VPN · read-only")).toBeTruthy();
  });

  it("opens one level at a time, folders first", async () => {
    await openJensen();
    const lists = calls.filter((c) => c.url.startsWith("/api/browse/list"));
    expect(lists).toHaveLength(1);
    fireEvent.click(screen.getAllByRole("button", { name: /Offers/ })[0]);
    await screen.findAllByText("offer.pdf");
    expect(calls.filter((c) => c.url.startsWith("/api/browse/list")).map((c) => c.url)).toEqual([
      "/api/browse/list?place=net-jensen&path=",
      "/api/browse/list?place=net-jensen&path=Offers",
    ]);
  });

  it("asks before saving from a folder not trusted for import", async () => {
    await openJensen();
    fireEvent.click(screen.getAllByRole("button", { name: /quote\.zip/ })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Save to my files" }));
    let dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.some((c) => c.url === "/api/browse/save")).toBe(false);

    fireEvent.click(await screen.findByRole("button", { name: "Save to my files" }));
    dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save to my files" }));
    await screen.findByText(/Saved to Files/);
    const save = calls.find((c) => c.url === "/api/browse/save");
    expect(JSON.parse(String(save?.init?.body))).toEqual({ place: "net-jensen", path: "quote.zip" });
  });

  it("'Ask the agent' attaches the file and opens chat with it pending", async () => {
    await openJensen();
    fireEvent.click(screen.getAllByRole("button", { name: /quote\.zip/ })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Ask the agent about this file" }));
    await waitFor(() => expect(push).toHaveBeenCalledOnce());
    expect(String(push.mock.calls[0][0])).toMatch(/^\/chat\?draft=/);
    expect(takePendingAttachments()).toEqual([
      { path: "mia/x/offer.pdf", name: "offer.pdf", content_type: "application/pdf", size: 3 },
    ]);
  });

  it("downloads through the BFF, never a raw path", async () => {
    await openJensen();
    fireEvent.click(screen.getAllByRole("button", { name: /quote\.zip/ })[0]);
    const link = await screen.findByRole("link", { name: "Download" });
    expect(link.getAttribute("href")).toBe(serverFileUrl("net-jensen", "quote.zip", true));
  });
});

describe("helpers", () => {
  it("formats sizes and picks a preview kind", () => {
    expect(formatSize(null)).toBe("—");
    expect(formatSize(2048)).toBe("2 KB");
    expect(formatSize(2.4 * 1024 * 1024)).toBe("2.4 MB");
    expect(previewKind("a.PNG")).toBe("image");
    expect(previewKind("notes.txt")).toBe("text");
    expect(previewKind("x.pdf")).toBe("pdf");
    expect(previewKind("x.xlsx")).toBe("none");
  });
});

describe("sorting and pages", () => {
  it("keeps folders first and sorts each column both ways", async () => {
    const { sortBrowse } = await import("@/components/files/BrowseView");
    const list = [
      entry({ name: "b.txt", path: "b.txt", size: 5, modified_at: "2026-01-02T00:00:00Z" }),
      entry({ name: "Zed", path: "Zed", kind: "directory", size: null }),
      entry({ name: "a10.txt", path: "a10.txt", size: 50, modified_at: "2026-01-01T00:00:00Z" }),
      entry({ name: "a9.txt", path: "a9.txt", size: 1, modified_at: "2026-01-03T00:00:00Z" }),
    ];
    const names = (k: "name" | "size" | "modified", d: "asc" | "desc") =>
      sortBrowse(list, k, d).map((e) => e.name);
    expect(names("name", "asc")).toEqual(["Zed", "a9.txt", "a10.txt", "b.txt"]);
    expect(names("name", "desc")).toEqual(["Zed", "b.txt", "a10.txt", "a9.txt"]);
    expect(names("size", "desc")).toEqual(["Zed", "a10.txt", "b.txt", "a9.txt"]);
    expect(names("modified", "desc")).toEqual(["Zed", "a9.txt", "b.txt", "a10.txt"]);
  });

  it("shows 50 rows a page and resorts from the column header", async () => {
    LISTINGS["net-jensen:"] = [
      entry({ name: "Offers", path: "Offers", kind: "directory", size: null }),
      ...Array.from({ length: 120 }, (_, i) =>
        entry({ name: `file-${String(i).padStart(3, "0")}.txt`, path: `f${i}`, size: i }),
      ),
    ];
    render(<BrowseView />);
    fireEvent.click((await screen.findAllByRole("button", { name: /Jensen-New/ }))[0]);
    await screen.findByText(/Page 1 of 3/);
    expect(document.querySelectorAll("tr[data-entry]")).toHaveLength(50);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText(/Page 2 of 3 · 51–100 of 121/)).toBeTruthy();
    fireEvent.click(document.querySelector('[data-sort="size"]') as HTMLElement);
    expect(screen.getByText(/Page 1 of 3/)).toBeTruthy();
    const rows = [...document.querySelectorAll("tr[data-entry]")].map((r) => r.getAttribute("data-entry"));
    expect(rows.slice(0, 2)).toEqual(["Offers", "f119"]);
  });

  it("shows skeleton places and rows while the places load", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const base = fetch as unknown as (url: string, init?: RequestInit) => Promise<Response>;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith("/api/browse/places")) await gate;
      return base(url, init);
    }));
    render(<BrowseView />);
    expect(document.querySelector('[data-component="PlacesSkeleton"]')).not.toBeNull();
    expect(document.querySelector('[data-component="BrowseSkeleton"]')).not.toBeNull();
    expect(screen.getByRole("status").textContent).toBe("Opening…");
    expectStillWorking();
    release();
    await screen.findAllByText("Jensen-New");
    expect(document.querySelector('[data-component="PlacesSkeleton"]')).toBeNull();
    expect(document.querySelector('[data-component="BrowseSkeleton"]')).toBeNull();
  });

  it("swaps the list for skeleton rows while a network folder opens", async () => {
    await openJensen();
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const base = fetch as unknown as (url: string, init?: RequestInit) => Promise<Response>;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith("/api/browse/list")) await gate;
      return base(url, init);
    }));
    fireEvent.click(screen.getAllByRole("button", { name: /Offers/ })[0]);
    const skeleton = await waitFor(() => {
      const el = document.querySelector('[data-component="BrowseSkeleton"]');
      expect(el).not.toBeNull();
      return el!;
    });
    expect(skeleton.getAttribute("aria-hidden")).toBe("true");
    expect(skeleton.querySelectorAll("[data-skeleton-row]").length).toBeGreaterThan(0);
    expect(document.querySelectorAll("tr[data-entry]")).toHaveLength(0);
    expect(screen.getByText(/network folders can take up to 15 s/)).toBeTruthy();
    expectStillWorking();
    release();
    await screen.findAllByText("offer.pdf");
    expect(document.querySelector('[data-component="BrowseSkeleton"]')).toBeNull();
  });

  it("shows the slow-folder hint over skeleton rows on the first open of a network place", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const base = fetch as unknown as (url: string, init?: RequestInit) => Promise<Response>;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith("/api/browse/list")) await gate;
      return base(url, init);
    }));
    render(<BrowseView />);
    fireEvent.click((await screen.findAllByRole("button", { name: /Jensen-New/ }))[0]);
    await waitFor(() => expect(document.querySelector('[data-component="BrowseSkeleton"]')).not.toBeNull());
    expect(screen.getByText(/network folders can take up to 15 s/)).toBeTruthy();
    expectStillWorking();
    release();
    await screen.findAllByText("Offers");
    expect(document.querySelector('[data-component="BrowseSkeleton"]')).toBeNull();
  });
});

describe("text preview", () => {
  it("maximizes to the full screen without the height cap and Esc minimizes back", async () => {
    const listing = LISTINGS["net-jensen:"];
    LISTINGS["net-jensen:"] = [
      entry({ name: "Offers", path: "Offers", kind: "directory", size: null }),
      entry({ name: "notes.txt", path: "notes.txt", size: 12 }),
    ];
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) =>
      url.startsWith("/api/browse/file") ? new Response("line 1\nline 2") : base(url, init),
    );
    try {
      await openJensen();
      fireEvent.click(screen.getAllByRole("button", { name: /notes\.txt/ })[0]);
      const pre = await screen.findByText(/line 1/);
      const panel = pre.closest<HTMLElement>('[data-component="BrowseFilePreview"]')!;
      expect(panel.closest('[data-component="BrowseFilePanel"]')).not.toBeNull();
      expect(pre.className).toContain("max-h-72");
      fireEvent.click(within(panel).getByRole("button", { name: "Maximize notes.txt" }));
      expect(panel.getAttribute("data-maximized")).toBe("true");
      expect(screen.getByRole("dialog", { name: "notes.txt" })).toBe(panel);
      expect(pre.className).not.toContain("max-h-");
      expect(pre.className).toContain("flex-1");
      const minimize = within(panel).getByRole("button", { name: "Minimize notes.txt" });
      // Focus moves in an effect after the click, which a busy CI runner may run late.
      await waitFor(() => expect(document.activeElement).toBe(minimize));
      // The text is in the Tab cycle, so keyboard users can scroll it.
      fireEvent.keyDown(minimize, { key: "Tab", shiftKey: true });
      expect(document.activeElement).toBe(pre);
      expect(pre.getAttribute("aria-label")).toBe("notes.txt");
      fireEvent.keyDown(window, { key: "Escape" });
      expect(panel.getAttribute("data-maximized")).toBe("false");
      expect(pre.className).toContain("max-h-72");
      expect(pre.hasAttribute("tabindex")).toBe(false);
      expect(screen.getByRole("button", { name: "Ask the agent about this file" })).toBeTruthy();
    } finally {
      LISTINGS["net-jensen:"] = listing;
    }
  });
});

describe("local copy first", () => {
  const SYNCED = "2026-11-30T02:00:00Z";
  const COPY = { available: true, state: "idle" as const, synced_at: SYNCED, progress: null };
  const FIRST = {
    available: false,
    state: "syncing" as const,
    synced_at: null,
    progress: { phase: "initial" as const, percent: 12, files_done: null, files_total: null },
  };

  const ROOT = [
    entry({ name: "Offers", path: "Offers", kind: "directory", size: null }),
    entry({ name: "quote.zip", path: "quote.zip", size: 2048 }),
  ];

  function serve(copy: typeof COPY | typeof FIRST) {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        const u = new URL(url, "http://x");
        if (u.pathname === "/api/browse/places")
          return Response.json({ places: [{ ...PLACES[0], copy }, PLACES[1]] });
        if (u.pathname === "/api/browse/list") {
          const key = `${u.searchParams.get("place")}:${u.searchParams.get("path")}`;
          const source = copy.available && u.searchParams.get("source") !== "live" ? "copy" : "live";
          const entries = key === "net-jensen:" ? ROOT : (LISTINGS[key] ?? []);
          return Response.json({ place: "net-jensen", path: "", entries,
            truncated: false, source, copy });
        }
        if (u.pathname === "/api/browse/save") return Response.json({ ok: true, assetId: "f1" });
        return new Response("nope", { status: 404 });
      }),
    );
  }

  const listCalls = () => calls.filter((c) => c.url.startsWith("/api/browse/list"));
  const banner = () => document.querySelector("[data-component=BrowseSource]") as HTMLElement;

  it("reads a finished copy, says so with its sync time, and keeps file reads on it", async () => {
    serve(COPY);
    await openJensen();
    expect(new URL(listCalls()[0].url, "http://x").searchParams.get("source")).toBeNull();
    expect(banner().dataset.source).toBe("copy");
    expect(banner().textContent).toMatch(/Local copy · last synced .*2026-11-30|Local copy · last synced \d\d:\d\d/);
    expect(screen.getAllByText(/local copy · synced/).length).toBeGreaterThan(0);

    fireEvent.click(screen.getAllByRole("button", { name: /quote\.zip/ })[0]);
    const download = await screen.findByRole("link", { name: "Download" });
    expect(download.getAttribute("href")).toBe(serverFileUrl("net-jensen", "quote.zip", true, "copy"));
    fireEvent.click(screen.getByRole("button", { name: "Save to my files" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save to my files" }));
    await screen.findByText(/Saved to Files/);
    const save = calls.find((c) => c.url === "/api/browse/save")!;
    expect(JSON.parse(String(save.init?.body))).toEqual({ place: "net-jensen", path: "quote.zip", source: "copy" });
  });

  it("switches to the live share and back", async () => {
    serve(COPY);
    await openJensen();
    fireEvent.click(screen.getByRole("button", { name: "Open live folder" }));
    await waitFor(() => expect(banner()?.dataset.source).toBe("live"));
    expect(new URL(listCalls().at(-1)!.url, "http://x").searchParams.get("source")).toBe("live");
    expect(banner().textContent).toContain("Live network folder");
    fireEvent.click(screen.getByRole("button", { name: "Use local copy" }));
    await waitFor(() => expect(banner()?.dataset.source).toBe("copy"));
    expect(new URL(listCalls().at(-1)!.url, "http://x").searchParams.get("source")).toBeNull();
  });

  it("never presents an unfinished first sync as the copy", async () => {
    serve(FIRST);
    await openJensen();
    expect(banner().dataset.source).toBe("live");
    expect(banner().textContent).toContain("The local copy is still being made (12%)");
    expect(screen.queryByRole("button", { name: "Use local copy" })).toBeNull();
    expect(screen.queryByText(/local copy · synced/)).toBeNull();
  });
});
