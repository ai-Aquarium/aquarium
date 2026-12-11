"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { fmtElapsed } from "@/components/ui/useActivityRunning";
import { useT, type Translator } from "@/i18n";
import type { ActivityItem } from "@/types";

const KNOWN_KINDS = new Set([
  "chat",
  "project",
  "project_run",
  "card",
  "cron",
  "triage",
  "sync",
  "site_sync",
]);

function kindLabel(kind: string, t: Translator): string {
  return KNOWN_KINDS.has(kind) ? t(`running.kind.${kind}`) : t("running.kind.unknown");
}

function chipTitle(item: ActivityItem, label: string): string {
  return `${label}: ${item.name}${item.profile ? ` (${item.profile})` : ""}`;
}

/**
 * Always-on RunningView bar under the top menu bar: "RUNNING N", one chip per
 * actively running item (kind label, name, optional count badge when count > 1,
 * live elapsed time), ‹ › scroll when overflowing. Hidden when nothing runs.
 * Stale reads keep the last good chips, dimmed.
 */
export function RunningView({
  items,
  now,
  stale = false,
  className = "flex",
}: {
  items: ActivityItem[];
  now: number;
  stale?: boolean;
  /** Display utility for the root, e.g. `flex` or `hidden lg:flex`. */
  className?: string;
}) {
  const t = useT("landing");
  const scroller = useRef<HTMLDivElement | null>(null);
  const [edges, setEdges] = useState({ left: false, right: false });
  const running = items.filter((i) => i.status === "running");

  const measure = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const left = el.scrollLeft > 1;
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
    setEdges((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
  }, []);

  useEffect(() => {
    measure();
    const el = scroller.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [measure, running.length]);

  const page = (dir: -1 | 1) => {
    const el = scroller.current;
    if (!el) return;
    el.scrollBy({ left: dir * Math.max(120, el.clientWidth * 0.8), behavior: "smooth" });
  };

  if (running.length === 0) return null;

  const arrow =
    "hidden sm:inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] disabled:invisible";

  return (
    <div
      data-component="RunningView"
      data-stale={stale || undefined}
      className={`h-11 items-center gap-2 border-b border-[var(--color-border)] bg-[var(--color-bg)] pl-4 pr-3 sm:gap-3 ${
        stale ? "opacity-60" : ""
      } ${className}`}
    >
      <span className="flex shrink-0 items-center gap-1.5 whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-[var(--color-muted)]">
        <span aria-hidden className="h-[7px] w-[7px] rounded-full bg-[var(--color-accent)]" />
        {t("running.label")}
        <span data-testid="running-count" className="tabular-nums text-[var(--color-fg)]">
          {running.length}
        </span>
      </span>
      <button
        type="button"
        aria-label={t("running.scrollLeft")}
        data-appmcp-hint="Scroll running work left"
        data-action="running-scroll-left"
        disabled={!edges.left}
        onClick={() => page(-1)}
        className={arrow}
      >
        <span aria-hidden>‹</span>
      </button>
      <div
        ref={scroller}
        role="list"
        aria-label={t("running.listLabel")}
        onScroll={measure}
        className="flex min-w-0 flex-1 snap-x snap-mandatory items-center gap-2 overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {running.map((item) => (
          <RunningChip key={`${item.kind}:${item.id}`} item={item} now={now} t={t} />
        ))}
      </div>
      <button
        type="button"
        aria-label={t("running.scrollRight")}
        data-appmcp-hint="Scroll running work right"
        data-action="running-scroll-right"
        disabled={!edges.right}
        onClick={() => page(1)}
        className={arrow}
      >
        <span aria-hidden>›</span>
      </button>
    </div>
  );
}

function RunningChip({ item, now, t }: { item: ActivityItem; now: number; t: Translator }) {
  const label = kindLabel(item.kind, t);
  const title = chipTitle(item, label);
  const elapsed = item.started_at !== null ? fmtElapsed(now - item.started_at * 1000) : null;
  const count = typeof item.count === "number" && item.count > 1 ? item.count : null;
  const cls =
    "inline-flex h-8 max-w-[24rem] shrink-0 snap-start items-center gap-2 whitespace-nowrap rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] pl-2.5 pr-3 text-[12.5px]";
  const body = (
    <>
      <span aria-hidden data-testid="running-dot" className="h-[7px] w-[7px] shrink-0 rounded-full bg-[var(--color-accent)]" />
      <span data-testid="running-kind" className="shrink-0 text-[var(--color-muted)]">
        {label}
      </span>
      <span data-testid="running-name" className="max-w-[14rem] truncate font-medium text-[var(--color-fg)]">
        {item.name}
      </span>
      {count !== null ? (
        <span
          data-testid="running-item-count"
          className="shrink-0 rounded-full bg-[var(--color-surface-2)] px-2 py-0.5 text-[11px] font-medium tabular-nums text-[var(--color-fg)]"
        >
          {t("running.countBadge", { count })}
        </span>
      ) : null}
      {elapsed !== null ? (
        <span data-testid="running-elapsed" className="shrink-0 tabular-nums text-[var(--color-muted)]">
          {elapsed}
        </span>
      ) : null}
    </>
  );
  return (
    <span role="listitem" className="contents">
      {item.href ? (
        <Link
          href={item.href}
          title={title}
          data-kind={item.kind}
          className={`${cls} hover:bg-[var(--color-surface-2)]`}
        >
          {body}
        </Link>
      ) : (
        <span title={title} data-kind={item.kind} className={cls}>
          {body}
        </span>
      )}
    </span>
  );
}
