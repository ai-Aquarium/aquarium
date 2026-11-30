"use client";

import { useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import {
  DEFAULT_INTERVAL_HOURS,
  MAX_INTERVAL_HOURS,
  MIN_INTERVAL_HOURS,
  setCopyInterval,
  syncFolder,
  validInterval,
} from "@/lib/folder-bridge/localCopy";
import type { CopyView, SyncProgress } from "@/lib/folder-bridge/localCopy";
import { useAction } from "@/lib/use-action";

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

/** "3 h", "12 min", "2 d" for a span in ms (never negative). */
export function span(ms: number): string {
  const min = Math.max(0, Math.round(ms / 60_000));
  if (min < 60) return `${Math.max(1, min)} min`;
  const h = Math.round(min / 60);
  if (h < 48) return `${h} h`;
  return `${Math.round(h / 24)} d`;
}

export function syncedAgo(view: CopyView, now: number): string | null {
  return view.lastSyncAt ? `synced ${span(now - Date.parse(view.lastSyncAt))} ago` : null;
}

export function copySize(view: CopyView): string {
  return `${view.files.toLocaleString("en-US")} files · ${formatBytes(view.bytes)}`;
}

interface Props {
  view: CopyView;
  progress: SyncProgress | null;
  /** The tab is connected and this folder's permission is granted. */
  live: boolean;
  connected: boolean;
  now: number;
}

/** The "Local copy" details under one browser folder row. */
export function LocalCopyRow({ view, progress, live, connected, now }: Props) {
  const [hours, setHours] = useState(String(view.intervalHours || DEFAULT_INTERVAL_HOURS));
  const [error, setError] = useState<string | null>(null);
  const [shownInterval, setShownInterval] = useState(view.intervalHours);
  if (shownInterval !== view.intervalHours) {
    setShownInterval(view.intervalHours);
    setHours(String(view.intervalHours));
  }

  const saveInterval = useAction(async () => {
    const value = Number(hours);
    if (value === view.intervalHours) return;
    if (!validInterval(value)) {
      setError(`Enter ${MIN_INTERVAL_HOURS}-${MAX_INTERVAL_HOURS} hours.`);
      return;
    }
    setError(null);
    try {
      await setCopyInterval(view.folderId, value);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save.");
    }
  });

  const sync = async () => {
    setError(null);
    try {
      await syncFolder(view.folderId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The sync failed.");
    }
  };

  const ago = syncedAgo(view, now);
  const result = view.lastResult;
  const syncing = progress !== null;
  const percent =
    progress && progress.bytesTotal > 0
      ? Math.min(100, (progress.bytesDone / progress.bytesTotal) * 100)
      : syncing
        ? 100
        : 0;
  const next = !view.lastSyncAt
    ? syncing || live
      ? "first copy starts now"
      : "first copy starts when you connect"
    : view.nextDueAt
      ? Date.parse(view.nextDueAt) <= now
        ? live
          ? "catch-up due now"
          : "catch-up runs when you connect"
        : `next catch-up in ${span(Date.parse(view.nextDueAt) - now)}`
      : null;

  return (
    <div
      data-component="FolderBridgeLocalCopy"
      className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-[var(--color-muted)]"
    >
      <span>
        Agent reads:{" "}
        {live ? (
          <span className="text-[var(--color-success)]">live folder on your Mac</span>
        ) : ago ? (
          <span className="text-[var(--color-warn-text)]">local copy ({ago})</span>
        ) : (
          <span className="text-[var(--color-danger)]">nothing yet — no copy has finished</span>
        )}
      </span>
      <span data-component="FolderBridgeLocalCopyStats">
        {ago ? `${copySize(view)} · ${ago}` : "Not synced yet"}
        {ago && result
          ? ` (+${result.added} added, ${result.changed} changed, ${result.removed} removed)`
          : ""}
        {next ? ` · ${next}` : ""}
      </span>
      <label className="flex items-center gap-1">
        every
        <input
          type="number"
          min={MIN_INTERVAL_HOURS}
          max={MAX_INTERVAL_HOURS}
          step={1}
          value={hours}
          disabled={!connected}
          aria-label="Catch-up interval in hours"
          data-appmcp-hint="How often the local copy catches up, in hours (1-720)"
          onChange={(e) => setHours(e.target.value)}
          onBlur={() => void saveInterval.run()}
          onKeyDown={(e) => {
            if (e.key === "Enter") void saveInterval.run();
          }}
          className="w-16 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-xs"
        />
        hours
      </label>
      <ActionButton
        onAction={() => sync()}
        busy={syncing}
        busyLabel="Syncing…"
        disabled={!live}
        title={live ? undefined : "Open /files/bridge and connect to sync"}
        data-appmcp-hint="Catch up this folder's local copy now"
        className="rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs disabled:opacity-50"
      >
        Sync now
      </ActionButton>
      {syncing && progress ? (
        <div data-component="FolderBridgeLocalCopyProgress" className="basis-full">
          <div className="flex justify-between">
            <span>
              Copying {progress.filesDone.toLocaleString("en-US")} of{" "}
              {progress.filesTotal.toLocaleString("en-US")} changed files
            </span>
            <span>
              {formatBytes(progress.bytesDone)} / {formatBytes(progress.bytesTotal)}
            </span>
          </div>
          <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-[var(--color-border)]">
            <div
              className="h-full rounded-full bg-[var(--color-accent)] transition-[width]"
              style={{ width: `${percent}%` }}
            />
          </div>
        </div>
      ) : null}
      {view.lastError || error ? (
        <span role="alert" className="basis-full text-[var(--color-danger)]">
          {error ?? `Sync stopped: ${view.lastError}`}
        </span>
      ) : null}
      <span className="basis-full">
        Browser folders only catch up while this tab is open and connected. If a
        catch-up is overdue it starts as soon as you open /files/bridge.
      </span>
    </div>
  );
}
