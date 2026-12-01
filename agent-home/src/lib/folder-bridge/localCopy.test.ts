// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  __resetLocalCopyForTest,
  computeDelta,
  disableLocalCopy,
  enableLocalCopy,
  getCopyState,
  runDueCatchUps,
  syncFolder,
  validInterval,
} from "@/lib/folder-bridge/localCopy";
import type { DirectoryHandleLike, FileHandleLike } from "@/lib/folder-bridge/types";

// An in-memory stand-in for app_mcp/localcopy.py behind the folder WebSocket.
const server = vi.hoisted(() => ({
  files: new Map<string, { data: Uint8Array; mtime: number }>(),
  dirs: new Set<string>(),
  parts: new Map<string, number[]>(),
  copy: null as Record<string, unknown> | null,
  requests: [] as string[],
  failChunks: false,
}));
const handles = vi.hoisted(() => ({ root: null as unknown, permission: "granted" }));

vi.mock("@/lib/folder-bridge/handles", () => ({
  getFolderHandle: () => handles.root,
  getFolderPermission: () => handles.permission,
}));

vi.mock("@/lib/folder-bridge/transport", () => ({
  getStatus: () => "connected",
  subscribeStatus: () => () => {},
  copyRequest: async (op: string, p: Record<string, unknown> = {}) => {
    server.requests.push(op);
    const view = () => ({ ...server.copy });
    switch (op) {
      case "status":
        return { ok: true, copies: server.copy ? [view()] : [] };
      case "enable":
        server.copy = {
          folderId: p.folderId,
          label: p.label,
          intervalHours: p.intervalHours,
          lastSyncAt: null,
          nextDueAt: new Date().toISOString(),
          due: true,
          files: 0,
          bytes: 0,
          lastResult: null,
          lastError: null,
          syncing: false,
        };
        return { ok: true, copy: view() };
      case "disable":
        server.copy = null;
        server.files.clear();
        return { ok: true };
      case "begin":
        return {
          ok: true,
          copy: view(),
          files: Object.fromEntries(
            [...server.files].map(([k, v]) => [k, [v.data.length, v.mtime]]),
          ),
          dirs: [...server.dirs],
        };
      case "remove":
        for (const path of p.paths as string[]) {
          server.dirs.delete(path);
          for (const k of [...server.files.keys(), ...server.dirs]) {
            if (k === path || k.startsWith(`${path}/`)) {
              server.files.delete(k);
              server.dirs.delete(k);
            }
          }
        }
        return { ok: true };
      case "mkdirs":
        for (const path of p.paths as string[]) server.dirs.add(path);
        return { ok: true };
      case "commit":
        server.copy = {
          ...server.copy,
          lastSyncAt: new Date().toISOString(),
          nextDueAt: new Date(Date.now() + 86_400_000).toISOString(),
          due: false,
          files: p.files,
          bytes: p.bytes,
          lastResult: { added: p.added, changed: p.changed, removed: p.removed },
        };
        return { ok: true, copy: view() };
      case "fail":
        server.copy = { ...server.copy, lastError: p.detail };
        return { ok: true, copy: view() };
    }
    return { ok: false, detail: "?" };
  },
  copyChunk: async (h: Record<string, unknown>, data: Uint8Array) => {
    if (server.failChunks) {
      return { ok: false, detail: "The server's disk is full; the local copy stopped." };
    }
    const path = h.path as string;
    const have = server.parts.get(path) ?? [];
    if (h.offset !== have.length) return { ok: false, received: have.length, detail: "offset mismatch" };
    have.push(...data);
    if (have.length < (h.size as number)) {
      server.parts.set(path, have);
      return { ok: true, received: have.length };
    }
    server.parts.delete(path);
    server.files.set(path, { data: Uint8Array.from(have), mtime: h.mtime as number });
    return { ok: true, received: have.length, done: true };
  },
}));

type Tree = { [name: string]: Tree | { text: string; mtime: number } };

function fileHandle(name: string, text: string, mtime: number): FileHandleLike {
  return {
    kind: "file",
    name,
    getFile: async () => new File([text], name, { lastModified: mtime }),
  };
}

function dirHandle(name: string, tree: Tree): DirectoryHandleLike {
  return {
    kind: "directory",
    name,
    async *entries() {
      for (const [child, node] of Object.entries(tree)) {
        yield [
          child,
          "text" in node && typeof node.text === "string"
            ? fileHandle(child, node.text as string, node.mtime as number)
            : dirHandle(child, node as Tree),
        ] as [string, DirectoryHandleLike | FileHandleLike];
      }
    },
  } as unknown as DirectoryHandleLike;
}

const text = (path: string) => new TextDecoder().decode(server.files.get(path)?.data);

