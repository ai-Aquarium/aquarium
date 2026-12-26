"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

interface PaletteItem {
  id: string;
  group: "Navigate" | "Projects" | "Chats" | "Files" | "Tools";
  title: string;
  subtitle?: string;
  href: string;
}

interface MemoryMatch {
  id: string;
  text: string;
  topic?: string;
  kind?: string;
  source?: string;
}

const NAV_ITEMS: PaletteItem[] = [
  { id: "nav-home", group: "Navigate", title: "Home", subtitle: "Landing & active work", href: "/" },
  { id: "nav-projects", group: "Navigate", title: "Projects", subtitle: "Project plans, boards & outputs", href: "/projects" },
  { id: "nav-files", group: "Navigate", title: "Files", subtitle: "Arrived files, workspace & Folder Bridge", href: "/files" },
  { id: "nav-memory", group: "Navigate", title: "Memory", subtitle: "Semantic memory map & documents", href: "/memory" },
  { id: "nav-skills", group: "Navigate", title: "Skills", subtitle: "Agent skills & versions", href: "/skills" },
  { id: "nav-tools", group: "Navigate", title: "Tools & Apps", subtitle: "Local & external solutions", href: "/tools" },
  { id: "nav-queue", group: "Navigate", title: "Work Queue", subtitle: "Running & queued agent tasks", href: "/queue" },
  { id: "nav-settings", group: "Navigate", title: "Settings", subtitle: "Models, connections & hosting", href: "/settings" },
];

function extractArray<T>(data: unknown, keys: string[]): T[] {
  if (Array.isArray(data)) return data as T[];
  if (data && typeof data === "object") {
    for (const k of keys) {
      const val = (data as Record<string, unknown>)[k];
      if (Array.isArray(val)) return val as T[];
    }
  }
  return [];
}

/**
 * Global Workspace Command Palette (`Cmd+K` / `Ctrl+K`).
 * Searches Pages, Projects, Chats, Files, and Tools using existing BFF routes,
 * plus an on-demand grounded Memory lookup card.
 */
