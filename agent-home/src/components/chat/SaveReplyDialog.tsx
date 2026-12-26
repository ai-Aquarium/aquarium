"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { ActionButton } from "@/components/ui/ActionButton";
import { useAction } from "@/lib/use-action";

interface ProjectOption {
  slug: string;
  name: string;
}

function suggestTitle(text: string): string {
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim().replace(/^#+\s*/, "").replace(/[*_`[\]]/g, "").trim();
    if (line.length >= 3) return line.slice(0, 80);
  }
  return "Agent note";
}

function suggestFilename(title: string): string {
  const base = title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  return `${base || "agent-note"}.md`;
}

export interface SaveReplyDialogProps {
  text: string;
  onClose: () => void;
}

/**
 * 1-click bridge from an assistant chat reply to durable project work:
 * either save as a Markdown project file or create a Kanban Plan Card.
 */
export function SaveReplyDialog({ text, onClose }: SaveReplyDialogProps) {
  const initialTitle = suggestTitle(text);
  const [tab, setTab] = useState<"file" | "card">("file");
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  const [loadingProjects, setLoadingProjects] = useState(true);
  const [slug, setSlug] = useState("");
  const [filename, setFilename] = useState(() => suggestFilename(initialTitle));
  const [cardTitle, setCardTitle] = useState(initialTitle);
  const [cardBody, setCardBody] = useState(text);
  const [error, setError] = useState<string | null>(null);
  const [savedSlug, setSavedSlug] = useState<string | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  useEffect(() => {
    const ctrl = new AbortController();
    fetch("/api/projects?limit=50", { signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (ctrl.signal.aborted || !data) return;
        const raw = Array.isArray(data)
          ? data
          : Array.isArray(data.projects)
            ? data.projects
            : Array.isArray(data.items)
              ? data.items
              : [];
        const list: ProjectOption[] = raw
          .filter((p: { slug?: string }) => typeof p?.slug === "string" && p.slug)
          .map((p: { slug: string; name?: string }) => ({
            slug: p.slug,
            name: p.name || p.slug,
          }));
        setProjects(list);
        if (list.length > 0) setSlug((cur) => cur || list[0].slug);
      })
      .catch(() => {})
      .finally(() => {
        if (!ctrl.signal.aborted) setLoadingProjects(false);
      });
    return () => ctrl.abort();
  }, []);

  const saveAction = useAction(async () => {
    if (!slug) return;
    setError(null);
    try {
      if (tab === "file") {
        const cleanName = filename.trim() || "agent-note.md";
        const form = new FormData();
        const blob = new Blob([text], { type: "text/markdown; charset=utf-8" });
        form.append("file", blob, cleanName);
        form.append("kind", "file");
        const res = await fetch(`/api/projects/${encodeURIComponent(slug)}/files/upload`, {
          method: "POST",
          body: form,
        });
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          setError(body?.detail || `HTTP ${res.status}`);
          return;
        }
        setSavedSlug(slug);
      } else {
        const title = cardTitle.trim();
        if (!title) {
          setError("A card title is required.");
          return;
        }
        const res = await fetch(`/api/projects/${encodeURIComponent(slug)}/cards`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ title, body: cardBody }),
        });
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          setError(body?.detail || `HTTP ${res.status}`);
          return;
        }
        setSavedSlug(slug);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  });

  const dialog = (
    <div
      data-component="SaveReplyDialog"
      role="dialog"
      aria-modal="true"
      aria-label="Save reply to project"
      className="fixed inset-0 z-[75] flex items-center justify-center bg-black/50 p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-[var(--color-fg)]">Save reply to project</h2>
          <button
            type="button"
            aria-label="Close"
            data-appmcp-hint="Close save reply dialog"
            onClick={onClose}
            className="rounded-lg border border-[var(--color-border)] px-2 py-0.5 text-xs text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
          >
            ✕
          </button>
        </div>

        {savedSlug ? (
          <div data-testid="save-reply-success" className="space-y-3 py-2 text-xs">
            <p className="text-[var(--color-fg)]">
              {tab === "file"
                ? `Saved "${filename}" to project.`
                : `Created card "${cardTitle}" in project triage.`}
            </p>
            <div className="flex items-center justify-end gap-2">
              <Link
                href={`/projects/${encodeURIComponent(savedSlug)}`}
                onClick={onClose}
                className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 font-medium text-[var(--color-accent-fg)]"
              >
                Open project →
              </Link>
              <button
                type="button"
                data-appmcp-hint="Dismiss save reply confirmation"
                onClick={onClose}
                className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-[var(--color-fg)]"
              >
                Done
              </button>
            </div>
          </div>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void saveAction.run();
            }}
            className="space-y-3 text-xs"
          >
            <div
              role="tablist"
              className="inline-flex overflow-hidden rounded-lg border border-[var(--color-border)]"
            >
              <button
                type="button"
                role="tab"
                aria-selected={tab === "file"}
                onClick={() => {
                  setTab("file");
                  setError(null);
                }}
                className={`px-3 py-1.5 font-medium ${
                  tab === "file"
                    ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                    : "text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
                }`}
              >
                Project File (.md)
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === "card"}
                onClick={() => {
                  setTab("card");
                  setError(null);
                }}
                className={`px-3 py-1.5 font-medium ${
                  tab === "card"
                    ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                    : "text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
                }`}
              >
                Plan Card
              </button>
            </div>

            <div>
              <label htmlFor="save-reply-project" className="mb-1 block font-medium text-[var(--color-muted)]">
                Project
              </label>
              {loadingProjects ? (
                <p className="text-[var(--color-muted)]">Loading projects…</p>
              ) : projects.length === 0 ? (
                <p className="text-[var(--color-muted)]">No projects available yet.</p>
              ) : (
                <select
                  id="save-reply-project"
                  value={slug}
                  onChange={(e) => setSlug(e.target.value)}
                  className="w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-1.5 text-[var(--color-fg)]"
                >
                  {projects.map((p) => (
                    <option key={p.slug} value={p.slug}>
                      {p.name}
                    </option>
                  ))}
                </select>
              )}
            </div>

            {tab === "file" ? (
              <div>
                <label htmlFor="save-reply-filename" className="mb-1 block font-medium text-[var(--color-muted)]">
                  Filename
                </label>
                <input
                  id="save-reply-filename"
                  type="text"
                  data-appmcp-hint="Filename for saved markdown file"
                  value={filename}
                  onChange={(e) => setFilename(e.target.value)}
                  className="w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-1.5 font-mono text-[var(--color-fg)]"
                />
              </div>
            ) : (
              <>
                <div>
                  <label htmlFor="save-reply-card-title" className="mb-1 block font-medium text-[var(--color-muted)]">
                    Card title
                  </label>
                  <input
                    id="save-reply-card-title"
                    type="text"
                    data-appmcp-hint="Title for new project card"
                    value={cardTitle}
                    onChange={(e) => setCardTitle(e.target.value)}
                    className="w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-1.5 text-[var(--color-fg)]"
                  />
                </div>
                <div>
                  <label htmlFor="save-reply-card-body" className="mb-1 block font-medium text-[var(--color-muted)]">
                    Details
                  </label>
                  <textarea
                    id="save-reply-card-body"
                    rows={5}
                    data-appmcp-hint="Details for new project card"
                    value={cardBody}
                    onChange={(e) => setCardBody(e.target.value)}
                    className="w-full resize-y rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] p-2 font-mono text-[var(--color-fg)]"
                  />
                </div>
              </>
            )}

            {error ? (
              <p role="alert" className="text-[var(--color-danger)]">
                {error}
              </p>
            ) : null}

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                data-appmcp-hint="Cancel saving reply to project"
                onClick={onClose}
                className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-[var(--color-fg)]"
              >
                Cancel
              </button>
              <ActionButton
                type="submit"
                busy={saveAction.pending}
                busyLabel="Saving…"
                disabled={!slug}
                data-appmcp-hint="Save reply to selected project"
                className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
              >
                {tab === "file" ? "Save file" : "Create card"}
              </ActionButton>
            </div>
          </form>
        )}
      </div>
    </div>
  );

  if (typeof document === "undefined") return dialog;
  return createPortal(dialog, document.body);
}
