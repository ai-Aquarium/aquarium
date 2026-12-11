import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  __resetRegistryForTest,
  addFolder,
  getFolderHandle,
  getFolderSnapshotAt,
  listFolders,
  refreshFolder,
  restoreFolders,
  setFolderTrusted,
} from "@/lib/folder-bridge/handles";

let pickedFiles = ["Inv/a.txt"];

vi.mock("@/lib/folder-bridge/snapshotHandle", async (importOriginal) => {
  const mod =
    await importOriginal<typeof import("@/lib/folder-bridge/snapshotHandle")>();
  return {
    ...mod,
    pickDirectoryViaInput: async () => {
      const files = pickedFiles.map((rel) => {
        const name = rel.split("/").pop() ?? rel;
        const file = new File(["hi"], name);
        Object.defineProperty(file, "webkitRelativePath", { value: rel });
        return file;
      });
      return mod.snapshotFromFileList(files);
    },
  };
});

describe("restoreFolders after in-app navigation", () => {
  beforeEach(() => {
    __resetRegistryForTest();
    pickedFiles = ["Inv/a.txt"];
    // Safari-like: no showDirectoryPicker, but webkitdirectory inputs exist.
    vi.stubGlobal("window", {});
    vi.stubGlobal("document", {
      createElement: () => ({ webkitdirectory: false }),
    });
  });

  it("keeps live snapshot folders and their trust flag when the page remounts", async () => {
    const record = (await addFolder())!;
    expect(record.snapshot).toBe(true);
    expect(typeof record.snapshotAt).toBe("string");
    setFolderTrusted(record.id, true);
    const handle = getFolderHandle(record.id);

    const shown = await restoreFolders();

    expect(shown).toEqual([{ ...record, trusted: true }]);
    expect(getFolderHandle(record.id)).toBe(handle);
    expect(getFolderSnapshotAt(record.id)).toBe(record.snapshotAt);
  });

  it("refreshes a snapshot folder in-place while preserving id and trust", async () => {
    const record = (await addFolder())!;
    setFolderTrusted(record.id, true);
    pickedFiles = ["Inv/a.txt", "Inv/new-dir/b.txt"];

    const updated = await refreshFolder(record.id);

    expect(updated?.id).toBe(record.id);
    expect(updated?.trusted).toBe(true);
    expect(updated?.snapshot).toBe(true);
    expect(listFolders()).toEqual([updated]);
    const dir = await getFolderHandle(record.id)!.getDirectoryHandle("new-dir");
    expect(await dir.getFileHandle("b.txt")).toBeTruthy();
  });

  it("refuses to replace a snapshot folder when a different folder is picked", async () => {
    const record = (await addFolder())!;
    const originalHandle = getFolderHandle(record.id);
    pickedFiles = ["OtherFolder/secret.txt"];

    await expect(refreshFolder(record.id)).rejects.toThrow(
      /Selected folder "OtherFolder" does not match "Inv"/,
    );
    expect(getFolderHandle(record.id)).toBe(originalHandle);
  });

  it("refreshes an emptied folder (only .DS_Store remaining) instead of keeping stale files", async () => {
    const record = (await addFolder())!;
    pickedFiles = ["Inv/.DS_Store"];

    const updated = await refreshFolder(record.id);

    expect(updated?.id).toBe(record.id);
    await expect(getFolderHandle(record.id)!.getFileHandle("a.txt")).rejects.toThrow();
  });

  it("returns nothing when no folder is live and nothing is persisted", async () => {
    expect(await restoreFolders()).toEqual([]);
  });
});
