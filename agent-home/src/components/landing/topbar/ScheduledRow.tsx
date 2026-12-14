"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";

import { CheckIcon, ClockIcon, FolderIcon, GridIcon, PauseCircleIcon, PlayIcon } from "@/components/ui/icons";
import { Pill } from "@/components/ui/Pill";
import { Spinner } from "@/components/ui/Spinner";
import { useT } from "@/i18n";
import { post } from "@/lib/post";
import { useAction } from "@/lib/use-action";
import type { ScheduledItem } from "@/types";

import { fmtNextRun, fmtPausedSince, isPausedScheduled, scheduledHref } from "./scheduledItems";

const OPEN_KEY: Record<ScheduledItem["kind"], string> = {
  project: "scheduled.openProject",
  card: "scheduled.openCard",
  job: "scheduled.openJob",
};

const KIND_ICON: Record<ScheduledItem["kind"], typeof ClockIcon> = {
  project: FolderIcon,
  card: GridIcon,
  job: ClockIcon,
};

const KIND_TONE: Record<ScheduledItem["kind"], string> = {
  project: "text-[var(--color-accent)]",
  card: "text-[var(--color-warn-text)]",
  job: "text-[var(--color-muted)]",
};

/** The small grey count next to a heading: "Scheduled [9]". */
export function CountBadge({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex min-w-5 items-center justify-center rounded-full bg-[var(--color-surface-2)] px-1.5 text-[11px] font-medium leading-[18px] tabular-nums text-[var(--color-muted)]">
      {children}
    </span>
  );
}

/** "every 15 min · default · Leo": how often, the profile, and the owner when named. */
export function scheduledDetails(item: ScheduledItem): string[] {
  return [item.schedule, item.profile, item.owner_name].filter((d): d is string => Boolean(d));
}

/**
 * One schedule in the top bar's list: kind icon, name (an "error" tag when
 * the job's last run failed), how often · profile · owner, and the next run
 * ("in 4m · 08:52"). Paused project rows also offer inline Resume.
 */
export function ScheduledRow({
  item,
  now,
  compact = false,
  onNavigate,
  onResumed,
}: {
  item: ScheduledItem;
  now: number;
  compact?: boolean;
  onNavigate?: () => void;
  onResumed?: () => void;
}) {
  const t = useT("landing");
  const href = scheduledHref(item);
  const paused = isPausedScheduled(item);
  const Icon = paused ? PauseCircleIcon : KIND_ICON[item.kind];
  const canResumeProject = paused && item.kind === "project";
  const [resumed, setResumed] = useState(false);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const { run: runResume, pending: resuming } = useAction(async () => {
    setResumeError(null);
    const projectRef = item.project_id ?? item.id;
    const problem = await post(
      `/api/projects/${encodeURIComponent(projectRef)}/schedule/resume`,
      {},
    );
    if (problem) {
      setResumeError(problem);
      return;
    }
    setResumed(true);
    onResumed?.();
  });

  const nameClass = "min-w-0 truncate text-[13px] font-medium text-[var(--color-fg)]";
  const pausedLine = paused
    ? [fmtPausedSince(item.paused_at, t), item.paused_reason?.trim() || null].filter(Boolean).join(" · ")
    : null;

  const resumeButton = canResumeProject ? (
    <button
      type="button"
      data-action="scheduled-resume"
      data-appmcp-hint="Resumes this paused project schedule"
      disabled={resuming || resumed}
      aria-busy={resuming || undefined}
      onClick={() => void runResume()}
      className="inline-flex shrink-0 items-center gap-1.5 rounded-[var(--radius-md)] bg-[var(--color-accent)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-accent-fg)] hover:opacity-90 disabled:opacity-60"
    >
      {resuming ? (
        <>
          <Spinner />
          <span>{t("scheduled.resuming")}</span>
        </>
      ) : resumed ? (
        <>
          <CheckIcon size={12} />
          <span>{t("scheduled.resumed")}</span>
        </>
      ) : (
        <>
          <PlayIcon size={11} />
          <span>{compact ? t("scheduled.resumeSchedule") : t("scheduled.resume")}</span>
        </>
      )}
    </button>
  ) : null;

  return (
    <li
      data-component="ScheduledRow"
      data-kind={item.kind}
      data-id={item.id}
      data-state={paused ? "paused" : "active"}
      className={`flex items-start gap-2.5 border-t border-[var(--color-border)] px-3 py-2.5 first:border-t-0 hover:bg-[var(--color-surface-2)]/60 ${
        paused ? "border-[var(--color-warn-text)]/20" : ""
      }`}
    >
      <Icon
        size={14}
        className={`mt-0.5 shrink-0 ${paused ? "text-[var(--color-warn-text)]" : KIND_TONE[item.kind]}`}
      />
      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-1.5">
          {href ? (
            <Link
              href={href}
              onClick={onNavigate}
              title={t(OPEN_KEY[item.kind], { name: item.name })}
              aria-label={t(OPEN_KEY[item.kind], { name: item.name })}
              className={`${nameClass} hover:text-[var(--color-accent)]`}
            >
              {item.name}
            </Link>
          ) : (
            <span className={nameClass}>{item.name}</span>
          )}
          {paused ? (
            <Pill small tone="warning">
              {t("scheduled.pausedBadge")}
            </Pill>
          ) : null}
          {item.last_status === "error" ? (
            <Pill small tone="danger">
              {t("scheduled.statusError")}
            </Pill>
          ) : null}
        </div>
        <p className="truncate text-xs text-[var(--color-muted)]">{scheduledDetails(item).join(" · ")}</p>
        {pausedLine ? (
          <p
            data-testid="scheduled-paused-reason"
            title={pausedLine}
            className="truncate text-xs font-medium text-[var(--color-warn-text)]"
          >
            {pausedLine}
          </p>
        ) : null}
        {resumeError ? (
          <p role="alert" className="mt-1 text-xs text-[var(--color-danger)]">
            {resumeError}
          </p>
        ) : null}
        {compact && canResumeProject ? (
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {resumeButton}
            {href ? (
              <Link
                href={href}
                onClick={onNavigate}
                data-action="scheduled-open-project"
                data-appmcp-hint="Opens the paused project page"
                className="inline-flex items-center rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
              >
                {t("scheduled.openTarget", { name: item.name })}
              </Link>
            ) : null}
          </div>
        ) : null}
      </div>
      {!paused ? (
        <span
          data-testid="scheduled-next"
          className="shrink-0 text-xs font-medium tabular-nums text-[var(--color-fg)]"
        >
          {fmtNextRun(item.next_run_at, now, t)}
        </span>
      ) : !compact && resumeButton ? (
        resumeButton
      ) : !canResumeProject ? (
        <span
          data-testid="scheduled-next"
          className="shrink-0 text-xs font-medium tabular-nums text-[var(--color-warn-text)]"
        >
          {fmtPausedSince(item.paused_at, t)}
        </span>
      ) : null}
    </li>
  );
}
