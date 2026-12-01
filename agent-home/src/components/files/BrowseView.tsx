"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ResizableTable } from "@/components/get-ready/ResizableTable";
import { useLocale, useT } from "@/i18n";
import { htmlLang } from "@/i18n/config";
import { BrowseSkeleton, PlacesSkeleton } from "@/components/files/FilesSkeletons";
import { setPendingAttachments } from "@/lib/chat/pending-attachments";
import { importFile, listDirectoryEntries, resolveFile } from "@/lib/folder-bridge/fsOps";
import {
  fileSystemAccessSupported,
  getFolderHandle,
  reapproveFolder,
  restoreFolders,
} from "@/lib/folder-bridge/handles";
import type { FolderPermission } from "@/lib/folder-bridge/types";
import type {
  BrowseCopy,
  BrowseEntry,
  BrowseListing,
  BrowsePlace,
  BrowseSource,
  ChatAttachment,
} from "@/types";
import { formatLocalTime } from "@/components/settings/VpnConnections";
import { ActionButton } from "@/components/ui/ActionButton";
import { SlowHint } from "@/components/ui/SlowHint";
import { Spinner } from "@/components/ui/Spinner";
import { useConfirm } from "@/components/ui/useConfirm";
import { ChevronRightIcon } from "@/components/ui/icons";
import { Maximizable, MaximizeToggle } from "@/components/ui/Maximizable";
import { Sheet } from "@/components/ui/Sheet";

/** Wide enough for the three-pane layout; without matchMedia (tests) assume yes. */
function useThreePanes(): boolean {
  const [wide, setWide] = useState(true);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(min-width: 1280px)");
    const sync = () => setWide(mq.matches);
    sync();
    mq.addEventListener?.("change", sync);
    return () => mq.removeEventListener?.("change", sync);
  }, []);
  return wide;
}

/** A place on the left: a folder on this computer, a network folder or the workspace. */
export interface Place {
  key: string;
  source: "local" | "server";
  kind: "local" | "network" | "workspace";
  id: string;
  name: string;
  vpn?: string | null;
  shared?: boolean;
  trusted?: boolean;
  permission?: FolderPermission;
  /** A network folder's local copy; Browse reads it once a sync has finished. */
  copy?: BrowseCopy | null;
}

/** Where the open folder was actually read from (`/api/browse/list`'s answer). */
export interface ListedFrom {
  source: "workspace" | "live" | "copy";
  copy: BrowseCopy | null;
}

const TEXT_PREVIEW_MAX = 512 * 1024;
const TEXT_EXT = new Set(["txt", "md", "csv", "json", "log", "xml", "yaml", "yml", "ini", "html"]);
const IMAGE_EXT = new Set(["png", "jpg", "jpeg", "gif", "webp", "avif", "bmp"]);

type PreviewKind = "image" | "text" | "pdf" | "none";

export function previewKind(name: string): PreviewKind {
  const ext = name.toLowerCase().split(".").pop() ?? "";
  if (IMAGE_EXT.has(ext)) return "image";
  if (TEXT_EXT.has(ext)) return "text";
  if (ext === "pdf") return "pdf";
  return "none";
}

export function fileIcon(entry: Pick<BrowseEntry, "kind" | "name">): string {
  if (entry.kind === "directory") return "📁";
  const ext = entry.name.toLowerCase().split(".").pop() ?? "";
  if (IMAGE_EXT.has(ext)) return "🖼️";
  if (["xls", "xlsx", "csv", "numbers"].includes(ext)) return "📊";
  if (TEXT_EXT.has(ext) || ["doc", "docx"].includes(ext)) return "📝";
  return "📄";
}

export function formatSize(n: number | null): string {
  if (n === null) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

export function serverFileUrl(
  place: string,
  path: string,
  download = false,
  source?: BrowseSource,
): string {
  const qs = new URLSearchParams({ place, path });
  if (source && source !== "auto") qs.set("source", source);
  if (download) qs.set("download", "1");
  return `/api/browse/file?${qs.toString()}`;
}

export type SortKey = "name" | "size" | "modified";
export type SortDir = "asc" | "desc";

export const PAGE_SIZE = 50;

/** Folders always come first; within each group, sort by the chosen column. */
export function sortBrowse(entries: BrowseEntry[], key: SortKey, dir: SortDir): BrowseEntry[] {
  const sign = dir === "asc" ? 1 : -1;
  const byName = (a: BrowseEntry, b: BrowseEntry) =>
    a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" });
  return [...entries].sort((a, b) => {
    const kind = Number(a.kind !== "directory") - Number(b.kind !== "directory");
    if (kind) return kind;
    let diff = 0;
    if (key === "size") diff = (a.size ?? -1) - (b.size ?? -1);
    else if (key === "modified") diff = Date.parse(a.modified_at ?? "") - Date.parse(b.modified_at ?? "") || 0;
    return sign * (diff || byName(a, b));
  });
}

function sortEntries(entries: BrowseEntry[]): BrowseEntry[] {
  return sortBrowse(entries, "name", "asc");
}

async function detailOf(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => null)) as { detail?: string } | null;
  return body?.detail || fallback;
}

