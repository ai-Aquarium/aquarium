"use client";

import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";

import { RichText } from "@/components/chat/RichText";
import { useT } from "@/i18n";
import { essenceOf, inlineTypeForName, isInlineSafe } from "@/lib/http/file-headers";
import {
  filePreviewKind,
  isTsvFile,
  MAX_PREVIEW_BYTES,
  parseCsvRows,
} from "@/lib/http/file-preview";
import { newTabRel } from "@/lib/http/link-rel";

export interface FilePreviewDialogProps {
  title: string;
  /** Same-origin URL that serves the file bytes (e.g. `/api/.../content`). */
  url: string;
  /** Optional explicit download URL; defaults to `url` with `download=1`. */
  downloadUrl?: string | null;
  mime?: string | null;
  /** Optional isolated HTML viewer URL (e.g. `/view/<id>`) for `.html` files. */
  htmlViewerUrl?: string | null;
  onClose: () => void;
}

type FetchState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; text: string; truncated: boolean }
  | { status: "error"; detail: string };

function defaultDownloadUrl(url: string): string {
  if (!url.startsWith("/api/")) return url;
  if (/[?&]download=1(?:&|$)/.test(url)) return url;
  return `${url}${url.includes("?") ? "&" : "?"}download=1`;
}

/**
 * Shared in-browser file viewer modal: shows Markdown (Rendered / Raw),
 * CSV/TSV (Table / Raw), JSON, plain text & code, images, PDFs, audio/video,
 * and sandboxed HTML without forcing a local download.
 */
