"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { fmtElapsed } from "@/components/ui/useActivityRunning";
import { useT } from "@/i18n";
import {
  clearFinishedItems,
  dismissFinishedItem,
  finishedKey,
  markFinishedSeen,
  type FinishedItem,
} from "@/lib/activity/finished";
import { useAction } from "@/lib/use-action";

function isErrorOutcome(outcome: string): boolean {
  return outcome === "error" || outcome === "failed";
}

function outcomeKey(outcome: string): "done" | "error" | "failed" | "cancelled" {
  if (outcome === "error" || outcome === "failed" || outcome === "cancelled") return outcome;
  return "done";
}

function kindKey(kind: string): "chat" | "project_chat" | "project_run" | "other" {
  if (kind === "chat" || kind === "project_chat" || kind === "project_run") return kind;
  return "other";
}

/**
 * Always-on finished strip directly below RunningView (desktop and 1-line on
 * phones): chats, project chats and project runs that finished recently and
 * have not yet been viewed. Clicking a chip opens it and marks it seen; ×
 * dismisses one; "Clear all" empties the bar. Hidden when empty.
 */
export function FinishedView({
  items,
  now,
  stale = false,
  className = "flex",
}: {
  items: FinishedItem[];
  now: number;
  stale?: boolean;
  className?: string;
}) {
  const t = useT("landing");
  const scroller = useRef<HTMLDivElement | null>(null);
  const [edges, setEdges] = useState({ left: false, right: false });
  const dismiss = useAction(dismissFinishedItem);
  const clearAll = useAction(clearFinishedItems);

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
  }, [measure, items]);

  const page = (dir: -1 | 1) => {
    const el = scroller.current;
    if (!el) return;
    el.scrollBy({ left: dir * Math.max(120, el.clientWidth * 0.8), behavior: "smooth" });
  };

  if (items.length === 0) return null;

  const arrow =
    "hidden lg:inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] disabled:invisible";

  return (
    <div
      data-component="FinishedView"
      data-stale={stale || undefined}
      className={`h-11 items-center gap-2 border-b border-[var(--color-border)] bg-[var(--color-bg)] pl-4 pr-3 lg:gap-3 ${
        stale ? "opacity-60" : ""
      } ${className}`}
    >
      <span className="flex shrink-0 items-center gap-1.5 whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-[var(--color-muted)]">
        <span aria-hidden className="h-[7px] w-[7px] rounded-full bg-[var(--color-success)]" />
        {t("finished.label")}
        <span data-testid="finished-count" className="text-[var(--color-fg)]">
          {items.length}
        </span>
        <span className="hidden normal-case tracking-normal font-normal text-[var(--color-muted)] sm:inline">
          · {t("finished.notYetViewed")}
        </span>
      </span>
      <button
        type="button"
        aria-label={t("finished.scrollLeft")}
        data-action="finished-scroll-left"
        data-appmcp-hint="Scroll finished work left"
        disabled={!edges.left}
        onClick={() => page(-1)}
        className={arrow}
      >
        <span aria-hidden>‹</span>
      </button>
      <div
        ref={scroller}
        role="list"
        aria-label={t("finished.listLabel")}
        onScroll={measure}
        className="flex min-w-0 flex-1 snap-x snap-mandatory items-center gap-2 overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
      >
        {items.map((item) => (
          <FinishedChip
            key={finishedKey(item)}
            item={item}
            now={now}
            kindLabel={t(`finished.kind.${kindKey(item.kind)}`)}
            outcomeText={t(`finished.outcome.${outcomeKey(item.outcome)}`, {
              time: fmtElapsed(Math.max(0, now - item.finished_at * 1000)),
            })}
            dismissLabel={t("finished.dismiss", { name: item.name })}
            dismissPending={dismiss.pending}
            onDismiss={() => void dismiss.run(item.kind, item.id)}
          />
        ))}
      </div>
      <button
        type="button"
        aria-label={t("finished.scrollRight")}
        data-action="finished-scroll-right"
        data-appmcp-hint="Scroll finished work right"
        disabled={!edges.right}
        onClick={() => page(1)}
        className={arrow}
      >
        <span aria-hidden>›</span>
      </button>
      <button
        type="button"
        data-action="finished-clear-all"
        data-appmcp-hint="Clear all finished items"
        disabled={clearAll.pending}
        onClick={() => void clearAll.run()}
        className="shrink-0 whitespace-nowrap rounded-[var(--radius-md)] px-1.5 py-1 text-xs font-medium text-[var(--color-accent)] hover:bg-[var(--color-surface-2)] disabled:opacity-50 lg:!min-h-0"
      >
        {t("finished.clearAll")}
      </button>
    </div>
  );
}

function FinishedChip({
  item,
  kindLabel,
  outcomeText,
  dismissLabel,
  dismissPending,
  onDismiss,
}: {
  item: FinishedItem;
  now: number;
  kindLabel: string;
  outcomeText: string;
  dismissLabel: string;
  dismissPending: boolean;
  onDismiss: () => void;
}) {
  const err = isErrorOutcome(item.outcome);
  const cancelled = item.outcome === "cancelled";
  const dotCls = err
    ? "bg-[var(--color-danger)]"
    : cancelled
      ? "bg-[var(--color-muted)]"
      : "bg-[var(--color-success)]";
  const outcomeCls = err
    ? "text-[var(--color-danger)]"
    : cancelled
      ? "text-[var(--color-muted)]"
      : "text-[var(--color-success)]";
  const chipCls = `inline-flex h-8 max-w-[24rem] shrink-0 snap-start items-center whitespace-nowrap rounded-full border bg-[var(--color-surface)] text-[12.5px] ${
    err ? "border-[var(--color-danger)]" : "border-[var(--color-border)]"
  }`;
  const title = `${kindLabel}: ${item.name} — ${outcomeText}`;
  const inner = (
    <>
      <span aria-hidden data-testid="finished-dot" className={`h-[7px] w-[7px] shrink-0 rounded-full ${dotCls}`} />
      <span className="shrink-0 text-[var(--color-muted)]">{kindLabel}</span>
      <span className="max-w-[12rem] truncate font-medium text-[var(--color-fg)]">{item.name}</span>
      <span data-testid="finished-outcome" className={`shrink-0 tabular-nums ${outcomeCls}`}>
        {outcomeText}
      </span>
    </>
  );

  return (
    <div role="listitem" data-component="FinishedChip" data-outcome={item.outcome} className={chipCls}>
      {item.href ? (
        <Link
          href={item.href}
          title={title}
          data-appmcp-hint="Open finished item"
          onClick={() => void markFinishedSeen(item.kind, item.id)}
          className="inline-flex h-full min-w-0 items-center gap-1.5 rounded-l-full pl-2.5 pr-1.5 hover:bg-[var(--color-surface-2)]"
        >
          {inner}
        </Link>
      ) : (
        <span title={title} className="inline-flex h-full min-w-0 items-center gap-1.5 pl-2.5 pr-1.5">
          {inner}
        </span>
      )}
      <button
        type="button"
        aria-label={dismissLabel}
        data-action="finished-dismiss"
        data-appmcp-hint="Dismiss finished item"
        disabled={dismissPending}
        onClick={onDismiss}
        className="mr-1 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] disabled:opacity-50 lg:!min-h-0"
      >
        <span aria-hidden>×</span>
      </button>
    </div>
  );
}