function errText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

async function localFile(place: Place, path: string): Promise<File> {
  const handle = getFolderHandle(place.id);
  if (!handle) throw new Error("folder unavailable");
  return (await resolveFile(handle, path)).getFile();
}

type Preview =
  | { state: "loading" }
  | { state: "image"; url: string }
  | { state: "text"; text: string }
  | { state: "none" | "tooBig" };

/**
 * Files → Browse: click through folders, one level at a time, read-only.
 * Folders on this computer are listed by the browser (Folder Bridge handles);
 * network folders and the workspace go through `/api/browse/*`.
 */
export function BrowseView() {
  const { ask: askConfirm, dialog } = useConfirm();
  const t = useT("filesBrowse");
  const threePanes = useThreePanes();
  const locale = useLocale();
  const router = useRouter();

  const [places, setPlaces] = useState<Place[]>([]);
  const [placesError, setPlacesError] = useState<string | null>(null);
  const [placesLoading, setPlacesLoading] = useState(true);
  const [localSupported, setLocalSupported] = useState(true);
  const [placeKey, setPlaceKey] = useState<string | null>(null);
  const [path, setPath] = useState("");
  const [entries, setEntries] = useState<BrowseEntry[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [sortKey, setSortKey] = useState<SortKey>("name");
  const [sortDir, setSortDir] = useState<SortDir>("asc");
  const [page, setPage] = useState(1);
  const [opening, setOpening] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [selected, setSelected] = useState<BrowseEntry | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [localUrl, setLocalUrl] = useState<string | null>(null);
  const [action, setAction] = useState<"save" | "ask" | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  /** Network folders the user switched to the live share (default: local copy when usable). */
  const [liveWanted, setLiveWanted] = useState<Record<string, boolean>>({});
  const [listedFrom, setListedFrom] = useState<ListedFrom | null>(null);
  const seq = useRef(0);

  const place = places.find((p) => p.key === placeKey) ?? null;
  const busy = opening !== null;

  useEffect(() => {
    let cancelled = false;
    const supported = fileSystemAccessSupported();
    void (async () => {
      const out: Place[] = [];
      if (supported) {
        const records = await restoreFolders().catch(() => []);
        for (const r of records) {
          out.push({
            key: `local:${r.id}`,
            source: "local",
            kind: "local",
            id: r.id,
            name: r.label,
            permission: r.permission,
          });
        }
      }
      try {
        const res = await fetch("/api/browse/places", { cache: "no-store" });
        if (!res.ok) throw new Error(await detailOf(res, `HTTP ${res.status}`));
        const body = (await res.json()) as { places: BrowsePlace[] };
        for (const p of body.places) {
          out.push({
            key: `server:${p.id}`,
            source: "server",
            kind: p.kind,
            id: p.id,
            name: p.kind === "workspace" ? t("workspaceName") : p.name,
            vpn: p.vpn,
            shared: p.shared,
            trusted: p.trusted_for_import,
            copy: p.copy ?? null,
          });
        }
      } catch (err) {
        if (!cancelled) setPlacesError(errText(err));
      }
      if (cancelled) return;
      setLocalSupported(supported);
      setPlaces(out);
      setPlacesLoading(false);
    })();
    return () => {
      cancelled = true;
    };
  }, [t]);

  const blobUrl = useRef<string | null>(null);
  const previewSeq = useRef(0);

  const clearSelection = useCallback(() => {
    previewSeq.current += 1;
    if (blobUrl.current) URL.revokeObjectURL(blobUrl.current);
    blobUrl.current = null;
    setSelected(null);
    setPreview(null);
    setLocalUrl(null);
  }, []);

  useEffect(
    () => () => {
      if (blobUrl.current) URL.revokeObjectURL(blobUrl.current);
    },
    [],
  );

  const open = useCallback(
    async (target: Place, nextPath: string, openingKey: string, wantLive?: boolean) => {
      const mine = ++seq.current;
      setOpening(openingKey);
      setListError(null);
      try {
        let list: BrowseEntry[];
        let cut = false;
        let from: ListedFrom | null = null;
        if (target.source === "local") {
          const handle = getFolderHandle(target.id);
          if (!handle) throw new Error(t("local.gone"));
          const raw = await listDirectoryEntries(handle, nextPath);
          list = sortEntries(
            raw.map((e) => ({
              name: e.name,
              path: e.path,
              kind: e.kind,
              size: e.kind === "file" ? (e.size ?? null) : null,
              modified_at: e.modifiedAt ?? null,
            })),
          );
        } else {
          const qs = new URLSearchParams({ place: target.id, path: nextPath });
          if (wantLive ?? liveWanted[target.key]) qs.set("source", "live");
          const res = await fetch(`/api/browse/list?${qs.toString()}`, { cache: "no-store" });
          if (!res.ok) throw new Error(await detailOf(res, `HTTP ${res.status}`));
          const body = (await res.json()) as BrowseListing;
          list = body.entries;
          cut = body.truncated;
          from = body.source ? { source: body.source, copy: body.copy ?? null } : null;
          if (body.copy !== undefined) {
            setPlaces((all) =>
              all.map((x) => (x.key === target.key ? { ...x, copy: body.copy ?? null } : x)),
            );
          }
        }
        if (mine !== seq.current) return;
        setPlaceKey(target.key);
        setPath(nextPath);
        setEntries(list);
        setPage(1);
        setTruncated(cut);
        setListedFrom(from);
        clearSelection();
        setNotice(null);
      } catch (err) {
        if (mine !== seq.current) return;
        setPlaceKey(target.key);
        setListedFrom(null);
        setListError(errText(err));
        setEntries([]);
        clearSelection();
      } finally {
        if (mine === seq.current) setOpening(null);
      }
    },
    [t, clearSelection, liveWanted],
  );

  /** Files of the open folder are read from the same side it was listed from. */
  const readFrom = (p: Place): BrowseSource | undefined =>
    p.kind === "network" && listedFrom && listedFrom.source !== "workspace"
      ? listedFrom.source
      : undefined;

  function switchSource(p: Place, live: boolean) {
    if (busy) return;
    setLiveWanted((all) => ({ ...all, [p.key]: live }));
    void open(p, path, `place:${p.key}`, live);
  }

  function choosePlace(p: Place) {
    if (busy) return;
    setPath("");
    if (p.source === "local" && p.permission !== "granted") {
      setPlaceKey(p.key);
      setEntries([]);
      clearSelection();
      setListError(null);
      return;
    }
    void open(p, "", `place:${p.key}`);
  }

  async function reapprove(p: Place) {
    const permission = await reapproveFolder(p.id).catch(() => "denied" as const);
    setPlaces((all) => all.map((x) => (x.key === p.key ? { ...x, permission } : x)));
    if (permission === "granted") void open({ ...p, permission }, "", `place:${p.key}`);
  }


  async function select(p: Place, entry: BrowseEntry) {
    clearSelection();
    const mine = previewSeq.current;
    const kind = previewKind(entry.name);
    setSelected(entry);
    setNotice(null);
    setPreview({ state: "loading" });
    const show = (next: Preview) => {
      if (mine === previewSeq.current) setPreview(next);
    };
    try {
      if (p.source === "local") {
        const file = await localFile(p, entry.path);
        if (mine !== previewSeq.current) return;
        blobUrl.current = URL.createObjectURL(file);
        setLocalUrl(blobUrl.current);
        if (kind === "image") show({ state: "image", url: blobUrl.current });
        else if (kind === "text" && file.size <= TEXT_PREVIEW_MAX)
          show({ state: "text", text: await file.text() });
        else show({ state: kind === "text" ? "tooBig" : "none" });
        return;
      }
      const url = serverFileUrl(p.id, entry.path, false, readFrom(p));
      if (kind === "image") show({ state: "image", url });
      else if (kind === "text" && (entry.size ?? 0) <= TEXT_PREVIEW_MAX) {
        const res = await fetch(url, { cache: "no-store" });
        show(res.ok ? { state: "text", text: await res.text() } : { state: "none" });
      } else show({ state: kind === "text" ? "tooBig" : "none" });
    } catch {
      show({ state: "none" });
    }
  }

  async function save(p: Place, entry: BrowseEntry) {
    if (action) return;
    if (
      p.kind === "network" &&
      !p.trusted &&
      !(await askConfirm({
        title: t("file.save"),
        body: t("file.confirmUntrusted", { folder: p.name, name: entry.name }),
        confirmLabel: t("file.save"),
        tone: "accent",
      }))
    ) {
      return;
    }
    setAction("save");
    setNotice(null);
    try {
      if (p.source === "local") {
        const handle = getFolderHandle(p.id);
        if (!handle) throw new Error(t("local.gone"));
        await importFile(handle, p.id, p.name, entry.path);
      } else {
        const res = await fetch("/api/browse/save", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ place: p.id, path: entry.path, source: readFrom(p) }),
        });
        const body = (await res.json().catch(() => null)) as
          | { ok?: boolean; detail?: string }
          | null;
        if (!res.ok || !body?.ok) throw new Error(body?.detail || `HTTP ${res.status}`);
      }
      setNotice({ ok: true, text: t("file.saved") });
    } catch (err) {
      setNotice({ ok: false, text: t("file.failed", { detail: errText(err) }) });
    } finally {
      setAction(null);
    }
  }

  async function ask(p: Place, entry: BrowseEntry) {
    if (action) return;
    setAction("ask");
    setNotice(null);
    try {
      let res: Response;
      if (p.source === "local") {
        const form = new FormData();
        form.set("file", await localFile(p, entry.path), entry.name);
        res = await fetch("/api/chat/upload", { method: "POST", body: form });
      } else {
        res = await fetch("/api/browse/attach", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ place: p.id, path: entry.path, source: readFrom(p) }),
        });
      }
      if (!res.ok) throw new Error(await detailOf(res, `HTTP ${res.status}`));
      const attachment = (await res.json()) as ChatAttachment;
      setPendingAttachments([attachment]);
      router.push(`/chat?draft=${encodeURIComponent(t("askDraft", { name: entry.name }))}`);
    } catch (err) {
      setNotice({ ok: false, text: t("file.failed", { detail: errText(err) }) });
      setAction(null);
    }
  }

  function enter(entry: BrowseEntry) {
    if (busy || !place) return;
    if (entry.kind === "directory") void open(place, entry.path, `entry:${entry.path}`);
    else void select(place, entry);
  }

  const date = (iso: string | null) =>
    iso ? new Date(iso).toLocaleDateString(htmlLang(locale), { dateStyle: "medium" }) : "—";

  const hint = (p: Place) =>
    p.kind === "local"
      ? t("hint.local")
      : p.kind === "workspace"
        ? t("hint.workspace")
        : p.copy?.available && !liveWanted[p.key]
          ? t("hint.networkCopy", { time: formatLocalTime(p.copy.synced_at) ?? "—" })
          : p.shared
            ? t("hint.networkShared")
            : t("hint.network", { vpn: p.vpn ?? "" });

  /** Which side of a network folder the user is looking at, and the switch. */
  function sourceBanner(p: Place) {
    if (p.kind !== "network" || !listedFrom || listedFrom.source === "workspace") return null;
    const copy = listedFrom.copy;
    const onCopy = listedFrom.source === "copy";
    const time = formatLocalTime(copy?.synced_at ?? null) ?? "—";
    const firstCopy = !copy?.available && copy?.state === "syncing";
    const percent = copy?.progress?.percent;
    const switchCls =
      "min-h-9 shrink-0 rounded-lg border border-[var(--color-border)] px-3 py-1 text-xs hover:bg-[var(--color-bg)] disabled:opacity-60";
    return (
      <div
        data-component="BrowseSource"
        data-source={listedFrom.source}
        role="note"
        className="mb-3 flex flex-col gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)] p-3 text-xs sm:flex-row sm:items-center sm:justify-between"
      >
        <div className="min-w-0">
          <div className="text-sm font-medium text-[var(--color-text)]">
            <span aria-hidden>{onCopy ? "💾 " : "🌐 "}</span>
            {onCopy
              ? t(copy?.state === "syncing" ? "source.copySyncing" : "source.copy", { time })
              : t("source.live")}
          </div>
          <p className="mt-0.5 text-[var(--color-muted)]">
            {onCopy ? t("source.copyNote") : t("source.liveNote")}
          </p>
          {firstCopy ? (
            <p className="mt-0.5 text-[var(--color-muted)]">
              {percent === null || percent === undefined
                ? t("source.firstCopyStarting")
                : t("source.firstCopy", { percent })}
            </p>
          ) : null}
        </div>
        {onCopy ? (
          <button
            type="button"
            data-appmcp-hint="Read this network folder live from the file server instead of its local copy"
            disabled={busy}
            onClick={() => switchSource(p, true)}
            className={switchCls}
          >
            {t("source.openLive")}
          </button>
        ) : copy?.available ? (
          <button
            type="button"
            data-appmcp-hint="Read this network folder from its last finished local copy"
            disabled={busy}
            onClick={() => switchSource(p, false)}
            className={switchCls}
          >
            {t("source.useCopy")}
          </button>
        ) : null}
      </div>
    );
  }

  const groups: { kind: Place["kind"]; label: string; icon: string }[] = [
    { kind: "local", label: t("places.local"), icon: "💻" },
    { kind: "network", label: t("places.network"), icon: "🗄️" },
    { kind: "workspace", label: t("places.workspace"), icon: "📁" },
  ];
  const iconOf = (p: Place) => groups.find((g) => g.kind === p.kind)?.icon ?? "📁";

  const sorted = useMemo(() => sortBrowse(entries, sortKey, sortDir), [entries, sortKey, sortDir]);
  const pages = Math.max(1, Math.ceil(sorted.length / PAGE_SIZE));
  const current = Math.min(page, pages);
  const pageEntries = sorted.slice((current - 1) * PAGE_SIZE, current * PAGE_SIZE);

  function sortBy(key: SortKey) {
    if (key === sortKey) setSortDir(sortDir === "asc" ? "desc" : "asc");
    else {
      setSortKey(key);
      setSortDir(key === "name" ? "asc" : "desc");
    }
    setPage(1);
  }

  const sortHeader = (key: SortKey, label: string) => (
    <button
      type="button"
      data-sort={key}
      onClick={() => sortBy(key)}
      aria-label={t("sort.by", { column: label })}
      className="flex w-full items-center gap-1 text-left hover:text-[var(--color-text)]"
    >
      {label}
      <span aria-hidden className={sortKey === key ? "text-[var(--color-text)]" : "opacity-40"}>
        {sortKey === key && sortDir === "desc" ? "▼" : "▲"}
      </span>
    </button>
  );

  function renderFilePanel(place: Place, selected: BrowseEntry, inSheet: boolean) {
    return (
          <div className={inSheet ? "" : "rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4"}>
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="break-all text-sm font-semibold">{selected.name}</div>
                <div className="mt-1 text-xs text-[var(--color-muted)]">
                  {formatSize(selected.size)} · {date(selected.modified_at)}
                </div>
              </div>
              {inSheet ? null : (
                <button
                  type="button"
                  onClick={clearSelection}
                  className="text-xs text-[var(--color-muted)]"
                >
                  {t("file.close")}
                </button>
              )}
            </div>
            <div className="mt-3">{renderPreview(preview, t, selected.name)}</div>
            <div className="mt-3 flex flex-col gap-2">
              <ActionButton busyLabel={t("file.attaching")}
                disabled={action !== null}
                onAction={() => ask(place, selected)}
                className="rounded-lg bg-[var(--color-accent)] px-3 py-2 text-sm text-[var(--color-accent-fg)] disabled:opacity-60"
              >
                {action === "ask" ? t("file.attaching") : t("file.ask")}
              </ActionButton>
              <ActionButton busyLabel={t("file.saving")}
                disabled={action !== null}
                onAction={() => save(place, selected)}
                className="rounded-lg border border-[var(--color-border)] px-3 py-2 text-sm disabled:opacity-60"
              >
                {action === "save" ? t("file.saving") : t("file.save")}
              </ActionButton>
              {fileLinks(place, selected, localUrl, t, readFrom(place))}
            </div>
            {notice ? (
              <p
                role="status"
                className={`mt-3 text-xs ${notice.ok ? "text-[var(--color-success)]" : "text-[var(--color-warn-text)]"}`}
              >
                {notice.text}{" "}
                {notice.ok ? (
                  <Link href="/files" className="underline">
                    {t("file.savedLink")}
                  </Link>
                ) : null}
              </p>
            ) : null}
          </div>
    );
  }

  const crumbs = path ? path.split("/") : [];
  // A network folder can take seconds per level: say so above the list.
  const openingPlace = places.find((p) => opening === `place:${p.key}`) ?? place;
  const openingSelf =
    opening !== null && (!opening.startsWith("entry:") || place?.kind === "network");
  const slowHint = openingPlace?.kind === "network" ? t("openingSlow") : t("opening");

  return (
    <div
      data-component="BrowseView"
      className={`grid gap-4 md:grid-cols-[240px_minmax(0,1fr)] ${threePanes ? "xl:grid-cols-[260px_minmax(0,1fr)_320px]" : ""}`}
    >
      {/* Places: a sidebar on a computer, chips on a phone. */}
      <nav
        aria-label={t("places.label")}
        aria-busy={placesLoading}
        className="hidden self-start rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3 md:block"
      >
        {placesLoading ? <PlacesSkeleton /> : null}
        {(placesLoading ? [] : groups).map((g) => {
          const mine = places.filter((p) => p.kind === g.kind);
          return (
            <div key={g.kind} className="mb-3">
              <div className="px-2 pb-1 pt-2 text-[11px] uppercase tracking-wider text-[var(--color-muted)]">
                {g.label}
              </div>
              {g.kind === "local" && !localSupported ? (
                <p className="px-2 text-xs text-[var(--color-muted)]">{t("local.unsupported")}</p>
              ) : mine.length === 0 && !placesLoading ? (
                <p className="px-2 text-xs text-[var(--color-muted)]">{t("places.none")}</p>
              ) : (
                mine.map((p) => (
                  <button
                    key={p.key}
                    type="button"
                    data-place={p.key}
                    disabled={busy}
                    aria-current={p.key === placeKey ? "true" : undefined}
                    onClick={() => choosePlace(p)}
                    className={`mb-2 flex min-h-11 w-full items-center gap-2 rounded-[var(--radius-md)] border p-3 text-left text-sm disabled:cursor-wait ${
                      p.key === placeKey
                        ? "border-[var(--color-accent)] bg-[var(--color-bg)]"
                        : "border-[var(--color-border)] hover:bg-[var(--color-bg)]"
                    }`}
                  >
                    <span aria-hidden>{iconOf(p)}</span>
                    <span className="min-w-0 flex-1">
                      <span className="block break-words font-medium">{p.name}</span>
                      <span className="block text-[11px] text-[var(--color-muted)]">{hint(p)}</span>
                    </span>
                    <ChevronRightIcon size={14} aria-hidden className="shrink-0 text-[var(--color-muted)]" />
                  </button>
                ))
              )}
            </div>
          );
        })}
        {placesError ? (
          <p className="px-2 text-xs text-[var(--color-warn-text)]">
            {t("places.failed", { detail: placesError })}
          </p>
        ) : null}
      </nav>

      <label className="md:hidden">
        <span className="sr-only">{t("places.label")}</span>
        <select
          data-component="BrowsePlaceSelect"
          value={placeKey ?? ""}
          disabled={busy}
          onChange={(e) => {
            const next = places.find((p) => p.key === e.target.value);
            if (next) choosePlace(next);
          }}
          className="min-h-11 w-full rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-sm"
        >
          {placeKey ? null : <option value="">{t("choose")}</option>}
          {places.map((p) => (
            <option key={p.key} value={p.key}>
              {p.name}
            </option>
          ))}
        </select>
      </label>

      <section
        className="min-w-0 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3 md:p-4"
        aria-busy={busy}
      >
        {!place ? (
          placesLoading || opening !== null ? (
            <>
              {openingSlow(true, slowHint)}
              <BrowseSkeleton />
            </>
          ) : (
            <p className="text-sm text-[var(--color-muted)]">{t("choose")}</p>
          )
        ) : place.source === "local" && place.permission !== "granted" ? (
          <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 text-sm">
            <p className="mb-3">{t("local.needsPermission", { name: place.name })}</p>
            <ActionButton
              onAction={() => reapprove(place)}
              className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-[var(--color-accent-fg)]"
            >
              {t("local.reapprove")}
            </ActionButton>
          </div>
        ) : (
          <>
            <div className="mb-2 flex flex-wrap items-center gap-1 text-sm text-[var(--color-muted)]">
              <button
                type="button"
                disabled={busy}
                onClick={() => void open(place, "", `place:${place.key}`)}
                className="hover:text-[var(--color-text)]"
              >
                {place.name}
              </button>
              {crumbs.map((c, i) => (
                <span key={i} className="flex items-center gap-1">
                  <span aria-hidden>/</span>
                  <button
                    type="button"
                    disabled={busy || i === crumbs.length - 1}
                    onClick={() => void open(place, crumbs.slice(0, i + 1).join("/"), `place:${place.key}`)}
                    className={i === crumbs.length - 1 ? "text-[var(--color-text)]" : "hover:text-[var(--color-text)]"}
                  >
                    {c}
                  </button>
                </span>
              ))}
              <span className="ml-2 rounded-full border border-[var(--color-border)] px-2 text-[11px]">
                {t("readOnly")}
              </span>
            </div>
            {openingSelf ? null : sourceBanner(place)}
            {openingSlow(openingSelf, slowHint)}
            {listError ? (
              <p className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3 text-sm text-[var(--color-warn-text)]">
                {t("listFailed", { detail: listError })}
              </p>
            ) : openingSelf ? (
              <BrowseSkeleton />
            ) : entries.length === 0 && !busy ? (
              <p className="text-sm text-[var(--color-muted)]">{t("empty")}</p>
            ) : (
              <>
                <div className="hidden md:block">
                  <ResizableTable
                    label={t("table.label")}
                    columns={[
                      sortHeader("name", t("col.name")),
                      sortHeader("size", t("col.size")),
                      sortHeader("modified", t("col.modified")),
                    ]}
                    initialWidths={[300, 90, 140]}
                  >
                    {pageEntries.map((e) => (
                      <tr
                        key={e.path}
                        data-entry={e.path}
                        className={`border-t border-[var(--color-border)] ${
                          selected?.path === e.path ? "bg-[var(--color-accent)]/10" : ""
                        }`}
                      >
                        <td className="break-words px-3 py-2">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => enter(e)}
                            className="flex w-full min-w-0 items-center gap-2 text-left disabled:cursor-wait"
                          >
                            <span aria-hidden>{fileIcon(e)}</span>
                            <span className="min-w-0 break-words">{e.name}</span>
                          </button>
                        </td>
                        <td className="whitespace-nowrap px-3 py-2 text-[var(--color-muted)]">
                          {formatSize(e.size)}
                        </td>
                        <td className="truncate px-3 py-2 text-[var(--color-muted)]">
                          {opening === `entry:${e.path}` ? (
                            <span className="text-[var(--color-warn-text)]">{t("opening")}</span>
                          ) : (
                            date(e.modified_at)
                          )}
                        </td>
                      </tr>
                    ))}
                  </ResizableTable>
                </div>
                <label className="mb-2 flex items-center gap-2 text-xs text-[var(--color-muted)] md:hidden">
                  {t("sort.label")}
                  <select
                    value={`${sortKey}:${sortDir}`}
                    onChange={(ev) => {
                      const [k, d] = ev.target.value.split(":") as [SortKey, SortDir];
                      setSortKey(k);
                      setSortDir(d);
                      setPage(1);
                    }}
                    className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-[var(--color-text)]"
                  >
                    <option value="name:asc">{t("sort.nameAsc")}</option>
                    <option value="name:desc">{t("sort.nameDesc")}</option>
                    <option value="modified:desc">{t("sort.newest")}</option>
                    <option value="modified:asc">{t("sort.oldest")}</option>
                    <option value="size:desc">{t("sort.largest")}</option>
                    <option value="size:asc">{t("sort.smallest")}</option>
                  </select>
                </label>
                <ul className="overflow-hidden rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] md:hidden">
                  {pageEntries.map((e) => (
                    <li key={e.path} className="border-b border-[var(--color-border)] last:border-b-0">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => enter(e)}
                        className={`flex w-full items-center gap-3 px-3 py-2.5 text-left text-sm ${
                          selected?.path === e.path ? "bg-[var(--color-accent)]/10" : ""
                        }`}
                      >
                        <span aria-hidden>{fileIcon(e)}</span>
                        <span className="min-w-0">
                          <span className="block break-words">{e.name}</span>
                          <span className="block text-[11px] text-[var(--color-muted)]">
                            {opening === `entry:${e.path}`
                              ? t("opening")
                              : e.kind === "file"
                                ? `${formatSize(e.size)} · ${date(e.modified_at)}`
                                : date(e.modified_at)}
                          </span>
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
                {pages > 1 ? (
                  <nav
                    data-component="BrowsePager"
                    aria-label={t("pager.label")}
                    className="mt-3 flex flex-wrap items-center gap-3 text-sm"
                  >
                    <button
                      type="button"
                      disabled={busy || current <= 1}
                      onClick={() => setPage(current - 1)}
                      className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 disabled:opacity-40"
                    >
                      {t("pager.prev")}
                    </button>
                    <span className="text-[var(--color-muted)]">
                      {t("pager.page", { page: current, pages })} ·{" "}
                      {t("pager.range", {
                        from: (current - 1) * PAGE_SIZE + 1,
                        to: Math.min(current * PAGE_SIZE, sorted.length),
                        total: sorted.length,
                      })}
                    </span>
                    <button
                      type="button"
                      disabled={busy || current >= pages}
                      onClick={() => setPage(current + 1)}
                      className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 disabled:opacity-40"
                    >
                      {t("pager.next")}
                    </button>
                  </nav>
                ) : null}
                {truncated ? (
                  <p className="mt-2 text-xs text-[var(--color-muted)]">
                    {t("truncated", { count: entries.length })}
                  </p>
                ) : null}
                <p className="mt-2 text-xs text-[var(--color-muted)]">{t("oneLevel")}</p>
              </>
            )}
          </>
        )}
      </section>

      {threePanes ? (
        <aside
          data-component="BrowseFilePanel"
          className="min-w-0 md:col-start-2 xl:col-start-auto"
          aria-busy={action !== null}
        >
          {place && selected ? (
            renderFilePanel(place, selected, false)
          ) : place && entries.length > 0 ? (
            <p className="hidden text-sm text-[var(--color-muted)] xl:block">{t("file.select")}</p>
          ) : null}
        </aside>
      ) : place && selected ? (
        <Sheet title={selected.name} onClose={clearSelection} side component="BrowseFilePanel">
          <div aria-busy={action !== null}>{renderFilePanel(place, selected, true)}</div>
        </Sheet>
      ) : null}
      {dialog}
    </div>
  );
}

