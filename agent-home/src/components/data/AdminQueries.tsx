"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { PanelLoading } from "@/components/ui/PanelLoading";
import { Pill, type Tone } from "@/components/ui/Pill";
import { secondaryButtonClass } from "@/components/ui/Sheet";
import { formatWhen, personName, readJson } from "@/components/sites/format";
import { useLocale, useT } from "@/i18n";
import type { AdminQuery, AdminQueryFilter, AdminQueryPage } from "@/types/data";

import { dataPath } from "./format";

const FILTERS: AdminQueryFilter[] = ["ran", "denied", "refused", "failed"];
const TONE: Record<AdminQueryFilter, Tone> = { ran: "success", denied: "warning", refused: "muted", failed: "danger" };

/** Which list filter a recorded outcome falls under (mirrors Hermes' ADMIN_QUERY_FILTERS). */
export function adminOutcome(outcome: string): AdminQueryFilter {
  if (outcome === "ok") return "ran";
  if (outcome === "refused") return "refused";
  if (outcome === "failed" || outcome === "invalid") return "failed";
  return "denied";
}

function pathFor(sourceId: string, filter: AdminQueryFilter | null, offset: number): string {
  const qs = new URLSearchParams();
  if (filter) qs.set("outcome", filter);
  if (offset) qs.set("offset", String(offset));
  const tail = qs.toString();
  return `${dataPath(sourceId, "admin-queries")}${tail ? `?${tail}` : ""}`;
}

/**
 * Aquarium data's Admin queries (Figma "Inner — Admin queries"): every
 * `site_db.admin_query` request — who asked, from which chat, the SQL and how
 * it ended. Kept apart from the query log that Improve mines; only the box
 * owner and admins are shown it, and Hermes refuses anyone else.
 */