export function CommandPalette() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [remoteItems, setRemoteItems] = useState<PaletteItem[]>([]);
  const [loading, setLoading] = useState(false);

  const [memoryLoading, setMemoryLoading] = useState(false);
  const [memoryMatches, setMemoryMatches] = useState<MemoryMatch[] | null>(null);
  const [memoryError, setMemoryError] = useState<string | null>(null);

  const inputRef = useRef<HTMLInputElement | null>(null);

  const closePalette = useCallback(() => {
    setOpen(false);
    setQuery("");
    setActiveIndex(0);
    setMemoryMatches(null);
    setMemoryError(null);
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      if (!mod || e.altKey || e.key.toLowerCase() !== "k") return;
      // Cmd/Ctrl+Shift+K opens everywhere; plain Cmd/Ctrl+K yields if a page-local
      // search handler (e.g. ChatPane InSessionSearch) already consumed the event.
      if (!e.shiftKey && e.defaultPrevented) return;
      e.preventDefault();
      setOpen((prev) => {
        if (prev) {
          setQuery("");
          setActiveIndex(0);
          setMemoryMatches(null);
          setMemoryError(null);
          return false;
        }
        return true;
      });
    };
    const onCustomOpen = () => setOpen(true);
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("aquarium:open-command-palette", onCustomOpen);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("aquarium:open-command-palette", onCustomOpen);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [open]);

  // Fetch workspace items when open or query changes (debounced).
  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    const trimmed = query.trim();
    const timer = setTimeout(() => {
      setLoading(true);
      const qParam = trimmed ? `q=${encodeURIComponent(trimmed)}&` : "";
      Promise.allSettled([
        fetch(`/api/projects?${qParam}limit=6`, { signal: ctrl.signal }).then((r) =>
          r.ok ? r.json() : null,
        ),
        fetch(`/api/chat/sessions?limit=25`, { signal: ctrl.signal }).then((r) =>
          r.ok ? r.json() : null,
        ),
        fetch(`/api/files?${qParam}limit=6`, { signal: ctrl.signal }).then((r) =>
          r.ok ? r.json() : null,
        ),
        fetch(`/api/tools/apps`, { signal: ctrl.signal }).then((r) =>
          r.ok ? r.json() : null,
        ),
      ])
        .then(([projRes, chatRes, fileRes, toolRes]) => {
          if (ctrl.signal.aborted) return;
          const next: PaletteItem[] = [];
          const needle = trimmed.toLowerCase();

          if (projRes.status === "fulfilled" && projRes.value) {
            const projects = extractArray<{ slug?: string; name?: string; goal?: string }>(
              projRes.value,
              ["projects", "items"],
            );
            for (const p of projects.slice(0, 6)) {
              if (!p.slug) continue;
              next.push({
                id: `proj-${p.slug}`,
                group: "Projects",
                title: p.name || p.slug,
                subtitle: p.goal || `/projects/${p.slug}`,
                href: `/projects/${encodeURIComponent(p.slug)}`,
              });
            }
          }

          if (chatRes.status === "fulfilled" && chatRes.value) {
            const sessions = extractArray<{
              id?: string;
              session_id?: string;
              title?: string;
              preview?: string;
            }>(chatRes.value, ["sessions", "items"]);
            let count = 0;
            for (const s of sessions) {
              const sid = s.id || s.session_id;
              if (!sid) continue;
              const title = s.title || s.preview || sid;
              if (
                needle &&
                !title.toLowerCase().includes(needle) &&
                !(s.preview || "").toLowerCase().includes(needle)
              ) {
                continue;
              }
              next.push({
                id: `chat-${sid}`,
                group: "Chats",
                title: title.slice(0, 80),
                subtitle: s.preview && s.preview !== title ? s.preview.slice(0, 80) : undefined,
                href: `/chat?session=${encodeURIComponent(sid)}`,
              });
              count += 1;
              if (count >= 6) break;
            }
          }

          if (fileRes.status === "fulfilled" && fileRes.value) {
            const files = extractArray<{ id?: string; filename?: string; surface?: string }>(
              fileRes.value,
              ["files", "items"],
            );
            for (const f of files.slice(0, 6)) {
              if (!f.id || !f.filename) continue;
              next.push({
                id: `file-${f.id}`,
                group: "Files",
                title: f.filename,
                subtitle: f.surface ? `Files · ${f.surface}` : "Files",
                href: `/files?q=${encodeURIComponent(f.filename)}`,
              });
            }
          }

          if (toolRes.status === "fulfilled" && toolRes.value) {
            const apps = extractArray<{ name?: string; title?: string; description?: string }>(
              toolRes.value,
              ["apps", "tools", "items"],
            );
            let count = 0;
            for (const a of apps) {
              if (!a.name) continue;
              const label = a.title || a.name;
              if (
                needle &&
                !label.toLowerCase().includes(needle) &&
                !a.name.toLowerCase().includes(needle) &&
                !(a.description || "").toLowerCase().includes(needle)
              ) {
                continue;
              }
              next.push({
                id: `tool-${a.name}`,
                group: "Tools",
                title: label,
                subtitle: a.description?.slice(0, 80),
                href: `/tools/${encodeURIComponent(a.name)}`,
              });
              count += 1;
              if (count >= 5) break;
            }
          }

          setRemoteItems(next);
        })
        .finally(() => {
          if (!ctrl.signal.aborted) setLoading(false);
        });
    }, trimmed ? 150 : 0);

    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [open, query]);

  const items = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const nav = needle
      ? NAV_ITEMS.filter(
          (i) =>
            i.title.toLowerCase().includes(needle) ||
            (i.subtitle || "").toLowerCase().includes(needle),
        )
      : NAV_ITEMS;
    return [...remoteItems, ...nav];
  }, [query, remoteItems]);

  const goTo = useCallback(
    (href: string) => {
      closePalette();
      router.push(href);
    },
    [closePalette, router],
  );

  const runMemoryLookup = useCallback(async () => {
    const trimmed = query.trim();
    if (trimmed.length < 3 || memoryLoading) return;
    setMemoryLoading(true);
    setMemoryError(null);
    try {
      const res = await fetch(
        `/api/memory/rows?q=${encodeURIComponent(trimmed)}&limit=5`,
        { cache: "no-store" },
      );
      if (!res.ok) {
        setMemoryError(`HTTP ${res.status}`);
        setMemoryMatches([]);
        return;
      }
      const data = await res.json();
      const rows = extractArray<{
        id?: string;
        content?: string;
        text?: string;
        summary?: string;
        topic?: string;
        kind?: string;
        source?: string;
      }>(data, ["rows", "items", "memories"]);
      setMemoryMatches(
        rows.slice(0, 5).map((r, idx) => ({
          id: String(r.id || idx),
          text: String(r.content || r.text || r.summary || "").trim(),
          topic: r.topic,
          kind: r.kind,
          source: r.source,
        })),
      );
    } catch (err) {
      setMemoryError(err instanceof Error ? err.message : String(err));
      setMemoryMatches([]);
    } finally {
      setMemoryLoading(false);
    }
  }, [query, memoryLoading]);

  if (!open) return null;

  const dialog = (
    <div
      data-component="CommandPalette"
      role="dialog"
      aria-modal="true"
      aria-label="Workspace command palette"
      className="fixed inset-0 z-[70] flex items-start justify-center bg-black/50 px-3 pt-[12vh]"
      onClick={closePalette}
    >
      <div
        className="flex max-h-[75vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 border-b border-[var(--color-border)] px-4 py-3">
          <input
            ref={inputRef}
            type="search"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveIndex(0);
              setMemoryMatches(null);
              setMemoryError(null);
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                closePalette();
              } else if (e.key === "ArrowDown") {
                e.preventDefault();
                setActiveIndex((i) => (items.length ? (i + 1) % items.length : 0));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActiveIndex((i) =>
                  items.length ? (i - 1 + items.length) % items.length : 0,
                );
              } else if (e.key === "Enter" && e.shiftKey && query.trim().length >= 3) {
                e.preventDefault();
                void runMemoryLookup();
              } else if (e.key === "Enter" && items[activeIndex]) {
                e.preventDefault();
                goTo(items[activeIndex].href);
              }
            }}
            placeholder="Jump to projects, chats, files, tools — or search memory…"
            aria-label="Search workspace"
            className="min-w-0 flex-1 bg-transparent text-sm text-[var(--color-fg)] outline-none placeholder:text-[var(--color-muted)]"
          />
          {query.trim().length >= 3 ? (
            <button
              type="button"
              data-action="palette-memory-lookup"
              data-appmcp-hint="Search agent memory for current query"
              disabled={memoryLoading}
              onClick={() => void runMemoryLookup()}
              className="shrink-0 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-1 text-xs font-medium text-[var(--color-fg)] hover:border-[var(--color-accent)] disabled:opacity-50"
            >
              {memoryLoading ? "Searching…" : "Ask Memory"}
            </button>
          ) : null}
          <kbd className="hidden rounded border border-[var(--color-border)] px-1.5 py-0.5 text-[10px] text-[var(--color-muted)] sm:inline">
            Esc
          </kbd>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto p-2">
          {memoryMatches !== null ? (
            <div
              data-testid="palette-memory-results"
              className="mb-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] p-3"
            >
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-[var(--color-fg)]">
                  Grounded Memory Matches
                </span>
                <button
                  type="button"
                  onClick={() => goTo(`/memory?q=${encodeURIComponent(query.trim())}`)}
                  className="text-xs text-[var(--color-accent)] hover:underline"
                >
                  Open in Memory →
                </button>
              </div>
              {memoryError ? (
                <p className="text-xs text-[var(--color-danger)]">
                  Couldn&apos;t query memory ({memoryError}).
                </p>
              ) : memoryMatches.length === 0 ? (
                <p className="text-xs text-[var(--color-muted)]">
                  No matching memories found for &ldquo;{query.trim()}&rdquo;.
                </p>
              ) : (
                <ul className="space-y-1.5">
                  {memoryMatches.map((m) => (
                    <li
                      key={m.id}
                      className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1.5 text-xs text-[var(--color-fg)]"
                    >
                      <p className="line-clamp-2">{m.text}</p>
                      {m.topic || m.kind ? (
                        <span className="mt-1 inline-block text-[10px] text-[var(--color-muted)]">
                          {[m.topic, m.kind].filter(Boolean).join(" · ")}
                        </span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ) : null}

          {items.length === 0 ? (
            <p className="py-8 text-center text-xs text-[var(--color-muted)]">
              {loading ? "Searching workspace…" : "No matching items."}
            </p>
          ) : (
            <ul role="listbox" className="space-y-0.5">
              {items.map((item, idx) => {
                const selected = idx === activeIndex;
                return (
                  <li key={item.id} role="option" aria-selected={selected}>
                    <button
                      type="button"
                      onMouseEnter={() => setActiveIndex(idx)}
                      onClick={() => goTo(item.href)}
                      className={`flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-xs transition-colors ${
                        selected
                          ? "bg-[var(--color-accent)]/15 text-[var(--color-fg)]"
                          : "text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
                      }`}
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{item.title}</span>
                        {item.subtitle ? (
                          <span className="block truncate text-[11px] text-[var(--color-muted)]">
                            {item.subtitle}
                          </span>
                        ) : null}
                      </span>
                      <span className="shrink-0 rounded border border-[var(--color-border)] px-1.5 py-0.5 text-[10px] text-[var(--color-muted)]">
                        {item.group}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="flex items-center justify-between border-t border-[var(--color-border)] px-4 py-2 text-[11px] text-[var(--color-muted)]">
          <span>↑↓ navigate · Enter open · Shift+Enter ask memory</span>
          {loading ? <span>Updating…</span> : null}
        </div>
      </div>
    </div>
  );

  if (typeof document === "undefined") return dialog;
  return createPortal(dialog, document.body);
}
