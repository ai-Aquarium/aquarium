/**
 * Local copy of browser folders on this Aquarium server.
 *
 * With Local copy on, this tab mirrors a folder's structure and files into
 * app-mcp's state folder on the server (`app-mcp/app_mcp/localcopy.py`) and
 * catches up with only the changes every `intervalHours` (default 24) while
 * the tab is open and connected. The agent reads the live folder first and
 * the copy only while the live folder is unavailable (tab closed).
 *
 * The delta is computed here: the server's manifest (path -> size +
 * lastModified, from `begin`) against a walk of the folder. Added/changed
 * files go up in binary chunks over the folder WebSocket; files and folders
 * gone at the source are removed from the copy.
 */
import { getFolderHandle, getFolderPermission } from "@/lib/folder-bridge/handles";
import { copyChunk, copyRequest, getStatus, subscribeStatus } from "@/lib/folder-bridge/transport";
import type { DirectoryHandleLike, FileHandleLike } from "@/lib/folder-bridge/types";

export const DEFAULT_INTERVAL_HOURS = 24;
export const MIN_INTERVAL_HOURS = 1;
export const MAX_INTERVAL_HOURS = 720;
const CACHE_KEY = "folder-bridge-local-copies";
const DUE_CHECK_MS = 60_000;
const DEFAULT_CHUNK_BYTES = 1024 * 1024;
const BATCH = 500;
let chunkBytes = DEFAULT_CHUNK_BYTES;

/** A folder's copy as the server reports it (`Copy.view` in localcopy.py). */
export interface CopyView {
  folderId: string;
  label: string;
  intervalHours: number;
  lastSyncAt: string | null;
  nextDueAt: string | null;
  due: boolean;
  files: number;
  bytes: number;
  lastResult: { added: number; changed: number; removed: number } | null;
  lastError: string | null;
  syncing: boolean;
}

export interface SyncProgress {
  folderId: string;
  filesDone: number;
  filesTotal: number;
  bytesDone: number;
  bytesTotal: number;
}

export interface CopyState {
  copies: Record<string, CopyView>;
  progress: Record<string, SyncProgress>;
}

const EMPTY: CopyState = { copies: {}, progress: {} };
let state: CopyState = EMPTY;
let loaded = false;
const listeners = new Set<() => void>();

function emit(next: CopyState): void {
  state = next;
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify(next.copies));
  } catch {
    // Private mode / no storage: the cache is only for showing state offline.
  }
  for (const listener of listeners) listener();
}

function load(): void {
  if (loaded) return;
  loaded = true;
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(CACHE_KEY) : null;
    const copies = raw ? (JSON.parse(raw) as Record<string, CopyView>) : {};
    if (copies && typeof copies === "object") state = { ...state, copies };
  } catch {
    // Corrupt cache — start empty; the next status call refills it.
  }
}

export function getCopyState(): CopyState {
  load();
  return state;
}

export function getServerCopyState(): CopyState {
  return EMPTY;
}

