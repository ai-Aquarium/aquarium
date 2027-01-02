"use client";

/**
 * The `/recordings` library: a date-grouped list of captures — widget
 * recordings, imports, and folder-pipeline drops — with search, Today/★
 * chips, source and language selects, and offset paging via "Load more".
 * Filter changes refetch through the BFF (`lib/recordings/client`).
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { InlineAlert } from "@/components/ui/InlineAlert";
import { useT } from "@/i18n";
import { listRecordings, importRecording } from "@/lib/recordings/client";
import {
  emotionEmoji,
  formatDuration,
  langLabel,
  recordingTitle,
  sourceGlyph,
} from "@/lib/recordings/display";
import {
  RECORDING_SOURCES,
  type RecordingSource,
  type RecordingSummary,
  type RecordingsListResponse,
  type RecordingsQuery,
} from "@/lib/recordings/types";

export interface RecordingsFilters {
  q: string;
  from: string;
  to: string;
  lang: string;
  source: string;
  starred: boolean;
}

const PAGE_SIZE = 50;
const LANGS = ["en", "zh", "yue", "ja", "ko"];

function todayIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function filtersToQuery(f: RecordingsFilters, offset: number): RecordingsQuery {
  return {
    q: f.q || undefined,
    from: f.from || undefined,
    to: f.to || undefined,
    lang: f.lang || undefined,
    source: (f.source || undefined) as RecordingSource | undefined,
    starred: f.starred || undefined,
    limit: PAGE_SIZE,
    offset,
  };
}

/** Day bucket label for a group header — Today / Yesterday / the date. */
function dayLabel(iso: string, today: string, yesterday: string): string {
  const day = iso.slice(0, 10);
  if (day === today) return "__today__";
  if (day === yesterday) return "__yesterday__";
  return day;
}

function groupByDay(items: RecordingSummary[]): [string, RecordingSummary[]][] {
  const now = new Date();
  const today = now.toISOString().slice(0, 10);
  const yesterday = new Date(now.getTime() - 86400000).toISOString().slice(0, 10);
  const groups: [string, RecordingSummary[]][] = [];
  for (const item of items) {
    const label = dayLabel(item.started_at, today, yesterday);
    const last = groups.at(-1);
    if (last && last[0] === label) last[1].push(item);
    else groups.push([label, [item]]);
  }
  return groups;
}

function Row({ item }: { item: RecordingSummary }) {
  const t = useT("recordings");
  const started = new Date(item.started_at);
  const when = started.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const emotions = [...new Set(item.emotions.map(emotionEmoji).filter(Boolean))];
  return (
    <li>
      <Link
        href={`/recordings/${encodeURIComponent(item.id)}`}
        data-component="RecordingRow"
        data-appmcp-hint="Open this recording"
        className="flex items-start gap-3 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3 transition-colors hover:border-[var(--color-accent)]"
      >
        <span aria-hidden className="mt-0.5 text-lg leading-6">
          {sourceGlyph(item.source)}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate text-sm font-medium text-[var(--color-fg)]">
              {recordingTitle(item.title, item.started_at)}
            </span>
            {item.starred ? <span aria-hidden>⭐</span> : null}
            {item.lang ? (
              <span className="shrink-0 rounded-full border border-[var(--color-border)] px-1.5 py-0.5 text-[10px] font-semibold uppercase text-[var(--color-muted)]">
                {langLabel(item.lang)}
              </span>
            ) : null}
          </span>
          <span className="mt-0.5 flex items-center gap-1.5 text-xs text-[var(--color-muted)]">
            <span>{when}</span>
            <span aria-hidden>·</span>
            <span>{formatDuration(item.duration_s)}</span>
            {item.status !== "ready" ? (
              <>
                <span aria-hidden>·</span>
                <span>{t(`status.${item.status}`)}</span>
              </>
            ) : null}
            {emotions.length ? <span aria-hidden>{emotions.join("")}</span> : null}
          </span>
        </span>
      </Link>
    </li>
  );
}