beforeEach(() => {
  __resetLocalCopyForTest({ chunkBytes: 3 });
  server.files.clear();
  server.dirs.clear();
  server.parts.clear();
  server.copy = null;
  server.requests = [];
  server.failChunks = false;
  handles.permission = "granted";
  localStorage.clear();
});

afterEach(() => vi.restoreAllMocks());

describe("computeDelta", () => {
  it("finds added, changed and removed files, and only top-most removed folders", () => {
    const delta = computeDelta(
      {
        files: new Map([
          ["a.txt", { size: 1, lastModified: 10 }],
          ["b.txt", { size: 2, lastModified: 99 }],
          ["new/c.txt", { size: 3, lastModified: 1 }],
        ]),
        dirs: ["new"],
      },
      {
        files: { "a.txt": [1, 10], "b.txt": [2, 20], "old/x.txt": [1, 1], "gone.txt": [1, 1] },
        dirs: ["old", "old/deep"],
      },
    );
    expect(delta.upload.sort()).toEqual(["b.txt", "new/c.txt"]);
    expect([delta.added, delta.changed]).toEqual([1, 1]);
    expect(delta.removed).toEqual(["gone.txt", "old"]);
    expect(delta.mkdirs).toEqual(["new"]);
  });
});

describe("validInterval", () => {
  it("accepts whole hours from 1 to 720", () => {
    expect([1, 24, 720].every(validInterval)).toBe(true);
    expect([0, 721, 1.5, Number.NaN].some(validInterval)).toBe(false);
  });
});

describe("sync", () => {
  it("turning it on copies everything right away, then catches up with only the changes", async () => {
    const tree: Tree = {
      "readme.md": { text: "hello", mtime: 1 },
      quotes: { "q1.txt": { text: "steel beams", mtime: 2 }, old: { "q0.txt": { text: "x", mtime: 3 } } },
    };
    handles.root = dirHandle("Docs", tree);
    await enableLocalCopy("fabc1", "Docs");
    const first = await syncFolder("fabc1"); // joins the sync enable started
    expect(first.lastResult).toEqual({ added: 3, changed: 0, removed: 0 });
    expect(text("quotes/q1.txt")).toBe("steel beams");
    expect(getCopyState().copies.fabc1.files).toBe(3);

    tree["readme.md"] = { text: "hello again", mtime: 9 };
    (tree.quotes as Tree)["q2.txt"] = { text: "new", mtime: 4 };
    delete (tree.quotes as Tree).old;
    server.requests = [];
    const second = await syncFolder("fabc1");
    expect(second.lastResult).toEqual({ added: 1, changed: 1, removed: 1 });
    expect(text("readme.md")).toBe("hello again");
    expect(server.files.has("quotes/old/q0.txt")).toBe(false);
    expect(server.requests).toEqual(["begin", "remove", "commit"]);
    expect(getCopyState().progress.fabc1).toBeUndefined();
    // The settings + last sync survive a reload through the cache.
    expect(JSON.parse(localStorage.getItem("folder-bridge-local-copies")!).fabc1.lastSyncAt).toBeTruthy();
  });

  it("a write failure stops the sync and keeps the error for the folder", async () => {
    handles.root = dirHandle("Docs", { "a.txt": { text: "abc", mtime: 1 } });
    await enableLocalCopy("fabc1", "Docs").catch(() => {});
    server.failChunks = true;
    await expect(syncFolder("fabc1")).rejects.toThrow(/disk is full/);
    expect(getCopyState().copies.fabc1.lastError).toMatch(/disk is full/);
  });

  it("refuses to sync a folder that needs re-approval", async () => {
    handles.root = dirHandle("Docs", {});
    handles.permission = "prompt";
    await expect(syncFolder("fabc1")).rejects.toThrow(/Approve this folder again/);
  });

  it("an overdue catch-up starts when the page connects", async () => {
    handles.root = dirHandle("Docs", { "a.txt": { text: "abc", mtime: 1 } });
    server.copy = {
      folderId: "fabc1",
      label: "Docs",
      intervalHours: 24,
      lastSyncAt: new Date(Date.now() - 30 * 3_600_000).toISOString(),
      nextDueAt: new Date(Date.now() - 6 * 3_600_000).toISOString(),
      due: true,
      files: 0,
      bytes: 0,
      lastResult: null,
      lastError: null,
      syncing: false,
    };
    await runDueCatchUps();
    expect(text("a.txt")).toBe("abc");
    expect(server.requests).toContain("commit");
  });

  it("turning it off deletes the copy", async () => {
    handles.root = dirHandle("Docs", { "a.txt": { text: "abc", mtime: 1 } });
    await enableLocalCopy("fabc1", "Docs");
    await syncFolder("fabc1");
    await disableLocalCopy("fabc1");
    expect(server.copy).toBeNull();
    expect(getCopyState().copies.fabc1).toBeUndefined();
  });
});