export function FilePreviewDialog({
  title,
  url,
  downloadUrl,
  mime,
  htmlViewerUrl,
  onClose,
}: FilePreviewDialogProps) {
  const t = useT("fileViewer");
  const kind = filePreviewKind(title, mime);
  const needsTextFetch =
    kind === "markdown" ||
    kind === "csv" ||
    kind === "json" ||
    kind === "text" ||
    (kind === "html" && !htmlViewerUrl);

  const [mode, setMode] = useState<"formatted" | "raw">("formatted");
  const [maximized, setMaximized] = useState(false);
  const [fetchState, setFetchState] = useState<FetchState>(() =>
    needsTextFetch ? { status: "loading" } : { status: "idle" },
  );

  const resolvedDownload = downloadUrl ?? defaultDownloadUrl(url);
  const canOpenTab = useMemo(() => {
    if (htmlViewerUrl) return true;
    const type = essenceOf(mime);
    if (type && type !== "application/octet-stream") return isInlineSafe(type);
    return isInlineSafe(inlineTypeForName(title));
  }, [htmlViewerUrl, mime, title]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  useEffect(() => {
    if (!needsTextFetch) return;
    const ctrl = new AbortController();
    (async () => {
      try {
        const res = await fetch(url, { cache: "no-store", signal: ctrl.signal });
        if (!res.ok) {
          setFetchState({ status: "error", detail: `HTTP ${res.status}` });
          return;
        }
        const buf = await res.arrayBuffer();
        const truncated = buf.byteLength > MAX_PREVIEW_BYTES;
        const slice = truncated ? buf.slice(0, MAX_PREVIEW_BYTES) : buf;
        const text = new TextDecoder("utf-8", { fatal: false }).decode(slice);
        setFetchState({ status: "ready", text, truncated });
      } catch (err) {
        if (ctrl.signal.aborted) return;
        setFetchState({
          status: "error",
          detail: err instanceof Error ? err.message : String(err),
        });
      }
    })();
    return () => ctrl.abort();
  }, [needsTextFetch, url]);

  const formattedJson = useMemo(() => {
    if (kind !== "json" || fetchState.status !== "ready") return null;
    try {
      return JSON.stringify(JSON.parse(fetchState.text), null, 2);
    } catch {
      return fetchState.text;
    }
  }, [kind, fetchState]);

  const parsedCsv = useMemo(() => {
    if (kind !== "csv" || fetchState.status !== "ready") return null;
    return parseCsvRows(fetchState.text, isTsvFile(title, mime) ? "\t" : ",");
  }, [kind, fetchState, title, mime]);

  const hasModeToggle =
    (kind === "markdown" || kind === "csv" || (kind === "html" && !htmlViewerUrl)) &&
    fetchState.status === "ready";

  const dialog = (
    <div
      data-component="FilePreviewDialog"
      data-preview-kind={kind}
      role="dialog"
      aria-modal="true"
      aria-label={title}
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/50 p-0 sm:items-center sm:p-4"
      onClick={onClose}
    >
      <div
        className={`flex flex-col border border-[var(--color-border)] bg-[var(--color-surface)] shadow-xl ${
          maximized
            ? "h-[96vh] w-[96vw] rounded-xl"
            : "max-h-[90vh] w-full max-w-4xl rounded-t-2xl sm:rounded-2xl"
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border)] px-4 py-3">
          <h2 className="min-w-0 flex-1 truncate text-sm font-semibold text-[var(--color-fg)]" title={title}>
            {title}
          </h2>
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            {hasModeToggle ? (
              <div
                role="group"
                aria-label={t("preview.viewMode")}
                className="inline-flex overflow-hidden rounded-lg border border-[var(--color-border)]"
              >
                <button
                  type="button"
                  data-action="preview-mode-formatted"
                  data-appmcp-hint="Show formatted preview of this file"
                  aria-pressed={mode === "formatted"}
                  onClick={() => setMode("formatted")}
                  className={`px-2 py-1 ${
                    mode === "formatted"
                      ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                      : "text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
                  }`}
                >
                  {kind === "csv" ? t("preview.table") : t("preview.rendered")}
                </button>
                <button
                  type="button"
                  data-action="preview-mode-raw"
                  data-appmcp-hint="Show raw source text of this file"
                  aria-pressed={mode === "raw"}
                  onClick={() => setMode("raw")}
                  className={`px-2 py-1 ${
                    mode === "raw"
                      ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                      : "text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
                  }`}
                >
                  {t("preview.raw")}
                </button>
              </div>
            ) : null}

            {canOpenTab ? (
              <a
                href={htmlViewerUrl ?? url}
                target="_blank"
                rel={newTabRel(htmlViewerUrl ?? url)}
                data-action="preview-open-tab"
                data-appmcp-hint={`Open ${title} in a new browser tab`}
                className="rounded-lg border border-[var(--color-border)] px-2.5 py-1 text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
              >
                {t("openNewTab")}
              </a>
            ) : null}

            <a
              href={resolvedDownload}
              download={title}
              data-action="preview-download"
              data-appmcp-hint={`Download ${title}`}
              className="rounded-lg border border-[var(--color-border)] px-2.5 py-1 text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
            >
              {t("download")}
            </a>

            <button
              type="button"
              data-action="preview-maximize"
              data-appmcp-hint={maximized ? "Restore preview dialog size" : "Maximize preview dialog"}
              aria-label={maximized ? t("preview.restore") : t("preview.maximize")}
              onClick={() => setMaximized((v) => !v)}
              className="hidden rounded-lg border border-[var(--color-border)] px-2 py-1 text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] sm:inline-block"
            >
              {maximized ? t("preview.restore") : t("preview.maximize")}
            </button>

            <button
              type="button"
              data-action="preview-close"
              data-appmcp-hint="Close file preview dialog"
              aria-label={t("preview.close")}
              onClick={onClose}
              className="rounded-lg border border-[var(--color-border)] px-2 py-1 text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
            >
              ✕
            </button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-auto p-4">
          {kind === "unsupported" ? (
            <div className="flex flex-col items-center justify-center gap-3 py-10 text-center">
              <p className="text-sm text-[var(--color-muted)]">{t("preview.unsupported")}</p>
              <a
                href={resolvedDownload}
                download={title}
                data-appmcp-hint={`Download ${title}`}
                className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-xs font-medium text-[var(--color-accent-fg)]"
              >
                {t("download")}
              </a>
            </div>
          ) : kind === "image" ? (
            <div className="flex justify-center">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={url}
                alt={title}
                className="max-h-[75vh] max-w-full rounded-lg object-contain"
              />
            </div>
          ) : kind === "pdf" ? (
            <iframe
              src={url}
              title={title}
              className="h-[75vh] w-full rounded-lg border border-[var(--color-border)]"
            />
          ) : kind === "audio" ? (
            <div className="py-8">
              <audio controls src={url} className="w-full" />
            </div>
          ) : kind === "video" ? (
            <div className="flex justify-center">
              <video controls src={url} className="max-h-[75vh] max-w-full rounded-lg" />
            </div>
          ) : kind === "html" && htmlViewerUrl ? (
            <iframe
              src={htmlViewerUrl}
              title={title}
              sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
              className="h-[75vh] w-full rounded-lg border border-[var(--color-border)] bg-white"
            />
          ) : fetchState.status === "loading" ? (
            <p role="status" className="py-10 text-center text-sm text-[var(--color-muted)]">
              {t("preview.loading")}
            </p>
          ) : fetchState.status === "error" ? (
            <div className="flex flex-col items-center justify-center gap-2 py-10 text-center">
              <p className="text-sm text-[var(--color-danger-text)]">
                {t("preview.failed", { detail: fetchState.detail })}
              </p>
              <a
                href={resolvedDownload}
                download={title}
                data-appmcp-hint={`Download ${title}`}
                className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-xs"
              >
                {t("download")}
              </a>
            </div>
          ) : fetchState.status === "ready" ? (
            <div className="flex flex-col gap-3">
              {fetchState.truncated ? (
                <p
                  role="status"
                  className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2 text-xs text-[var(--color-muted)]"
                >
                  {t("preview.truncated")}
                </p>
              ) : null}

              {kind === "markdown" && mode === "formatted" ? (
                <div data-testid="file-preview-markdown" className="text-sm leading-relaxed">
                  <RichText content={fetchState.text} />
                </div>
              ) : kind === "csv" && mode === "formatted" && parsedCsv && parsedCsv.rows.length > 0 ? (
                <div data-testid="file-preview-table" className="overflow-auto rounded-lg border border-[var(--color-border)]">
                  <table className="w-full border-collapse text-left text-xs">
                    <thead className="sticky top-0 bg-[var(--color-surface-2)]">
                      <tr>
                        {parsedCsv.rows[0].map((cell, idx) => (
                          <th
                            key={idx}
                            className="border-b border-[var(--color-border)] px-2.5 py-1.5 font-semibold text-[var(--color-fg)]"
                          >
                            {cell}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {parsedCsv.rows.slice(1).map((row, rIdx) => (
                        <tr
                          key={rIdx}
                          className="border-b border-[var(--color-border)] last:border-b-0 odd:bg-[var(--color-surface)] even:bg-[var(--color-surface-2)]/40"
                        >
                          {row.map((cell, cIdx) => (
                            <td key={cIdx} className="whitespace-pre-wrap px-2.5 py-1 text-[var(--color-fg)]">
                              {cell}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {parsedCsv.truncated ? (
                    <p className="border-t border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-1.5 text-[11px] text-[var(--color-muted)]">
                      {t("preview.rowsTruncated")}
                    </p>
                  ) : null}
                </div>
              ) : kind === "html" && mode === "formatted" ? (
                <iframe
                  title={title}
                  sandbox=""
                  srcDoc={fetchState.text}
                  className="h-[75vh] w-full rounded-lg border border-[var(--color-border)] bg-white"
                />
              ) : (
                <pre
                  data-testid="file-preview-raw"
                  className="overflow-auto whitespace-pre-wrap break-words rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] p-3 font-mono text-xs leading-relaxed text-[var(--color-fg)]"
                >
                  {kind === "json" ? formattedJson : fetchState.text}
                </pre>
              )}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );

  if (typeof document === "undefined") return dialog;
  return createPortal(dialog, document.body);
}