export function AdminQueries({ sourceId, people, me }: { sourceId: string; people: Record<string, string>; me: string }) {
  const t = useT("data");
  const locale = useLocale();
  const [filter, setFilter] = useState<AdminQueryFilter | null>(null);
  const [page, setPage] = useState<AdminQueryPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const asked = useRef(0);

  const load = useCallback(
    async (offset: number) => {
      const ticket = ++asked.current;
      try {
        const next = await readJson<AdminQueryPage>(await fetch(pathFor(sourceId, filter, offset), { cache: "no-store" }));
        if (ticket !== asked.current) return;
        setPage((prev) => (offset && prev ? { ...next, queries: [...prev.queries, ...next.queries] } : next));
        setError(null);
      } catch (err) {
        if (ticket === asked.current) setError(err instanceof Error ? err.message : String(err));
      }
    },
    [sourceId, filter],
  );

  useEffect(() => {
    const timer = setTimeout(() => void load(0), 0);
    return () => clearTimeout(timer);
  }, [load]);

  const choose = (next: AdminQueryFilter | null) => {
    if (next === filter) return;
    setPage(null);
    setError(null);
    setFilter(next);
  };

  const chips: (AdminQueryFilter | null)[] = [null, ...FILTERS];
  const shown = page?.queries.length ?? 0;

  return (
    <section
      data-component="AdminQueries"
      aria-labelledby="admin-queries-title"
      className="flex flex-col gap-3 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
        <h2 id="admin-queries-title" className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
          {t("adminQueries.title")}
        </h2>
        <span className="text-xs text-[var(--color-muted)]">{t("adminQueries.only")}</span>
        <div role="group" aria-label={t("adminQueries.filterLabel")} className="flex w-full gap-1.5 overflow-x-auto sm:ml-auto sm:w-auto">
          {chips.map((f) => (
            <button
              key={f ?? "all"}
              type="button"
              aria-pressed={filter === f}
              onClick={() => choose(f)}
              className={`min-h-8 shrink-0 rounded-full border px-3 text-xs ${filter === f ? "border-[var(--color-accent)] bg-[var(--color-surface-2)] font-medium" : "border-[var(--color-border)] text-[var(--color-muted)]"}`}
            >
              {t(`adminQueries.filter.${f ?? "all"}`)}
            </button>
          ))}
        </div>
      </div>
      <p className="text-sm text-[var(--color-muted)]">{t("adminQueries.intro", { days: page?.keep_days ?? 365 })}</p>
      {error ? (
        <InlineAlert tone="danger">
          <span>{t("adminQueries.error", { error })}</span>{" "}
          <button type="button" data-appmcp-hint="Retries loading the admin queries list" className="underline" onClick={() => void load(page ? shown : 0)}>
            {t("adminQueries.retry")}
          </button>
        </InlineAlert>
      ) : null}
      {!page && !error ? <PanelLoading label={t("adminQueries.loading")} rows={3} /> : null}
      {page && shown === 0 ? (
        <p className="rounded-xl border border-dashed border-[var(--color-border)] p-4 text-sm text-[var(--color-muted)]">
          {filter ? t("adminQueries.emptyFilter") : t("adminQueries.empty")}
        </p>
      ) : null}
      {page && shown > 0 ? (
        <ul className="flex flex-col gap-2 sm:gap-0 sm:overflow-hidden sm:rounded-xl sm:border sm:border-[var(--color-border)]">
          {page.queries.map((q) => (
            <AdminQueryRow key={q.id} q={q} people={people} me={me} locale={locale} />
          ))}
        </ul>
      ) : null}
      {page && shown > 0 ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-[var(--color-muted)]">{t("adminQueries.showing", { n: shown, total: page.total })}</span>
          {shown < page.total ? (
            <ActionButton data-appmcp-hint="Loads more admin queries" className={`${secondaryButtonClass} w-full sm:ml-auto sm:w-auto`} busyLabel={t("adminQueries.moreBusy")} onAction={() => load(shown)}>
              {t("adminQueries.more")}
            </ActionButton>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

function AdminQueryRow({ q, people, me, locale }: { q: AdminQuery; people: Record<string, string>; me: string; locale: string }) {
  const t = useT("data");
  const kind = adminOutcome(q.outcome);
  const name = personName(people, q.user_id);
  const who = t("adminQueries.who", { who: q.user_id === me ? t("adminQueries.you", { who: name }) : name, role: q.role || "—" });
  const facts = [
    kind === "ran" ? t(q.truncated ? "adminQueries.capped" : "adminQueries.rows", { n: q.rows }) : null,
    kind === "ran" || kind === "failed" ? t("adminQueries.seconds", { s: (q.ms / 1000).toFixed(1) }) : null,
  ].filter(Boolean);
  const note =
    q.outcome === "refused"
      ? t("adminQueries.note.refused")
      : q.outcome === "invalid"
        ? t("adminQueries.note.invalid", { reason: q.reason })
        : kind === "failed"
          ? t("adminQueries.note.failed", { reason: q.reason })
          : kind === "denied"
            ? t("adminQueries.note.denied")
            : q.truncated
              ? t("adminQueries.note.capped")
              : null;
  return (
    <li
      data-outcome={kind}
      className="flex flex-col gap-2 rounded-xl border border-[var(--color-border)] p-3 sm:grid sm:grid-cols-[15rem_1fr_13rem] sm:gap-4 sm:rounded-none sm:border-0 sm:border-t sm:px-4 sm:first:border-t-0"
    >
      <div className="flex min-w-0 items-start justify-between gap-2 sm:block">
        <div className="min-w-0">
          <p className="text-sm font-medium">{who}</p>
          <p className="text-xs text-[var(--color-muted)]">
            {formatWhen(q.created_at, locale)}
            {q.chat_title ? ` · ${t("adminQueries.chat", { title: q.chat_title })}` : null}
            {facts.length ? <span className="sm:hidden">{` · ${facts.join(" · ")}`}</span> : null}
          </p>
          {q.chat_id ? (
            <Link data-appmcp-hint="Opens the chat this query was asked in" href={`/chat?session=${encodeURIComponent(q.chat_id)}`} className="text-xs text-[var(--color-accent)] underline-offset-2 hover:underline">
              {t("adminQueries.openChat")}
            </Link>
          ) : null}
        </div>
        <span className="shrink-0 sm:hidden">
          <Pill tone={TONE[kind]}>{t(`adminQueries.filter.${kind}`)}</Pill>
        </span>
      </div>
      <div className="flex min-w-0 flex-col gap-1.5">
        <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-[var(--color-surface-2)] p-2 font-mono text-xs">{q.sql || "—"}</pre>
        {note ? <p className="text-xs text-[var(--color-muted)]">{note}</p> : null}
      </div>
      <div className="hidden flex-col items-end gap-1 sm:flex">
        <Pill tone={TONE[kind]}>{t(`adminQueries.filter.${kind}`)}</Pill>
        {facts.length ? <span className="text-xs text-[var(--color-muted)]">{facts.join(" · ")}</span> : null}
      </div>
    </li>
  );
}
