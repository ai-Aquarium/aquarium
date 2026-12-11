/**
 * The Folder Bridge WebSocket transport.
 *
 * Unlike `lib/app-mcp/bridge.ts` (always-on, starts the moment any
 * agent-home page mounts), this connection is opt-in: it only exists while
 * the user is on `/files/bridge` and has pressed Connect, because opening
 * it is meaningless before the user has approved at least one folder and
 * pressing Connect is itself the user's explicit "yes, let the agent reach
 * this session" gesture.
 *
 * Wire protocol is intentionally the *same* envelope app-mcp already uses
 * (`{type:"cmd",id,command}` from the server, `{type:"result",id,...}` back)
 * rather than the fuller `{id,type,method,params,result,error,ts}` shape in
 * the original spec — one working envelope per service, not two — see
 * `plans/2026-09-13-folder-bridge.md`.
 */
import {
  fileMetadata,
  importFile,
  listDirectoryEntries,
  readFileContent,
  searchFolderDetailed,
} from "@/lib/folder-bridge/fsOps";
import {
  getFolderHandle,
  getFolderLabel,
  getFolderPermission,
  getFolderSnapshotAt,
  isFolderTrusted,
  listFolders,
} from "@/lib/folder-bridge/handles";
import type { ConnectionStatus, FolderCommand, SearchMatch } from "@/lib/folder-bridge/types";

interface ServiceMessage {
  type?: string;
  id?: string;
  command?: FolderCommand;
}

let ws: WebSocket | null = null;
let status: ConnectionStatus = "disconnected";
let reconnectDelay = 1000;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
// Set by the user's Disconnect action, so a stale in-flight reconnect
// doesn't resurrect a connection the user explicitly ended.
let wantConnected = false;

// While a command runs, ping the hub every few seconds so its timeout
// measures silence rather than total elapsed time — a large importFile
// uploads for minutes and must not hit the command deadline.
const PROGRESS_PING_MS = 10_000;

const listeners = new Set<() => void>();

function setStatus(next: ConnectionStatus): void {
  if (status === next) return;
  status = next;
  for (const listener of listeners) listener();
}

export function getStatus(): ConnectionStatus {
  return status;
}