export function subscribeCopies(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function putCopy(view: CopyView): void {
  emit({ ...state, copies: { ...state.copies, [view.folderId]: view } });
}

function dropCopy(folderId: string): void {
  const copies = { ...state.copies };
  delete copies[folderId];
  const progress = { ...state.progress };
  delete progress[folderId];
  emit({ copies, progress });
}

function setProgress(folderId: string, next: SyncProgress | null): void {
  const progress = { ...state.progress };
  if (next) progress[folderId] = next;
  else delete progress[folderId];
  emit({ ...state, progress });
}

function fail(result: Record<string, unknown>, fallback: string): never {
  throw new Error(typeof result.detail === "string" ? result.detail : fallback);
}

export function validInterval(hours: number): boolean {
  return Number.isInteger(hours) && hours >= MIN_INTERVAL_HOURS && hours <= MAX_INTERVAL_HOURS;
}

/** Refresh every copy of this user from the server. */
export async function refreshCopies(): Promise<CopyView[]> {
  const result = await copyRequest("status");
  if (!result.ok) fail(result, "Could not read the local copies.");
  const list = (result.copies as CopyView[]) ?? [];
  emit({
    ...state,
    copies: Object.fromEntries(list.map((c) => [c.folderId, c])),
  });
  return list;
}

/** Turn Local copy on and start the first copy right away. */
export async function enableLocalCopy(
  folderId: string,
  label: string,
  intervalHours = DEFAULT_INTERVAL_HOURS,
): Promise<CopyView> {
  const result = await copyRequest("enable", { folderId, label, intervalHours });
  if (!result.ok) fail(result, "Could not turn on the local copy.");
  putCopy(result.copy as CopyView);
  void syncFolder(folderId).catch(() => {});
  return result.copy as CopyView;
}

/** Turn Local copy off: the copy on the server is deleted. */
export async function disableLocalCopy(folderId: string): Promise<void> {
  const result = await copyRequest("disable", { folderId });
  if (!result.ok) fail(result, "Could not delete the local copy.");
  dropCopy(folderId);
}

export async function setCopyInterval(folderId: string, intervalHours: number): Promise<CopyView> {
  if (!validInterval(intervalHours)) {
    throw new Error(`Enter ${MIN_INTERVAL_HOURS}-${MAX_INTERVAL_HOURS} hours.`);
  }
  const result = await copyRequest("update", { folderId, intervalHours });
  if (!result.ok) fail(result, "Could not change the catch-up interval.");
  putCopy(result.copy as CopyView);
  return result.copy as CopyView;
}

interface ScannedFile {
  handle: FileHandleLike;
  size: number;
  lastModified: number;
}

/** Every file (with size + lastModified) and folder under `root`. */
export async function scanFolder(
  root: DirectoryHandleLike,
): Promise<{ files: Map<string, ScannedFile>; dirs: string[] }> {
  const files = new Map<string, ScannedFile>();
  const dirs: string[] = [];
  const walk = async (dir: DirectoryHandleLike, rel: string): Promise<void> => {
    for await (const [name, child] of dir.entries()) {
      const path = rel ? `${rel}/${name}` : name;
      if (child.kind === "directory") {
        dirs.push(path);
        await walk(child, path);
      } else {
        const file = await child.getFile();
        files.set(path, { handle: child, size: file.size, lastModified: file.lastModified });
      }
    }
  };
  await walk(root, "");
  return { files, dirs };
}

export interface Delta {
  upload: string[];
  added: number;
  changed: number;
  removed: string[];
  mkdirs: string[];
}

/** What to send: compare the folder walk with the copy's manifest. */
export function computeDelta(
  scan: { files: Map<string, { size: number; lastModified: number }>; dirs: string[] },
  manifest: { files: Record<string, [number, number]>; dirs: string[] },
): Delta {
  const upload: string[] = [];
  let added = 0;
  let changed = 0;
  for (const [path, file] of scan.files) {
    const have = manifest.files[path];
    if (!have) {
      added++;
      upload.push(path);
    } else if (have[0] !== file.size || have[1] !== file.lastModified) {
      changed++;
      upload.push(path);
    }
  }
  const dirSet = new Set(scan.dirs);
  const gone = [
    ...Object.keys(manifest.files).filter((p) => !scan.files.has(p) && !dirSet.has(p)),
    ...manifest.dirs.filter((d) => !dirSet.has(d) && !scan.files.has(d)),
  ].sort();
  // Removing a folder removes everything in it: only send the top-most path.
  const removed = gone.filter((p, i) => !gone.slice(0, i).some((q) => p.startsWith(`${q}/`)));
  const known = new Set(manifest.dirs);
  const mkdirs = scan.dirs.filter((d) => !known.has(d));
  return { upload, added, changed, removed, mkdirs };
}

async function batched(op: string, folderId: string, paths: string[]): Promise<void> {
  for (let i = 0; i < paths.length; i += BATCH) {
    const result = await copyRequest(op, { folderId, paths: paths.slice(i, i + BATCH) });
    if (!result.ok) fail(result, "The local copy could not be updated.");
  }
}

async function uploadFile(
  folderId: string,
  path: string,
  file: File,
  onBytes: (n: number) => void,
): Promise<void> {
  const header = { folderId, path, size: file.size, mtime: file.lastModified };
  let offset = 0;
  // Empty files still need one (empty) chunk to land in the copy.
  do {
    const end = Math.min(offset + chunkBytes, file.size);
    const data = new Uint8Array(await file.slice(offset, end).arrayBuffer());
    const result = await copyChunk({ ...header, offset }, data);
    if (typeof result.received === "number" && result.received !== end && !result.done) {
      if (result.ok === false && result.detail !== "offset mismatch") fail(result, "Upload failed.");
      onBytes(result.received - offset);
      offset = result.received;
      continue;
    }
    if (!result.ok) fail(result, "Upload failed.");
    onBytes(end - offset);
    offset = end;
  } while (offset < file.size);
}

const running = new Map<string, Promise<CopyView>>();

/** Catch up one folder's copy now (the first sync copies everything). */
export function syncFolder(folderId: string): Promise<CopyView> {
  const busy = running.get(folderId);
  if (busy) return busy;
  const job = runSync(folderId).finally(() => running.delete(folderId));
  running.set(folderId, job);
  return job;
}

async function runSync(folderId: string): Promise<CopyView> {
  const handle = getFolderHandle(folderId);
  if (!handle || getFolderPermission(folderId) !== "granted") {
    throw new Error("Approve this folder again before syncing it.");
  }
  const begun = await copyRequest("begin", { folderId });
  if (!begun.ok) fail(begun, "Could not start the sync.");
  putCopy(begun.copy as CopyView);
  try {
    const scan = await scanFolder(handle);
    const delta = computeDelta(scan, {
      files: (begun.files as Record<string, [number, number]>) ?? {},
      dirs: (begun.dirs as string[]) ?? [],
    });
    let bytesTotal = 0;
    let totalBytes = 0;
    for (const f of scan.files.values()) totalBytes += f.size;
    for (const p of delta.upload) bytesTotal += scan.files.get(p)!.size;
    const progress: SyncProgress = {
      folderId,
      filesDone: 0,
      filesTotal: delta.upload.length,
      bytesDone: 0,
      bytesTotal,
    };
    setProgress(folderId, progress);
    await batched("remove", folderId, delta.removed);
    await batched("mkdirs", folderId, delta.mkdirs);
    for (const path of delta.upload) {
      const file = await scan.files.get(path)!.handle.getFile();
      await uploadFile(folderId, path, file, (n) => {
        progress.bytesDone += n;
        setProgress(folderId, { ...progress });
      });
      progress.filesDone++;
      setProgress(folderId, { ...progress });
    }
    const done = await copyRequest("commit", {
      folderId,
      files: scan.files.size,
      bytes: totalBytes,
      added: delta.added,
      changed: delta.changed,
      removed: delta.removed.length,
    });
    if (!done.ok) fail(done, "Could not finish the sync.");
    putCopy(done.copy as CopyView);
    return done.copy as CopyView;
  } catch (err) {
    const detail = err instanceof Error ? err.message : "The sync failed.";
    const failed = await copyRequest("fail", { folderId, detail });
    if (failed.ok && failed.copy) putCopy(failed.copy as CopyView);
    throw err;
  } finally {
    setProgress(folderId, null);
  }
}

/** Start every overdue catch-up whose live folder this tab can read. */
export async function runDueCatchUps(now = Date.now()): Promise<void> {
  if (getStatus() !== "connected") return;
  const list = await refreshCopies().catch(() => []);
  for (const view of list) {
    const due = !view.lastSyncAt || (view.nextDueAt && Date.parse(view.nextDueAt) <= now);
    if (!due || running.has(view.folderId)) continue;
    if (!getFolderHandle(view.folderId) || getFolderPermission(view.folderId) !== "granted") continue;
    await syncFolder(view.folderId).catch(() => {});
  }
}

let scheduler: { unsubscribe: () => void; timer: ReturnType<typeof setInterval> } | null = null;

/** While /files/bridge is open: refresh on connect, catch up when due. */
export function startCatchUpScheduler(): () => void {
  if (!scheduler) {
    let last = getStatus();
    const unsubscribe = subscribeStatus(() => {
      const now = getStatus();
      if (now === "connected" && last !== "connected") void runDueCatchUps();
      last = now;
    });
    const timer = setInterval(() => void runDueCatchUps(), DUE_CHECK_MS);
    scheduler = { unsubscribe, timer };
    if (last === "connected") void runDueCatchUps();
  }
  return () => {
    if (!scheduler) return;
    scheduler.unsubscribe();
    clearInterval(scheduler.timer);
    scheduler = null;
  };
}

/** Test-only. */
export function __resetLocalCopyForTest(opts: { chunkBytes?: number } = {}): void {
  state = EMPTY;
  loaded = false;
  running.clear();
  chunkBytes = opts.chunkBytes ?? DEFAULT_CHUNK_BYTES;
  listeners.clear();
}