export function RecordingsList({
  initial,
  filters: initialFilters,
}: {
  initial: RecordingsListResponse;
  filters: RecordingsFilters;
}) {
  const t = useT("recordings");
  const router = useRouter();
  const [filters, setFilters] = useState<RecordingsFilters>(initialFilters);
  const [items, setItems] = useState<RecordingSummary[]>(initial.recordings);
  const [total, setTotal] = useState(initial.total);
  const [loading, setLoading] = useState(false);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const debounceRef = useRef<number | null>(null);

  const refresh = async (f: RecordingsFilters, offset = 0, append = false) => {
    setLoading(true);
    setError(null);
    try {
      const res = await listRecordings(filtersToQuery(f, offset));
      setTotal(res.total);
      setItems((prev) => (append ? [...prev, ...res.recordings] : res.recordings));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("loadFailed"));
    } finally {
      setLoading(false);
    }
  };

  // Debounce the search box; other filters apply on tap.
  useEffect(() => {
    return () => {
      if (debounceRef.current) window.clearTimeout(debounceRef.current);
    };
  }, []);

  const apply = (next: RecordingsFilters) => {
    setFilters(next);
    void refresh(next);
    // Keep the URL shareable — the filter, never the scroll position.
    const qs = new URLSearchParams();
    if (next.q) qs.set("q", next.q);
    if (next.from) qs.set("from", next.from);
    if (next.to) qs.set("to", next.to);
    if (next.lang) qs.set("lang", next.lang);
    if (next.source) qs.set("source", next.source);
    if (next.starred) qs.set("starred", "1");
    const url = qs.toString() ? `/recordings?${qs}` : "/recordings";
    router.replace(url, { scroll: false });
  };

  const onSearch = (q: string) => {
    setFilters((prev) => ({ ...prev, q }));
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    debounceRef.current = window.setTimeout(
      () => apply({ ...filters, q }),
      350,
    );
  };

  const chip = (active: boolean) =>
    `rounded-full border px-3 py-1.5 text-xs font-medium transition-colors${
      active
        ? " border-[var(--color-accent)] bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
        : " border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)] hover:text-[var(--color-fg)]"
    }`;

  const isToday = filters.from === todayIso() && !filters.to;
  const hasFilters =
    !!filters.q || !!filters.from || !!filters.to || !!filters.lang || !!filters.source || filters.starred;

  const onImportFile = async (file: File | undefined) => {
    if (!file || importing) return;
    setImporting(true);
    setError(null);
    try {
      const res = await importRecording(file);
      router.push(`/recordings/${encodeURIComponent(res.id)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("importFailed"));
    } finally {
      setImporting(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  return (
    <div data-component="RecordingsList" className="space-y-3">
      <div className="flex items-center gap-2">
        <input
          type="search"
          value={filters.q}
          onChange={(e) => onSearch(e.target.value)}
          placeholder={t("searchPlaceholder")}
          aria-label={t("searchPlaceholder")}
          data-appmcp-hint="Search recordings"
          className="min-w-0 flex-1 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm text-[var(--color-fg)] placeholder:text-[var(--color-muted)]"
        />
        <input
          ref={fileRef}
          type="file"
          data-appmcp-hint="Choose an audio file to import"
          accept="audio/*,.m4a,.mp3,.wav,.webm,.mp4,.ogg"
          className="hidden"
          onChange={(e) => void onImportFile(e.target.files?.[0])}
        />
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          data-appmcp-hint="Import an audio file"
          disabled={importing}
          className="shrink-0 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-xs font-medium text-[var(--color-fg)] transition-colors hover:border-[var(--color-accent)] disabled:opacity-50"
        >
          {importing ? t("importing") : t("import")}
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className={chip(!isToday && !filters.starred)}
          data-appmcp-hint="Show all recordings"
          onClick={() => apply({ ...filters, from: "", to: "", starred: false })}
        >
          {t("filterAll")}
        </button>
        <button
          type="button"
          className={chip(isToday)}
          data-appmcp-hint="Show today's recordings"
          onClick={() => apply({ ...filters, from: todayIso(), to: "", starred: false })}
        >
          {t("filterToday")}
        </button>
        <button
          type="button"
          className={chip(filters.starred)}
          data-appmcp-hint="Show starred recordings"
          onClick={() => apply({ ...filters, starred: !filters.starred })}
        >
          ★ {t("filterStarred")}
        </button>
        <select
          value={filters.source}
          data-appmcp-hint="Filter recordings by source"
          onChange={(e) => apply({ ...filters, source: e.target.value })}
          aria-label={t("sourceFilter")}
          className="rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1.5 text-xs text-[var(--color-fg)]"
        >
          <option value="">{t("sourceAll")}</option>
          {RECORDING_SOURCES.map((s) => (
            <option key={s} value={s}>
              {t(`source.${s}`)}
            </option>
          ))}
        </select>
        <select
          value={filters.lang}
          data-appmcp-hint="Filter recordings by language"
          onChange={(e) => apply({ ...filters, lang: e.target.value })}
          aria-label={t("langFilter")}
          className="rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1.5 text-xs text-[var(--color-fg)]"
        >
          <option value="">{t("langAll")}</option>
          {LANGS.map((l) => (
            <option key={l} value={l}>
              {l.toUpperCase()}
            </option>
          ))}
        </select>
      </div>

      {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}

      {items.length === 0 && !loading ? (
        <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-6 text-center">
          <p className="text-sm font-medium text-[var(--color-fg)]">
            {hasFilters ? t("filteredEmptyTitle") : t("emptyTitle")}
          </p>
          <p className="mt-1 text-xs text-[var(--color-muted)]">
            {hasFilters ? t("filteredEmpty") : t("empty")}
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          {groupByDay(items).map(([label, group]) => (
            <section key={label}>
              <h2 className="mb-2 px-1 text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
                {label === "__today__"
                  ? t("today")
                  : label === "__yesterday__"
                    ? t("yesterday")
                    : new Date(`${label}T00:00:00`).toLocaleDateString([], {
                        year: "numeric",
                        month: "short",
                        day: "numeric",
                      })}
              </h2>
              <ul className="space-y-2">
                {group.map((item) => (
                  <Row key={item.id} item={item} />
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}

      {loading ? (
        <p className="py-2 text-center text-xs text-[var(--color-muted)]">{t("loading")}</p>
      ) : null}
      {items.length < total && !loading ? (
        <button
          type="button"
          data-appmcp-hint="Load more recordings"
          onClick={() => void refresh(filters, items.length, true)}
          className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] py-2.5 text-sm font-medium text-[var(--color-fg)] transition-colors hover:border-[var(--color-accent)]"
        >
          {t("loadMore")}
        </button>
      ) : null}
    </div>
  );
}