export function subscribeStatus(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Live upload state for the Folder Bridge page's own progress UI — the
 * browser is the only party with ground truth on bytes actually sent, so
 * this is shown directly on /files/bridge rather than relayed anywhere
 * else. `null` when no import is in flight. */
export interface ImportProgress {
  filename: string;
  sent: number;
  total: number;
}

let importProgress: ImportProgress | null = null;
const progressListeners = new Set<() => void>();

function setImportProgress(next: ImportProgress | null): void {
  importProgress = next;
  for (const listener of progressListeners) listener();
}

export function getImportProgress(): ImportProgress | null {
  return importProgress;
}

export function subscribeImportProgress(listener: () => void): () => void {
  progressListeners.add(listener);
  return () => progressListeners.delete(listener);
}

async function fetchTicket(): Promise<string | null> {
  try {
    const res = await fetch("/api/app-mcp/ticket", { method: "POST" });
    if (!res.ok) return null;
    const data = (await res.json()) as { ticket?: unknown };
    return typeof data.ticket === "string" ? data.ticket : null;
  } catch {
    return null;
  }
}

// `unavailable` tells app-mcp the live folder can't answer, so it may serve
// the folder's local copy on the server instead (app_mcp/localcopy.py).
const UNKNOWN_FOLDER = { ok: false, unavailable: true, detail: "Unknown or removed folder." };
const NOT_PERMITTED = {
  ok: false,
  unavailable: true,
  detail: "This folder needs re-approval on /files/bridge before the agent can read it.",
};

/** Execute one relayed command against the local folder registry.
 * `reportBytes`, if given, is called with the latest known (sent, total)
 * for an in-flight importFile — used to carry real byte counts on the
 * hub's silence-timeout ping instead of a bare keepalive. */
export async function runCommand(
  command: FolderCommand,
  reportBytes?: (sent: number, total: number) => void,
): Promise<Record<string, unknown>> {
  try {
    switch (command.type) {
      case "listFolders":
        return { ok: true, folders: listFolders() };
      case "listDirectory": {
        const handle = getFolderHandle(command.folderId);
        if (!handle) return UNKNOWN_FOLDER;
        if (getFolderPermission(command.folderId) !== "granted") return NOT_PERMITTED;
        return { ok: true, entries: await listDirectoryEntries(handle, command.path) };
      }
      case "searchFiles": {
        const folders = listFolders().filter((f) => command.folderIds.includes(f.id));
        const matches: SearchMatch[] = [];
        let truncated = false;
        for (const folder of folders) {
          const handle = getFolderHandle(folder.id);
          if (!handle) continue;
          const remaining = command.limit - matches.length;
          if (remaining <= 0) break;
          const res = await searchFolderDetailed(handle, folder.id, folder.label, {
            query: command.query,
            extensions: command.extensions,
            limit: remaining,
          });
          matches.push(...res.matches);
          if (res.truncated) truncated = true;
        }
        return truncated ? { ok: true, matches, truncated: true } : { ok: true, matches };
      }
      case "readFile": {
        const handle = getFolderHandle(command.folderId);
        if (!handle) return UNKNOWN_FOLDER;
        if (getFolderPermission(command.folderId) !== "granted") return NOT_PERMITTED;
        const result = await readFileContent(handle, command.path, {
          maxBytes: command.maxBytes,
        });
        if (result.binary) {
          return {
            ok: false,
            binary: true,
            size: result.size,
            detail:
              "This file is not UTF-8 text and cannot be read through the bridge. " +
              "Use folder_bridge_import_file to copy it byte-for-byte into Files.",
          };
        }
        return {
          ok: true,
          folderId: command.folderId,
          path: command.path,
          encoding: "utf-8",
          ...result,
        };
      }
      case "importFile": {
        const handle = getFolderHandle(command.folderId);
        if (!handle) return UNKNOWN_FOLDER;
        if (getFolderPermission(command.folderId) !== "granted") return NOT_PERMITTED;
        if (!command.approved && !isFolderTrusted(command.folderId)) {
          return {
            ok: false,
            needsApproval: true,
            detail:
              "This folder is not marked 'trusted for import'. Ask the user to " +
              "toggle it on /files/bridge, or call folder_bridge_import_file_approved " +
              "so they can approve this file in chat.",
          };
        }
        const filename = command.path.split("/").pop() ?? command.path;
        try {
          const result = await importFile(
            handle,
            command.folderId,
            getFolderLabel(command.folderId) ?? "",
            command.path,
            fetch,
            (sent, total) => {
              setImportProgress({ filename, sent, total });
              reportBytes?.(sent, total);
            },
          );
          return { ok: true, ...result };
        } finally {
          setImportProgress(null);
        }
      }
      case "getFileMetadata": {
        const handle = getFolderHandle(command.folderId);
        if (!handle) return UNKNOWN_FOLDER;
        if (getFolderPermission(command.folderId) !== "granted") return NOT_PERMITTED;
        const meta = await fileMetadata(handle, command.path);
        return { ok: true, folderId: command.folderId, path: command.path, ...meta };
      }
      default:
        return { ok: false, detail: `Unknown command '${(command as { type?: string }).type}'.` };
    }
  } catch (err) {
    const baseDetail = err instanceof Error ? err.message : "Operation failed.";
    const isNotFound =
      typeof err === "object" &&
      err !== null &&
      (err as { name?: unknown }).name === "NotFoundError";
    const snapshotAt =
      isNotFound && "folderId" in command ? getFolderSnapshotAt(command.folderId) : null;
    if (snapshotAt) {
      return {
        ok: false,
        snapshot: true,
        snapshotAt,
        detail:
          `${baseDetail} This folder is a browser snapshot taken at ${snapshotAt}; ` +
          "files or folders created after that are invisible until the user clicks " +
          "Refresh on /files/bridge (or switches to Chrome, Edge, or Brave).",
      };
    }
    return { ok: false, detail: baseDetail };
  }
}

function scheduleReconnect(): void {
  ws = null;
  if (!wantConnected) {
    setStatus("disconnected");
    return;
  }
  setStatus("reconnecting");
  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(() => void connect(), reconnectDelay);
  reconnectDelay = Math.min(30_000, reconnectDelay * 2);
}

async function connect(): Promise<void> {
  if (!wantConnected || ws) return;
  setStatus(status === "reconnecting" ? "reconnecting" : "connecting");
  const ticket = await fetchTicket();
  if (!ticket) {
    scheduleReconnect();
    return;
  }
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  let sock: WebSocket;
  try {
    sock = new WebSocket(
      `${proto}://${window.location.host}/app-mcp/folders/ws?ticket=${encodeURIComponent(ticket)}`,
    );
  } catch {
    scheduleReconnect();
    return;
  }
  ws = sock;
  sock.onopen = () => {
    reconnectDelay = 1000;
    setStatus("connected");
  };
  sock.onmessage = (ev) => {
    let msg: ServiceMessage;
    try {
      msg = JSON.parse(String(ev.data)) as ServiceMessage;
    } catch {
      return;
    }
    if (msg.type === "copyResult") {
      resolveCopy(msg as unknown as Record<string, unknown>);
      return;
    }
    if (msg.type !== "cmd" || !msg.command) return;
    // Latest known byte counts for an in-flight importFile, if any — sent on
    // every ping so the hub (and anyone querying folder_bridge_state) can
    // see real upload progress, not just "still alive".
    let lastBytes: { sent: number; total: number } | null = null;
    const ping =
      typeof msg.id === "string"
        ? setInterval(() => {
            try {
              sock.send(
                JSON.stringify({
                  type: "progress",
                  id: msg.id,
                  ...(lastBytes ?? {}),
                }),
              );
            } catch {
              // Socket closing; the hub's silence timeout handles the rest.
            }
          }, PROGRESS_PING_MS)
        : null;
    void runCommand(msg.command, (sent, total) => {
      lastBytes = { sent, total };
    })
      .then((result) => {
        try {
          sock.send(JSON.stringify({ type: "result", id: msg.id, ...result }));
        } catch {
          // Connection died mid-command; the service times out and reports it.
        }
      })
      .finally(() => {
        if (ping !== null) clearInterval(ping);
      });
  };
  sock.onclose = () => {
    failPendingCopies();
    scheduleReconnect();
  };
  sock.onerror = () => sock.close();
}

// -- Local copy requests (browser -> server, see app_mcp/localcopy.py) -------

const pendingCopies = new Map<string, (result: Record<string, unknown>) => void>();
let copySeq = 0;
const COPY_TIMEOUT_MS = 120_000;
const DISCONNECTED = { ok: false, detail: "The Folder Bridge is not connected." };

function resolveCopy(msg: Record<string, unknown>): void {
  const id = typeof msg.id === "string" ? msg.id : "";
  const done = pendingCopies.get(id);
  if (!done) return;
  pendingCopies.delete(id);
  const rest = { ...msg };
  delete rest.type;
  delete rest.id;
  done(rest);
}

function failPendingCopies(): void {
  for (const done of pendingCopies.values()) done(DISCONNECTED);
  pendingCopies.clear();
}

function sendCopy(id: string, frame: string | ArrayBuffer): Promise<Record<string, unknown>> {
  const sock = ws;
  if (!sock || status !== "connected") return Promise.resolve(DISCONNECTED);
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      pendingCopies.delete(id);
      resolve({ ok: false, detail: "The server did not answer in time." });
    }, COPY_TIMEOUT_MS);
    pendingCopies.set(id, (result) => {
      clearTimeout(timer);
      resolve(result);
    });
    try {
      sock.send(frame);
    } catch {
      pendingCopies.delete(id);
      clearTimeout(timer);
      resolve(DISCONNECTED);
    }
  });
}

