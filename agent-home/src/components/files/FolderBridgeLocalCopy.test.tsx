// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FolderBridgeView } from "@/components/files/FolderBridgeView";
import type { CopyState, CopyView } from "@/lib/folder-bridge/localCopy";

const copies = vi.hoisted(() => ({
  state: { copies: {}, progress: {} } as CopyState,
  enable: vi.fn(async () => ({})),
  disable: vi.fn(async () => {}),
  sync: vi.fn(async () => ({})),
}));

vi.mock("@/lib/folder-bridge/handles", () => ({
  addFolder: vi.fn(),
  fileSystemAccessSupported: () => true,
  folderPickerSupported: () => true,
  getFolderHandle: vi.fn(),
  reapproveFolder: vi.fn(),
  refreshFolder: vi.fn(),
  removeFolder: vi.fn(),
  restoreFolders: async () => [
    { id: "fq1", label: "Quotations 2026", permission: "granted", trusted: false },
    { id: "fd2", label: "Desktop scans", permission: "granted", trusted: false },
  ],
  setFolderTrusted: vi.fn(),
}));

vi.mock("@/lib/folder-bridge/transport", () => ({
  connectFolderBridge: vi.fn(),
  disconnectFolderBridge: vi.fn(),
  getImportProgress: () => null,
  getStatus: () => "connected",
  subscribeImportProgress: () => () => {},
  subscribeStatus: () => () => {},
}));

vi.mock("@/lib/folder-bridge/localCopy", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/folder-bridge/localCopy")>()),
  getCopyState: () => copies.state,
  getServerCopyState: () => copies.state,
  subscribeCopies: () => () => {},
  startCatchUpScheduler: () => () => {},
  enableLocalCopy: copies.enable,
  disableLocalCopy: copies.disable,
  syncFolder: copies.sync,
  setCopyInterval: vi.fn(),
}));

const HOUR = 3_600_000;

function view(over: Partial<CopyView> = {}): CopyView {
  return {
    folderId: "fq1",
    label: "Quotations 2026",
    intervalHours: 24,
    lastSyncAt: new Date(Date.now() - 3 * HOUR).toISOString(),
    nextDueAt: new Date(Date.now() + 21 * HOUR).toISOString(),
    due: false,
    files: 842,
    bytes: 1.1 * 1024 ** 3,
    lastResult: { added: 4, changed: 1, removed: 0 },
    lastError: null,
    syncing: false,
    ...over,
  };
}

beforeEach(() => {
  copies.state = { copies: { fq1: view() }, progress: {} };
  vi.spyOn(globalThis, "fetch").mockImplementation(
    async () => new Response(JSON.stringify({ folders: [], vpns: [] }), { status: 200 }),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  copies.enable.mockClear();
  copies.disable.mockClear();
});

describe("FolderBridgeView local copy", () => {
  it("shows the copy's status, interval, Sync now and the tab-open note", async () => {
    render(<FolderBridgeView />);
    await screen.findByText("Quotations 2026");
    expect(screen.getByText("live folder on your Mac")).toBeTruthy();
    expect(
      screen.getByText(
        "842 files · 1.1 GB · synced 3 h ago (+4 added, 1 changed, 0 removed) · next catch-up in 21 h",
      ),
    ).toBeTruthy();
    expect((screen.getByLabelText("Catch-up interval in hours") as HTMLInputElement).value).toBe("24");
    expect(screen.getByRole("button", { name: "Sync now" })).toBeTruthy();
    expect(screen.getByText(/Browser folders only catch up while this tab is open and connected/)).toBeTruthy();
    expect(screen.getByText(/Folders with a\s+local copy stay readable after you close the tab/)).toBeTruthy();
  });

  it("the Local copy toggle is user-only and turning it on starts the copy", async () => {
    render(<FolderBridgeView />);
    await screen.findByText("Desktop scans");
    const toggles = screen.getAllByRole("checkbox", { name: "Local copy" });
    expect(toggles.every((t) => t.closest("[data-appmcp-deny]"))).toBe(true);
    fireEvent.click(toggles[1]);
    await waitFor(() => expect(copies.enable).toHaveBeenCalledWith("fd2", "Desktop scans"));
  });

  it("turning it off asks first and only deletes after confirming", async () => {
    render(<FolderBridgeView />);
    await screen.findByText("Quotations 2026");
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Local copy" })[0]);
    expect(await screen.findByText("Turn off local copy?")).toBeTruthy();
    expect(
      screen.getByText(
        "The copy of Quotations 2026 on this server (842 files · 1.1 GB) is deleted. While this tab is closed, the agent can no longer read this folder. The original files are not touched.",
      ),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByText("Turn off local copy?")).toBeNull());
    expect(copies.disable).not.toHaveBeenCalled();
    fireEvent.click(screen.getAllByRole("checkbox", { name: "Local copy" })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Turn off and delete copy" }));
    await waitFor(() => expect(copies.disable).toHaveBeenCalledWith("fq1"));
  });

  it("shows a stopped sync's error", async () => {
    copies.state = { copies: { fq1: view({ lastError: "The server's disk is full" }) }, progress: {} };
    render(<FolderBridgeView />);
    expect(await screen.findByText("Sync stopped: The server's disk is full")).toBeTruthy();
  });

  it("lists copies of folders this browser no longer has", async () => {
    copies.state = {
      copies: { fq1: view(), fz9: view({ folderId: "fz9", label: "Old pick" }) },
      progress: {},
    };
    render(<FolderBridgeView />);
    expect(await screen.findByText("Old pick")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Delete copy" })).toBeTruthy();
  });
});
