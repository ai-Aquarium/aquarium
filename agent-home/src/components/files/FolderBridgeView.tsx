"use client";

import { useEffect, useState, useSyncExternalStore } from "react";

import { FolderBridgeSkeleton } from "@/components/files/FilesSkeletons";
import { LocalCopyRow, copySize } from "@/components/files/LocalCopyRow";
import { NetworkFolders } from "@/components/files/NetworkFolders";
import { PageSkeleton } from "@/components/ui/PageSkeleton";
import { PanelLoading } from "@/components/ui/PanelLoading";
import { useT } from "@/i18n/client";
import { searchFolderDetailed } from "@/lib/folder-bridge/fsOps";
import {
  addFolder,
  fileSystemAccessSupported,
  folderPickerSupported,
  getFolderHandle,
  reapproveFolder,
  refreshFolder,
  removeFolder,
  restoreFolders,
  setFolderTrusted,
} from "@/lib/folder-bridge/handles";
import {
  connectFolderBridge,
  disconnectFolderBridge,
  getImportProgress,
  getStatus,
  subscribeImportProgress,
  subscribeStatus,
} from "@/lib/folder-bridge/transport";
import type { ImportProgress } from "@/lib/folder-bridge/transport";
import type { ConnectionStatus, FolderRecord, SearchMatch } from "@/lib/folder-bridge/types";
import { ActionButton } from "@/components/ui/ActionButton";
import { useConfirm } from "@/components/ui/useConfirm";
import {
  disableLocalCopy,
  enableLocalCopy,
  getCopyState,
  getServerCopyState,
  startCatchUpScheduler,
  subscribeCopies,
} from "@/lib/folder-bridge/localCopy";
import { useAction } from "@/lib/use-action";

const STATUS_LABEL: Record<ConnectionStatus, string> = {
  disconnected: "Disconnected",
  connecting: "Connecting…",
  connected: "Connected",
  reconnecting: "Reconnecting…",
};

const STATUS_TONE: Record<ConnectionStatus, string> = {
  disconnected: "text-[var(--color-muted)]",
  connecting: "text-[var(--color-warn-text)]",
  connected: "text-[var(--color-success)]",
  reconnecting: "text-[var(--color-warn-text)]",
};

function useConnectionStatus(): ConnectionStatus {
  return useSyncExternalStore(subscribeStatus, getStatus, () => "disconnected");
}

function useImportProgress(): ImportProgress | null {
  return useSyncExternalStore(subscribeImportProgress, getImportProgress, () => null);
}

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

const noopSubscribe = () => () => {};

// `null` on the server and during hydration: the checks touch
// `window`/`document`, so reading them during SSR would make the server and
// client markup disagree.
function usePickerSupport(): boolean | null {
  return useSyncExternalStore(noopSubscribe, folderPickerSupported, () => null);
}

/**
 * `/files/bridge` — the Folder Bridge (per `folder-bridge-web-app-spec.md`).
 *
 * Lets the user grant the running agent read-only access to local Mac
 * folders via the File System Access API, over a ticket-authenticated
 * WebSocket to the `app-mcp` service's folder hub. Chromium-based browsers
 * get live handles that survive a reload; Safari/Firefox fall back to a
 * `webkitdirectory` snapshot that must be re-picked after a reload. The
 * picker and the connection both need the tab open to work — this is a
 * live bridge, not an upload.
 */
function useCopies() {
  return useSyncExternalStore(subscribeCopies, getCopyState, getServerCopyState);
}

/** Re-render every minute so "synced 3 h ago" stays current. */
function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