/** One `{type: "copy", op}` request to app-mcp; resolves with its reply. */
export function copyRequest(
  op: string,
  payload: Record<string, unknown> = {},
): Promise<Record<string, unknown>> {
  const id = `c${++copySeq}`;
  return sendCopy(id, JSON.stringify({ type: "copy", id, op, ...payload }));
}

/** One binary chunk of a file for the local copy: 4-byte big-endian header
 * length, the JSON header, then the bytes. */
export function copyChunk(
  header: Record<string, unknown>,
  data: Uint8Array,
): Promise<Record<string, unknown>> {
  const id = `c${++copySeq}`;
  const head = new TextEncoder().encode(JSON.stringify({ ...header, id }));
  const frame = new Uint8Array(4 + head.length + data.length);
  new DataView(frame.buffer).setUint32(0, head.length);
  frame.set(head, 4);
  frame.set(data, 4 + head.length);
  return sendCopy(id, frame.buffer);
}

/** User pressed Connect. */
export function connectFolderBridge(): void {
  if (wantConnected) return;
  wantConnected = true;
  reconnectDelay = 1000;
  void connect();
}

/** User pressed Disconnect. */
export function disconnectFolderBridge(): void {
  wantConnected = false;
  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = null;
  ws?.close();
  ws = null;
  setStatus("disconnected");
}

/** Test-only: reset module state between cases. */
export function __resetTransportForTest(): void {
  ws = null;
  status = "disconnected";
  reconnectDelay = 1000;
  wantConnected = false;
  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = null;
  listeners.clear();
  pendingCopies.clear();
}
