"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { useT } from "@/i18n";
import type { ScheduledItem } from "@/types";

import { fmtNextRun, scheduledHref } from "./scheduledItems";

const OPEN_KEY: Record<ScheduledItem["kind"], string> = {
  project: "scheduled.openProject",
  card: "scheduled.openCard",
  job: "scheduled.openJob",
};

/**
 * One schedule: name, next run ("in 1m · 13:00"), how often, profile and —
 * when the API names one — the owner. `actions` sits at the row's end.
 * `linked` makes the name a link to the project, card or job row.
 */
export function ScheduledRow({
  item,
  now,
  linked = true,
  onNavigate,
  actions,
  meta,
}: {
  item: ScheduledItem;
  now: number;
  linked?: boolean;
  onNavigate?: () => void;
  actions?: ReactNode;
  /** Extra detail after the profile (e.g. the job's last run). */
  meta?: ReactNode;
}) {
  const t = useT("landing");
  const href = linked ? scheduledHref(item) : null;
  const next = fmtNextRun(item.next_run_at, now, t);
  const details = [item.schedule, item.profile, item.owner_name ? t("scheduled.owner", { name: item.owner_name }) : null]
    .filter((d): d is string => Boolean(d));
  return (
    <li
      data-component="ScheduledRow"
      data-kind={item.kind}
      data-id={item.id}
      className="flex items-start gap-3 rounded-[var(--radius-md)] px-2 py-2 hover:bg-[var(--color-surface-2)]"
    >
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
          {href ? (
            <Link
              href={href}
              onClick={onNavigate}
              title={t(OPEN_KEY[item.kind], { name: item.name })}
              aria-label={t(OPEN_KEY[item.kind], { name: item.name })}
              className="min-w-0 max-w-full truncate text-sm font-medium text-[var(--color-fg)] hover:text-[var(--color-accent)]"
            >
              {item.name}
            </Link>
          ) : (
            <span className="min-w-0 max-w-full truncate text-sm font-medium text-[var(--color-fg)]">{item.name}</span>
          )}
          <span
            data-testid="scheduled-next"
            className="ml-auto shrink-0 text-xs tabular-nums text-[var(--color-fg)]"
          >
            {next}
          </span>
        </div>
        {details.length || meta ? (
          <p className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-1.5 text-xs text-[var(--color-muted)]">
            {details.map((d, i) => (
              <span key={i} className="min-w-0 truncate">
                {i > 0 ? <span aria-hidden="true">· </span> : null}
                {d}
              </span>
            ))}
            {meta}
          </p>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center">{actions}</div> : null}
    </li>
  );
}