export function FolderBridgeView() {
  const status = useConnectionStatus();
  const copyState = useCopies();
  const now = useNow();
  const { ask, dialog } = useConfirm();
  const [copyError, setCopyError] = useState<string | null>(null);
  const importProgress = useImportProgress();
  const supported = usePickerSupport();
  const snapshotMode = supported === true && !fileSystemAccessSupported();
  const [folders, setFolders] = useState<FolderRecord[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchMatch[] | null>(null);
  const [searchTruncated, setSearchTruncated] = useState(false);
  const [preview, setPreview] = useState<SearchMatch | null>(null);

  // Until the saved folders are back, "No folders yet" would be a false empty state.
  const [restoring, setRestoring] = useState(true);
  const tf = useT("filesBrowse");
  const orphanCopies = restoring
    ? []
    : Object.values(copyState.copies).filter((c) => !folders.some((f) => f.id === c.folderId));

  useEffect(() => {
    if (!supported) return;
    void restoreFolders()
      .then(setFolders)
      .finally(() => setRestoring(false));
  }, [supported]);

  const handleAddFolder = async () => {
    setError(null);
    setBusy(true);
    try {
      const record = await addFolder();
      if (record) setFolders((prev) => [...prev, record]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add that folder.");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => startCatchUpScheduler(), []);

  const askDeleteCopy = (id: string, label: string, confirmLabel: string) => {
    const view = copyState.copies[id];
    const size = view && view.lastSyncAt ? ` (${copySize(view)})` : "";
    return ask({
      title: "Turn off local copy?",
      body:
        `The copy of ${label} on this server${size} is deleted. While this tab is ` +
        "closed, the agent can no longer read this folder. The original files are not touched.",
      confirmLabel,
      cancelLabel: "Cancel",
    });
  };

  const handleToggleLocalCopy = async (folder: FolderRecord, on: boolean) => {
    setCopyError(null);
    try {
      if (on) {
        await enableLocalCopy(folder.id, folder.label);
      } else if (await askDeleteCopy(folder.id, folder.label, "Turn off and delete copy")) {
        await disableLocalCopy(folder.id);
      }
    } catch (err) {
      setCopyError(err instanceof Error ? err.message : "The local copy could not be changed.");
    }
  };
  const toggleLocalCopy = useAction(handleToggleLocalCopy);

  const handleRemoveFolder = async (id: string) => {
    const label = folders.find((f) => f.id === id)?.label ?? id;
    if (copyState.copies[id]) {
      if (!(await askDeleteCopy(id, label, "Remove and delete copy"))) return;
      try {
        await disableLocalCopy(id);
      } catch (err) {
        setCopyError(err instanceof Error ? err.message : "The local copy could not be deleted.");
        return;
      }
    }
    await removeFolder(id);
    setFolders((prev) => prev.filter((f) => f.id !== id));
  };

  const handleReapprove = async (id: string) => {
    const permission = await reapproveFolder(id);
    setFolders((prev) => prev.map((f) => (f.id === id ? { ...f, permission } : f)));
  };

  const handleRefreshFolder = async (id: string) => {
    setError(null);
    try {
      const updated = await refreshFolder(id);
      if (updated) setFolders((prev) => prev.map((f) => (f.id === id ? updated : f)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not refresh that folder.");
    }
  };

  const handleToggleTrusted = (id: string, trusted: boolean) => {
    const updated = setFolderTrusted(id, trusted);
    if (updated) setFolders((prev) => prev.map((f) => (f.id === id ? updated : f)));
  };

  // A local, in-browser search over the same approved folders the agent
  // would query — lets the user try the feature without needing a chat
  // turn, and confirms what the agent will see.
  const handleSearch = async () => {
    if (!query.trim() || folders.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const matches: SearchMatch[] = [];
      let truncated = false;
      for (const folder of folders) {
        if (folder.permission !== "granted") continue;
        const handle = getFolderHandle(folder.id);
        if (!handle) continue;
        const res = await searchFolderDetailed(handle, folder.id, folder.label, {
          query,
          extensions: [],
          limit: 50 - matches.length,
        });
        matches.push(...res.matches);
        if (res.truncated) truncated = true;
        if (matches.length >= 50) break;
      }
      setResults(matches);
      setSearchTruncated(truncated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed.");
    } finally {
      setBusy(false);
    }
  };
  // Enter and the Search button share one lock, so a double Enter can't stack searches.
  const search = useAction(handleSearch);

  // Browser support is only known after hydration; hold the layout meanwhile.
  if (supported === null)
    return (
      <PageSkeleton label={tf("loadingFolders")}>
        <FolderBridgeSkeleton />
      </PageSkeleton>
    );

  // Network folders live on the server, so they work in any browser and
  // whether or not the bridge below is connected.
  if (!supported) {
    return (
      <div data-component="FolderBridgeView" className="flex flex-col gap-4">
        <div
          data-component="FolderBridgeUnsupported"
          className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 text-sm text-[var(--color-muted)]"
        >
          Folders on this device need a browser that can open a folder picker
          (Safari, Chrome, Edge, Brave or Firefox on a Mac). It is not
          available in this browser; network folders below still work.
        </div>
        <NetworkFolders />
      </div>
    );
  }

  return (
    <div data-component="FolderBridgeView" className="flex flex-col gap-4">
      <section className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-sm">
            <span aria-hidden className={STATUS_TONE[status]}>
              ●
            </span>
            <span className={STATUS_TONE[status]}>{STATUS_LABEL[status]}</span>
          </div>
          {status === "disconnected" || status === "reconnecting" ? (
            <ActionButton
              data-appmcp-deny="consent"
              onAction={() => connectFolderBridge()}
              className="rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)]"
            >
              Connect
            </ActionButton>
          ) : (
            <ActionButton
              onAction={() => disconnectFolderBridge()}
              className="rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm"
            >
              Disconnect
            </ActionButton>
          )}
        </div>
        <p className="mt-2 text-xs text-[var(--color-muted)]">
          Connecting lets the agent list, search and read files in the
          folders you approve below — nothing else on your Mac. Closing this
          tab or pressing Disconnect ends its access immediately. The agent
          can also ask to copy a file (any type, including PDF and
          spreadsheets) into Files; you approve each copy in chat unless you
          mark the folder &ldquo;trusted for import&rdquo;. Folders with a
          local copy stay readable after you close the tab: the agent reads the
          copy on this Aquarium server instead.
        </p>
        {importProgress ? (
          <div data-component="FolderBridgeImportProgress" className="mt-3">
            <div className="flex items-center justify-between text-xs text-[var(--color-muted)]">
              <span className="truncate">Uploading {importProgress.filename}</span>
              <span>
                {formatBytes(importProgress.sent)} / {formatBytes(importProgress.total)}
                {importProgress.total > 0
                  ? ` (${Math.min(100, Math.round((importProgress.sent / importProgress.total) * 100))}%)`
                  : ""}
              </span>
            </div>
            <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-[var(--color-border)]">
              <div
                className="h-full rounded-full bg-[var(--color-accent)] transition-[width]"
                style={{
                  width: `${
                    importProgress.total > 0
                      ? Math.min(100, (importProgress.sent / importProgress.total) * 100)
                      : 0
                  }%`,
                }}
              />
            </div>
            <p className="mt-1 text-[11px] text-[var(--color-muted)]">
              This tab must stay open until the upload finishes. Closing it
              or losing your network connection will fail the import.
            </p>
          </div>
        ) : null}
      </section>

      <section className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
        <div className="flex items-center justify-between">
          <h2 className="text-xs uppercase tracking-wide text-[var(--color-muted)]">
            Folders on this Mac
          </h2>
          <ActionButton
            data-appmcp-deny="consent"
            onAction={() => handleAddFolder()}
            disabled={busy}
            className="rounded-xl border border-[var(--color-border)] px-3 py-1.5 text-xs disabled:opacity-50"
          >
            Add folder
          </ActionButton>
        </div>
        {restoring ? (
          <PanelLoading label={tf("loadingFolders")} className="mt-2" />
        ) : folders.length === 0 ? (
          <p className="mt-2 text-sm text-[var(--color-muted)]">
            No folders yet — Add folder to approve one for the agent to use.
          </p>
        ) : null}
        {snapshotMode ? (
          <p className="mt-2 text-xs text-[var(--color-muted)]">
            Folders stay connected while you move around agent-home in this
            tab. Safari and Firefox forget them on a reload or when the tab
            closes — Add folder again (Chrome, Edge and Brave keep them). The
            folder is read as it was when you picked it; add it again to see
            new files.
          </p>
        ) : null}
        {folders.length > 0 ? (
          <ul className="mt-2 flex flex-col gap-1.5">
            {folders.map((folder) => (
              <li
                key={folder.id}
                className="rounded-lg bg-[var(--color-surface-2)] px-3 py-2 text-sm"
              >
               <div className="flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate">{folder.label}</span>
                <label
                  data-appmcp-deny="consent"
                  className="flex items-center gap-1 text-xs text-[var(--color-muted)]"
                  title="Let the agent copy files from this folder into Files without asking for each one. Resets when you reload this page."
                >
                  <input
                    type="checkbox"
                    data-component="FolderBridgeTrust"
                    checked={folder.trusted}
                    disabled={folder.permission !== "granted"}
                    onChange={(e) => handleToggleTrusted(folder.id, e.target.checked)}
                  />
                  Trusted for import
                </label>
                <label
                  data-appmcp-deny="consent"
                  className="flex items-center gap-1 text-xs text-[var(--color-muted)]"
                  title="Keep a copy of this folder on this Aquarium server so the agent can read it while this tab is closed."
                >
                  <input
                    type="checkbox"
                    data-component="FolderBridgeLocalCopyToggle"
                    data-appmcp-hint="Keep a copy of this folder on the server (user-only)"
                    checked={Boolean(copyState.copies[folder.id])}
                    disabled={
                      status !== "connected" ||
                      folder.permission !== "granted" ||
                      toggleLocalCopy.pending
                    }
                    onChange={(e) => void toggleLocalCopy.run(folder, e.target.checked)}
                  />
                  Local copy
                </label>
                {folder.snapshot ? (
                  <ActionButton
                    data-appmcp-deny="consent"
                    data-appmcp-hint="Re-pick this folder to include newly created files"
                    title="Re-pick this folder to refresh its snapshot with newly created files"
                    onAction={() => handleRefreshFolder(folder.id)}
                    className="rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs text-[var(--color-text)]"
                  >
                    Refresh
                  </ActionButton>
                ) : null}
                {folder.permission !== "granted" ? (
                  <ActionButton
                    data-appmcp-deny="consent"
                    onAction={() => handleReapprove(folder.id)}
                    className="rounded-lg border border-[var(--color-warn)]/50 px-2 py-1 text-xs text-[var(--color-warn-text)]"
                  >
                    Needs re-approval
                  </ActionButton>
                ) : null}
                <ActionButton
                  onAction={() => handleRemoveFolder(folder.id)}
                  className="rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs text-[var(--color-muted)]"
                >
                  Remove
                </ActionButton>
               </div>
                {copyState.copies[folder.id] ? (
                  <LocalCopyRow
                    view={copyState.copies[folder.id]}
                    progress={copyState.progress[folder.id] ?? null}
                    live={status === "connected" && folder.permission === "granted"}
                    connected={status === "connected"}
                    now={now}
                  />
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
        {orphanCopies.length > 0 ? (
          <div data-component="FolderBridgeOrphanCopies" className="mt-3">
            <p className="text-xs text-[var(--color-muted)]">
              Local copies of folders this browser no longer has (the agent can
              still read them):
            </p>
            <ul className="mt-1 flex flex-col gap-1.5">
              {orphanCopies.map((view) => (
                <li
                  key={view.folderId}
                  className="flex items-center gap-2 rounded-lg bg-[var(--color-surface-2)] px-3 py-2 text-sm"
                >
                  <span className="min-w-0 flex-1 truncate">{view.label}</span>
                  <span className="text-xs text-[var(--color-muted)]">
                    {view.lastSyncAt ? copySize(view) : "Not synced"}
                  </span>
                  <ActionButton
                    data-appmcp-deny="consent"
                    disabled={status !== "connected"}
                    onAction={async () => {
                      if (await askDeleteCopy(view.folderId, view.label, "Turn off and delete copy")) {
                        await disableLocalCopy(view.folderId).catch((err: unknown) =>
                          setCopyError(err instanceof Error ? err.message : "Could not delete."),
                        );
                      }
                    }}
                    className="rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs text-[var(--color-muted)]"
                  >
                    Delete copy
                  </ActionButton>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {copyError ? (
          <p role="alert" className="mt-2 text-xs text-[var(--color-danger)]">
            {copyError}
          </p>
        ) : null}
        {dialog}
      </section>

      <NetworkFolders />

      <section className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
        <h2 className="text-xs uppercase tracking-wide text-[var(--color-muted)]">
          Search
        </h2>
        <p className="mt-1 text-xs text-[var(--color-muted)]">
          Preview what the agent can see: matches by file or folder name
          across the folders on this Mac (substring, or a glob such as{" "}
          <code>*.pdf</code>; include a <code>/</code> to match the whole
          path, e.g. <code>2026/*.pdf</code>). Tap a result to peek at its text, then ask the agent about it in
          chat.
        </p>
        <div className="mt-2 flex gap-2">
          <input
            data-component="FolderBridgeSearch"
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void search.run();
            }}
            placeholder="File or folder name, e.g. invoices, *.pdf or 2026/*.pdf"
            className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm outline-none focus:border-[var(--color-accent)]"
          />
          <ActionButton
            onAction={() => search.run()}
            busy={search.pending}
            busyLabel="Searching…"
            disabled={busy || folders.length === 0}
            className="rounded-xl border border-[var(--color-border)] px-3 py-2 text-sm disabled:opacity-50"
          >
            Search
          </ActionButton>
        </div>

        {error ? (
          <p role="alert" className="mt-2 text-sm text-[var(--color-danger)]">
            {error}
          </p>
        ) : null}

        {results ? (
          <>
            {searchTruncated ? (
              <p className="mt-2 text-xs text-[var(--color-muted)]">
                Partial search — stopped after scanning 5,000 entries. Try a more
                specific folder or path.
              </p>
            ) : null}
            <ul className="mt-3 flex flex-col gap-2" data-component="FolderBridgeResults">
            {results.length === 0 ? (
              <li className="text-sm text-[var(--color-muted)]">No matches.</li>
            ) : (
              results.map((match) => (
                <li key={`${match.folderId}/${match.path}`}>
                  <button
                    type="button"
                    onClick={() => setPreview(match)}
                    className="w-full rounded-lg bg-[var(--color-surface-2)] px-3 py-2 text-left text-sm"
                  >
                    <span className="block break-all font-medium">
                      {match.folderLabel}/{match.path}
                    </span>
                    <span className="block text-xs text-[var(--color-muted)]">
                      {match.size} bytes ·{" "}
                      {new Date(match.modifiedAt).toLocaleDateString()}
                    </span>
                    {match.snippet ? (
                      <span className="mt-1 block truncate text-xs text-[var(--color-muted)]">
                        {match.snippet}
                      </span>
                    ) : null}
                  </button>
                </li>
              ))
            )}
            </ul>
          </>
        ) : null}
      </section>

      {preview ? (
        <section
          data-component="FolderBridgePreview"
          className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
        >
          <div className="flex items-center justify-between">
            <h2 className="text-xs uppercase tracking-wide text-[var(--color-muted)]">
              {preview.folderLabel}/{preview.path}
            </h2>
            <button
              type="button"
              onClick={() => setPreview(null)}
              className="rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs"
            >
              Close
            </button>
          </div>
          <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-xs text-[var(--color-muted)]">
            {preview.snippet ?? "No preview available for this file type."}
          </pre>
        </section>
      ) : null}
    </div>
  );
}
