"use client";

import { type ReactNode, useState } from "react";

import { FilePreviewDialog } from "@/components/files/FilePreviewDialog";
import type { FileRefTarget } from "@/components/files/FileRefOpener";
import type { ProjectArtifact } from "@/types";
import { essenceOf, inlineTypeForName, isInlineSafe } from "@/lib/http/file-headers";
import { isPreviewableFile } from "@/lib/http/file-preview";
import { newTabRel } from "@/lib/http/link-rel";

export type OpenFile = (target: FileRefTarget) => Promise<void>;

/** A file-route href asking for a download instead of inline viewing;
 * null for external links (a Google Doc, a web page). */
export function downloadHref(href: string | null | undefined): string | null {
  if (!href || !href.startsWith("/api/")) return null;
  if (/(?:^|[?&])download=1(?:&|$)/.test(href.split("?")[1] ?? "")) return href;
  return `${href}${href.includes("?") ? "&" : "?"}download=1`;
}

/** Strip ``download=1`` from an app-served ``/api/`` href so inline viewers
 * (e.g. PDF iframes) receive ``Content-Disposition: inline`` instead of an
 * attachment download. */
export function inlineHref(href: string): string {
  if (!href.startsWith("/api/")) return href;
  const qIndex = href.indexOf("?");
  if (qIndex === -1) return href;
  const params = new URLSearchParams(href.slice(qIndex + 1));
  if (params.get("download") !== "1") return href;
  params.delete("download");
  const qs = params.toString();
  return qs ? `${href.slice(0, qIndex)}?${qs}` : href.slice(0, qIndex);
}

/** Whether a tab can show a file this app serves. Every other type comes
 * back as a download (file-headers.ts), so Open would just repeat Download. */
export function opensInBrowser(
  file: Pick<ProjectArtifact, "title" | "href" | "link_ref"> &
    Partial<Pick<ProjectArtifact, "mime">>,
): boolean {
  if (!file.href?.startsWith("/api/")) return true;
  const type = essenceOf(file.mime);
  if (type && type !== "application/octet-stream") return isInlineSafe(type);
  return isInlineSafe(inlineTypeForName(file.title) ?? inlineTypeForName(file.link_ref));
}

/** Whether the shared inline FilePreviewDialog can show this app-served file. */
export function canPreviewArtifact(
  file: Pick<ProjectArtifact, "title" | "href" | "link_ref"> &
    Partial<Pick<ProjectArtifact, "mime">>,
): boolean {
  if (!file.href?.startsWith("/api/")) return false;
  return (
    isPreviewableFile(file.title, file.mime) ||
    isPreviewableFile(file.link_ref, file.mime)
  );
}

/**
 * View / Open and Download for a produced file:
 * - App-served previewable files (Markdown, CSV, JSON, text/code, images, PDF,
 *   audio/video, HTML) get an inline **View** button beside **Download**.
 * - External URLs (e.g. Google Docs) keep **Open** in a new tab.
 * - App-served binary files a browser cannot preview (e.g. `.xlsx`, `.docx`)
 *   get **Download** only.
 */
export function OpenArtifact(
  props: Parameters<typeof OpenOnly>[0] & { onDownloadFile?: OpenFile },
) {
  const { file, onDownloadFile, resolving, className } = props;
  const [viewing, setViewing] = useState(false);
  const cls =
    className ??
    "rounded-lg border border-[var(--color-border)] px-2.5 py-1 text-xs";
  const href = downloadHref(file.href);
  const previewable = canPreviewArtifact(file);

  const primary: ReactNode =
    previewable && file.href ? (
      <button
        type="button"
        data-action="view-file"
        data-appmcp-hint={`Preview ${file.title} inline in the browser`}
        aria-label={`View ${file.title}`}
        onClick={() => setViewing(true)}
        className={cls}
      >
        View
      </button>
    ) : opensInBrowser(file) ? (
      <OpenOnly {...props} />
    ) : null;

  const label = `Download ${file.title}`;
  let download: ReactNode = null;
  if (href) {
    download = (
      <a
        href={href}
        download
        aria-label={label}
        data-appmcp-hint={`Download ${file.title}`}
        className={cls}
      >
        Download
      </a>
    );
  } else if (
    !file.href &&
    file.link_kind === "file" &&
    file.link_ref &&
    onDownloadFile
  ) {
    const ref = file.link_ref;
    download = (
      <button
        type="button"
        aria-label={label}
        data-appmcp-hint={`Download ${file.title}`}
        onClick={() => void onDownloadFile({ ref, label: file.title })}
        disabled={resolving === ref}
        className={`${cls} disabled:opacity-50`}
      >
        Download
      </button>
    );
  }
  const dialog =
    viewing && file.href ? (
      <FilePreviewDialog
        title={file.title}
        url={inlineHref(file.href)}
        downloadUrl={href}
        mime={file.mime}
        onClose={() => setViewing(false)}
      />
    ) : null;

  if (!download) {
    return (
      <>
        {primary}
        {dialog}
      </>
    );
  }
  return (
    <>
      <span
        data-component="FileActions"
        className="flex shrink-0 items-center gap-1.5"
      >
        {primary}
        {download}
      </span>
      {dialog}
    </>
  );
}

/**
 * The one Open control for a produced file: a link when the file has an
 * openable URL/route, the shared file opener for a storage `file` ref, a
 * note when the file no longer exists, and a disabled button (with the
 * reason) when it cannot be reached from here.
 */
function OpenOnly({
  file,
  onOpenFile,
  resolving,
  className = "rounded-lg border border-[var(--color-border)] px-2.5 py-1 text-xs",
}: {
  file: Pick<ProjectArtifact, "title" | "href" | "link_kind" | "link_ref"> &
    Partial<Pick<ProjectArtifact, "missing" | "location" | "mime">>;
  onOpenFile?: OpenFile;
  resolving?: string | null;
  className?: string;
}) {
  const label = `Open ${file.title}`;
  if (file.href) {
    const openHref = inlineHref(file.href);
    return (
      <a
        href={openHref}
        target="_blank"
        rel={newTabRel(openHref)}
        aria-label={label}
        className={className}
      >
        Open
      </a>
    );
  }
  if (file.link_kind === "file" && file.link_ref && onOpenFile) {
    const ref = file.link_ref;
    return (
      <button
        type="button"
        aria-label={label}
        onClick={() => void onOpenFile({ ref, label: file.title })}
        disabled={resolving === ref}
        className={`${className} disabled:opacity-50`}
      >
        {resolving === ref ? "Opening…" : "Open"}
      </button>
    );
  }
  if (file.missing) {
    const fromWorkspace = file.location?.startsWith("card workspace") ?? false;
    return (
      <span
        data-testid="file-missing"
        title={
          fromWorkspace
            ? "This file lived in its card's temporary working folder, which is cleared when the card finishes."
            : "This file is no longer on the server."
        }
        className="text-xs text-[var(--color-muted)]"
      >
        {fromWorkspace
          ? "Deleted when its card finished"
          : "No longer on the server"}
      </span>
    );
  }
  return (
    <button
      type="button"
      disabled
      aria-label={label}
      title="This file isn't reachable from here"
      className={`${className} opacity-40`}
    >
      Open
    </button>
  );
}
