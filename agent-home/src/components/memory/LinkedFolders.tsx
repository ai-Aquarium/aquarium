"use client";

import { useCallback, useEffect, useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import type { FolderLink, FolderLinkSources } from "@/types";

const KIND_LABEL: Record<FolderLink["source_kind"], string> = {
  network: "Network folder",
  browser: "Folder on your computer",
  box: "Folder on this box",
  drive: "Google Drive folder",
  onedrive: "OneDrive / SharePoint folder",
};

/** One line on what a link's last pass did. */
export function describeResult(link: FolderLink): string {
  const r = link.last_result;
  if (link.sync_requested) return "Syncing soon…";
  if (!r || !link.last_run_at) return "Not synced yet";
  if (r.error) return r.error;
  const parts = (["added", "changed", "removed", "restored", "skipped"] as const)
    .filter((k) => r[k])
    .map((k) => `${r[k]} ${k}`);
  const failed = r.failures?.length ? `, ${r.failures.length} failed` : "";
  const more = r.complete ? "" : " (more next pass)";
  return `${parts.length ? parts.join(", ") : "up to date"}${failed}${more}`;
}

/**
 * FG-40: folders kept in memory. With `projectId` the links of that project
 * (their files become project documents); without, the caller's own memory.
 * Removed files stay in memory, marked as removed.
 */
export function LinkedFolders({
  projectId,
  archived = false,
  fetchImpl,
}: {
  projectId?: string;
  archived?: boolean;
  fetchImpl?: typeof fetch;
}) {
  const doFetch = fetchImpl ?? globalThis.fetch;
  const [links, setLinks] = useState<FolderLink[] | null>(null);
  const [sources, setSources] = useState<FolderLinkSources | null>(null);
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<FolderLink["source_kind"]>("network");
  const [sourceId, setSourceId] = useState("");
  const [skip, setSkip] = useState("");
  const [driveAccount, setDriveAccount] = useState("");
  const [error, setError] = useState("");

  const fetchLinks = useCallback(async (): Promise<FolderLink[]> => {
    try {
      const res = await doFetch(
        `/api/memory/folder-links?project=${encodeURIComponent(projectId ?? "personal")}`,
      );
      const data = res.ok ? await res.json() : { links: [] };
      return data.links ?? [];
    } catch {
      return [];
    }
  }, [doFetch, projectId]);

  const load = useCallback(async () => setLinks(await fetchLinks()), [fetchLinks]);

  useEffect(() => {
    let alive = true;
    void fetchLinks().then((next) => {
      if (alive) setLinks(next);
    });
    return () => {
      alive = false;
    };
  }, [fetchLinks]);

  const openForm = async () => {
    setOpen(true);
    if (sources) return;
    try {
      const res = await doFetch("/api/memory/folder-links/sources");
      if (res.ok) setSources(await res.json());
    } catch {
      // The box path can still be typed.
    }
  };

  const send = async (url: string, init: RequestInit): Promise<boolean> => {
    setError("");
    try {
      const res = await doFetch(url, init);
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        setError(typeof data?.detail === "string" ? data.detail : "That didn't go through.");
        return false;
      }
      return true;
    } catch {
      setError("That didn't go through.");
      return false;
    }
  };

  const link = async () => {
    const ok = await send("/api/memory/folder-links", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        source_kind: kind,
        source_id: kind === "drive" ? `${driveAccount}:${sourceId.trim()}` : sourceId,
        ...(projectId ? { project: projectId } : {}),
        skip_patterns: skip.split(",").map((p) => p.trim()).filter(Boolean),
      }),
    });
    if (ok) {
      setOpen(false);
      setSourceId("");
      setSkip("");
      await load();
    }
  };

  const options = kind === "network" ? sources?.network ?? [] : kind === "browser" ? sources?.browser ?? [] : [];
  const btn = "rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs disabled:opacity-50";

  return (
    <section
      data-component="LinkedFolders"
      className="flex flex-col gap-2 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
    >
      <div className="flex items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">📁 Linked folders</h2>
          <p className="text-xs text-[var(--color-muted)]">
            {projectId
              ? "Files in these folders are kept in this project's memory."
              : "Files in these folders are kept in your memory."}{" "}
            Files deleted from a folder stay, marked as removed.
          </p>
        </div>
        {archived || open ? null : (
          <button
            type="button"
            data-appmcp-hint="Opens the form to link a folder to memory"
            onClick={() => void openForm()}
            className="rounded-lg border border-[var(--color-accent)] px-3 py-1.5 text-xs font-medium text-[var(--color-accent)]"
          >
            Link a folder…
          </button>
        )}
      </div>

      {links === null ? null : links.length === 0 ? (
        <p className="text-sm text-[var(--color-muted)]">No folders linked yet.</p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {links.map((item) => (
            <li key={item.id} data-folder-link={item.id} className="flex flex-wrap items-center gap-2 text-sm">
              <span className="min-w-0 flex-1">
                <span className="block truncate">{item.label}</span>
                <span className="block truncate text-xs text-[var(--color-muted)]">
                  {KIND_LABEL[item.source_kind]} · {describeResult(item)}
                </span>
              </span>
              {archived ? null : (
                <>
                  <ActionButton
                    busyLabel="Starting…"
                    data-appmcp-hint="Runs this folder link's memory sync now"
                    onAction={async () => {
                      if (await send(`/api/memory/folder-links/${encodeURIComponent(item.id)}/sync`, { method: "POST" })) {
                        await load();
                      }
                    }}
                    className={btn}
                  >
                    Sync now
                  </ActionButton>
                  <ActionButton
                    busyLabel="Unlinking…"
                    data-appmcp-hint="Stops syncing this folder; its documents stay in memory"
                    onAction={async () => {
                      if (await send(`/api/memory/folder-links/${encodeURIComponent(item.id)}`, { method: "DELETE" })) {
                        await load();
                      }
                    }}
                    className={btn}
                  >
                    Unlink
                  </ActionButton>
                </>
              )}
            </li>
          ))}
        </ul>
      )}

      {open ? (
        <div className="flex flex-col gap-2 rounded-xl bg-[var(--color-surface-2)] p-2 text-xs">
          <label className="flex items-center gap-2">
            Kind
            <select
              aria-label="Folder kind"
              data-appmcp-hint="Chooses which kind of folder to link"
              value={kind}
              onChange={(e) => {
                const next = e.target.value as FolderLink["source_kind"];
                setKind(next);
                setSourceId(next === "box" ? sources?.workspace ?? "" : "");
                setDriveAccount(next === "drive" ? sources?.drive?.[0] ?? "" : "");
              }}
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1"
            >
              <option value="network">{KIND_LABEL.network}</option>
              <option value="browser">{KIND_LABEL.browser}</option>
              <option value="box">{KIND_LABEL.box}</option>
              <option value="drive">{KIND_LABEL.drive}</option>
              {sources?.onedrive ? <option value="onedrive">{KIND_LABEL.onedrive}</option> : null}
            </select>
          </label>
          {kind === "drive" ? (
            <>
              <select
                aria-label="Google account"
                data-appmcp-hint="Chooses the connected Google account that can open the folder"
                value={driveAccount}
                onChange={(e) => setDriveAccount(e.target.value)}
                className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1"
              >
                <option value="">
                  {sources?.drive?.length ? "Choose an account" : "No Google account connected for you"}
                </option>
                {(sources?.drive ?? []).map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
              <input
                aria-label="Drive folder link"
                data-appmcp-hint="Link or id of the Google Drive folder to keep in memory"
                value={sourceId}
                onChange={(e) => setSourceId(e.target.value)}
                placeholder="https://drive.google.com/drive/folders/…"
                className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1"
              />
            </>
          ) : kind === "onedrive" ? (
            <input
              aria-label="OneDrive or SharePoint folder link"
              data-appmcp-hint="Sharing link or drives/<drive id>/items/<item id> of the OneDrive or SharePoint folder to keep in memory"
              value={sourceId}
              onChange={(e) => setSourceId(e.target.value)}
              placeholder="https://contoso.sharepoint.com/:f:/s/…"
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1"
            />
          ) : kind === "box" ? (
            <input
              aria-label="Folder path"
              data-appmcp-hint="Path of the box folder to link, inside your workspace or the project's folders"
              value={sourceId}
              onChange={(e) => setSourceId(e.target.value)}
              placeholder={sources?.workspace ?? "/path/to/folder"}
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 font-mono"
            />
          ) : (
            <select
              aria-label="Folder"
              data-appmcp-hint="Chooses the folder to link"
              value={sourceId}
              onChange={(e) => setSourceId(e.target.value)}
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1"
            >
              <option value="">
                {sources === null
                  ? "Loading folders…"
                  : options.length
                    ? "Choose a folder"
                    : kind === "browser"
                      ? "No folder with Local copy on"
                      : "No network folders"}
              </option>
              {options.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.label}
                </option>
              ))}
            </select>
          )}
          <input
            aria-label="Skip patterns"
            data-appmcp-hint="Comma-separated patterns to skip, such as *.tmp or Archive/"
            value={skip}
            onChange={(e) => setSkip(e.target.value)}
            placeholder="Skip (optional): *.tmp, Archive/"
            className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1"
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              data-appmcp-hint="Closes the link form without linking"
              onClick={() => setOpen(false)} className="text-xs text-[var(--color-muted)] underline">
              Cancel
            </button>
            <ActionButton
              busyLabel="Linking…"
              disabled={!sourceId || (kind === "drive" && !driveAccount)}
              data-appmcp-hint="Links the chosen folder to memory"
              onAction={() => link()}
              className={btn}
            >
              Link folder
            </ActionButton>
          </div>
        </div>
      ) : null}
      {error ? <p className="text-xs text-[var(--color-danger)]">{error}</p> : null}
    </section>
  );
}
