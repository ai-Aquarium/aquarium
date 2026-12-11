"use client";

import { useEffect, useState } from "react";

import { useT } from "@/i18n/client";

/**
 * Loading skeleton for `/queue`: mirrors the 4 summary cards and the
 * running/waiting lists, with a status pill and a slow-load note after 5 s.
 */
export function WorkQueueSkeleton() {
  const t = useT("queue");
  const [slow, setSlow] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), 5_000);
    return () => window.clearTimeout(timer);
  }, []);

  return (
    <div data-component="WorkQueueSkeleton" aria-busy="true" className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-2 rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1 text-[12px] font-medium text-[var(--color-muted)]">
          <span
            aria-hidden="true"
            className="h-2 w-2 animate-pulse rounded-full bg-[var(--color-accent)]"
          />
          {t("loading.pill")}
        </span>
        {slow && (
          <span className="text-[12px] text-[var(--color-muted)]">
            {t("loading.slow")}
          </span>
        )}
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <div
            key={i}
            className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
          >
            <div className="h-3 w-20 animate-pulse rounded bg-[var(--color-surface-2)]" />
            <div className="mt-3 h-7 w-24 animate-pulse rounded bg-[var(--color-surface-2)]" />
            <div className="mt-2 h-3 w-28 animate-pulse rounded bg-[var(--color-surface-2)]/70" />
          </div>
        ))}
      </div>

      <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
        <div className="h-4 w-28 animate-pulse rounded bg-[var(--color-surface-2)]" />
        <div className="mt-4 space-y-3">
          {[0, 1, 2, 3].map((i) => (
            <div
              key={i}
              className="flex items-center justify-between gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/50 p-3"
            >
              <div className="min-w-0 flex-1 space-y-2">
                <div className="h-3.5 w-2/3 animate-pulse rounded bg-[var(--color-surface-2)]" />
                <div className="h-3 w-1/3 animate-pulse rounded bg-[var(--color-surface-2)]" />
              </div>
              <div className="h-7 w-24 shrink-0 animate-pulse rounded-lg bg-[var(--color-surface-2)]" />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