function openingSlow(show: boolean, text: string) {
  if (!show) return null;
  return (
    <div className="mb-2">
      <p role="status" className="text-xs text-[var(--color-warn-text)]">
        {text}
      </p>
      <SlowHint className="mt-1" />
    </div>
  );
}

function renderPreview(preview: Preview | null, t: ReturnType<typeof useT>, name: string) {
  if (!preview) return null;
  if (preview.state === "loading")
    return (
      <>
        <p role="status" className="inline-flex items-center gap-2 text-xs text-[var(--color-muted)]">
          <Spinner />
          {t("file.loading")}
        </p>
        <SlowHint className="mt-1" />
      </>
    );
  if (preview.state === "image")
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={preview.url} alt="" className="max-h-72 w-full rounded-lg object-contain" />;
  if (preview.state === "text")
    return (
      <Maximizable component="BrowseFilePreview" title={name} className="flex flex-col gap-1">
        {({ maximized }) => (
          <>
            <div className="flex justify-end">
              <MaximizeToggle />
            </div>
            <pre tabIndex={maximized ? 0 : undefined} aria-label={maximized ? name : undefined} className={`${maximized ? "min-h-0 flex-1" : "max-h-72"} overflow-auto whitespace-pre-wrap break-words rounded-lg border border-[var(--color-border)] p-2 text-xs`}>
              {preview.text}
            </pre>
          </>
        )}
      </Maximizable>
    );
  return (
    <p className="text-xs text-[var(--color-muted)]">
      {preview.state === "tooBig" ? t("file.tooBig") : t("file.noPreview")}
    </p>
  );
}

function fileLinks(
  place: Place,
  entry: BrowseEntry,
  localUrl: string | null,
  t: ReturnType<typeof useT>,
  source?: BrowseSource,
) {
  const cls = "rounded-lg border border-[var(--color-border)] px-3 py-2 text-center text-sm";
  const openable = previewKind(entry.name) === "pdf";
  if (place.source === "local") {
    if (!localUrl) return null;
    return (
      <>
        {openable ? (
          <a href={localUrl} target="_blank" rel="noopener noreferrer" className={cls}>
            {t("file.open")}
          </a>
        ) : null}
        <a href={localUrl} download={entry.name} className={cls}>
          {t("file.download")}
        </a>
      </>
    );
  }
  return (
    <>
      {openable ? (
        <a
          href={serverFileUrl(place.id, entry.path, false, source)}
          target="_blank"
          rel="noopener"
          className={cls}
        >
          {t("file.open")}
        </a>
      ) : null}
      <a href={serverFileUrl(place.id, entry.path, true, source)} className={cls}>
        {t("file.download")}
      </a>
    </>
  );
}
