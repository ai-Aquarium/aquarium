"use client";

import { useState } from "react";

import { FilePreviewDialog } from "@/components/files/FilePreviewDialog";
import { FileDetail } from "@/components/files/FilesView";
import { friendlyFileName } from "@/components/projects/panels/LinkRow";
import { mediaContentRef } from "@/lib/chat/media-ref";
import { isPreviewableFile } from "@/lib/http/file-preview";
import type { FileAsset } from "@/types";
import { useAction } from "@/lib/use-action";

export interface FileRefTarget {
  /** The storage object path (`<user>/<scope>/<uuid>-<name>`). */
  ref: string;
  /** Display label — defaults to the un-slugged tail of `ref`. */
  label?: string | null;
}

/**
 * Open a `file`-kind storage ref the same way everywhere: resolve the path to
 * its registry row (`/api/files/by-path`) and show the shared `FileDetail`
 * dialog; when nothing in the registry owns the path, fall back to a dialog
 * that views/downloads straight through the media content route (which still
 * enforces the caller's principal prefix server-side).
 *
 * Usage: `const { open, resolving, dialog } = useFileRefOpener();` — call
 * `open({ ref, label })` from a click handler and render `{dialog}` near the
 * end of the section. `resolving` holds the in-flight ref for spinners.
 */
export function useFileRefOpener() {
  const [detail, setDetail] = useState<FileAsset | null>(null);
  const [fallback, setFallback] = useState<FileRefTarget | null>(null);
  const [resolving, setResolving] = useState<string | null>(null);

  const open = async (target: FileRefTarget) => {
    setResolving(target.ref);
    try {
      const res = await fetch(
        `/api/files/by-path?path=${encodeURIComponent(target.ref)}`,
      );
      if (res.ok) {
        setDetail((await res.json()) as FileAsset);
      } else {
        // No registry row (registration is best-effort) — direct view/download.
        setFallback(target);
      }
    } catch {
      setFallback(target);
    } finally {
      setResolving(null);
    }
  };

  const dialog = detail ? (
    <FileDetail file={detail} onClose={() => setDetail(null)} />
  ) : fallback ? (
    <FileRefFallback target={fallback} onClose={() => setFallback(null)} />
  ) : null;

  /** Download without the dialog: through the registry row when there is
   * one, else straight from storage (the route still checks the caller). */
  const download = async (target: FileRefTarget) => {
    setResolving(target.ref);
    let url = `${mediaContentRef(target.ref)}&download=1`;
    try {
      const res = await fetch(
        `/api/files/by-path?path=${encodeURIComponent(target.ref)}`,
      );
      if (res.ok) {
        const file = (await res.json()) as FileAsset;
        url = `/api/files/${encodeURIComponent(file.id)}/content?download=1`;
      }
    } catch {
      // keep the storage route
    } finally {
      setResolving(null);
    }
    startDownload(url);
  };

  // A fast double click on a file link would fetch it twice.
  const { run: openOnce } = useAction(open);
  const { run: downloadOnce } = useAction(download);

  return { open: openOnce, download: downloadOnce, resolving, dialog };
}

function startDownload(url: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** The no-registry-record dialog: view/download via the media content route. */
function FileRefFallback({
  target,
  onClose,
}: {
  target: FileRefTarget;
  onClose: () => void;
}) {
  const [viewing, setViewing] = useState(false);
  const name = target.label ?? friendlyFileName(target.ref) ?? target.ref;
  const contentUrl = mediaContentRef(target.ref);
  const downloadUrl = `${contentUrl}&download=1`;
  const previewable = isPreviewableFile(name);
  return (
    <div
      data-component="FileFallbackDetail"
      role="dialog"
      aria-modal="true"
      aria-label={name}
      className="fixed inset-0 z-30 flex items-end justify-center bg-black/40 p-0 sm:items-center sm:p-6"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-t-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:rounded-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <h2 className="text-sm font-semibold break-all">{name}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="shrink-0 rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs"
          >
            ✕
          </button>
        </div>
        <p className="mt-2 text-xs text-[var(--color-muted)]">
          No registry record for this file — opening it straight from storage.
        </p>
        <div className="mt-4 flex flex-wrap gap-2 text-xs">
          {previewable ? (
            <button
              type="button"
              data-action="view-file"
              data-appmcp-hint={`Preview ${name} inline in the browser`}
              onClick={() => setViewing(true)}
              className="rounded-lg border border-[var(--color-accent)] px-3 py-1.5 text-[var(--color-accent)]"
            >
              View
            </button>
          ) : (
            <a
              href={contentUrl}
              target="_blank"
              rel="noopener"
              className="rounded-lg border border-[var(--color-accent)] px-3 py-1.5 text-[var(--color-accent)]"
            >
              View
            </a>
          )}
          <a
            href={downloadUrl}
            className="rounded-lg border border-[var(--color-border)] px-3 py-1.5"
          >
            Download
          </a>
        </div>
      </div>
      {viewing ? (
        <FilePreviewDialog
          title={name}
          url={contentUrl}
          downloadUrl={downloadUrl}
          onClose={() => setViewing(false)}
        />
      ) : null}
    </div>
  );
}
