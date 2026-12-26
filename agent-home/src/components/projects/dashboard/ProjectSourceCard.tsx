"use client";

import Link from "next/link";

import { QueuePositionChip } from "@/components/tools/QueuePositionChip";
import { useT } from "@/i18n/client";
import type { ProjectCloneSource } from "@/types";

import { CaptureErrorCard } from "./CaptureErrorCard";

function statusLabel(
  source: ProjectCloneSource,
  t: (key: string) => string,
): string {
  if (source.status_label) return source.status_label;
  switch (source.status) {
    case "spec_ready":
    case "analyzed":
      return t("clone.sourceCard.statusSpecReady");
    case "pending_approval":
      return t("clone.sourceCard.statusPending");
    case "capturing":
      return t("clone.sourceCard.statusCapturing");
    case "analyzing":
      return t("clone.sourceCard.statusAnalyzing");
    case "failed":
      return t("clone.sourceCard.statusFailed");
    default:
      return source.status;
  }
}

/**
 * Project Overview → Source card (Figma 274-3 desktop / 274-203 mobile).
 * Shows clone provenance, spec counts (Screens, Routes, Endpoints, Unknowns),
 * confidence pills, active step + queue chip, and capture error recovery when failed.
 */
export function ProjectSourceCard({
  source,
  fetchImpl,
}: {
  source: ProjectCloneSource;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("tools");
  const retentionDays = source.retention_days ?? 7;

  const metaParts = [
    source.captured_at ? t("clone.sourceCard.captured", { date: source.captured_at }) : null,
    source.approved_by ? t("clone.sourceCard.approvedBy", { approver: source.approved_by }) : null,
    source.origin_lock ? t("clone.sourceCard.originLock", { origin: source.origin_lock }) : null,
  ].filter(Boolean);

  return (
    <section
      data-component="ProjectSourceCard"
      data-clone-id={source.clone_id}
      aria-labelledby="project-source-heading"
      className="flex flex-col gap-3.5 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2
            id="project-source-heading"
            className="text-sm font-semibold text-[var(--color-fg)]"
          >
            {t("clone.sourceCard.title")}
          </h2>
          <span className="inline-flex items-center rounded-full border border-[var(--color-success)]/40 bg-[var(--color-success)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-success)]">
            {statusLabel(source, t)}
          </span>
        </div>
        {source.queue_position ? (
          <QueuePositionChip queue={source.queue_position} />
        ) : null}
      </div>

      <div className="flex flex-col gap-0.5">
        <p className="text-sm text-[var(--color-fg)]">
          <span className="text-[var(--color-muted)]">{t("clone.clonedFromLabel")} </span>
          <a
            href={source.source_url}
            target="_blank"
            rel="noopener noreferrer"
            data-appmcp-hint={`Open original source ${source.source_site}`}
            className="break-all font-medium text-[var(--color-accent)] hover:underline"
          >
            {source.source_url}
          </a>
        </p>
        {metaParts.length > 0 ? (
          <p className="text-xs text-[var(--color-muted)]">{metaParts.join(" · ")}</p>
        ) : null}
      </div>

      {source.capture_error ? (
        <CaptureErrorCard
          cloneId={source.clone_id}
          error={source.capture_error}
          initialAllowedOrigins={source.allowed_origins ?? (source.origin_lock ? [source.origin_lock] : [])}
          fetchImpl={fetchImpl}
        />
      ) : null}

      {source.counts ? (
        <div
          data-testid="clone-spec-counts"
          className="grid grid-cols-2 gap-2 sm:grid-cols-4"
        >
          <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 px-3 py-2">
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("clone.sourceCard.screens")}
            </p>
            <p className="mt-0.5 text-lg font-semibold text-[var(--color-fg)]">
              {source.counts.screens}
            </p>
          </div>
          <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 px-3 py-2">
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("clone.sourceCard.routes")}
            </p>
            <p className="mt-0.5 text-lg font-semibold text-[var(--color-fg)]">
              {source.counts.routes}
            </p>
          </div>
          <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 px-3 py-2">
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("clone.sourceCard.endpoints")}
            </p>
            <p className="mt-0.5 text-lg font-semibold text-[var(--color-fg)]">
              {source.counts.endpoints}
            </p>
          </div>
          <div className="rounded-xl border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-3 py-2">
            <p className="text-[11px] font-medium text-[var(--color-warn-text)]">
              {t("clone.sourceCard.unknowns")}
            </p>
            <p className="mt-0.5 text-lg font-semibold text-[var(--color-warn-text)]">
              {source.counts.unknowns}
            </p>
          </div>
        </div>
      ) : null}

      {source.confidence ? (
        <div className="flex flex-wrap gap-1.5 text-xs">
          <span className="rounded-full border border-[var(--color-success)]/35 bg-[var(--color-success)]/10 px-2.5 py-0.5 text-[var(--color-success)]">
            {t("clone.sourceCard.observed", { count: source.confidence.observed })}
          </span>
          <span className="rounded-full border border-[var(--color-accent)]/35 bg-[var(--color-accent)]/10 px-2.5 py-0.5 text-[var(--color-accent)]">
            {t("clone.sourceCard.derived", { count: source.confidence.derived })}
          </span>
          <span className="rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-0.5 text-[var(--color-muted)]">
            {t("clone.sourceCard.inferred", { count: source.confidence.inferred })}
          </span>
          <span className="rounded-full border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-2.5 py-0.5 text-[var(--color-warn-text)]">
            {t("clone.sourceCard.unknownLogic", { count: source.confidence.unknown })}
          </span>
        </div>
      ) : null}

      {source.active_step ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/50 px-3 py-2">
          <span className="text-xs font-medium text-[var(--color-fg)]">
            {t("clone.sourceCard.stepOf", {
              step: source.active_step.number,
              total: source.active_step.total,
              title: source.active_step.title,
            })}
          </span>
          {source.queue_position ? (
            <QueuePositionChip queue={source.queue_position} />
          ) : null}
        </div>
      ) : null}

      {source.workflow_steps && source.workflow_steps.length > 0 ? (
        <div className="flex flex-col gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/40 p-3">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--color-muted)]">
            {t("clone.sourceCard.workflowTitle", { count: source.workflow_steps.length })}
          </p>
          <ol className="flex flex-col gap-1.5">
            {source.workflow_steps.map((ws) => (
              <li
                key={ws.step}
                className="flex flex-wrap items-center justify-between gap-2 text-xs"
              >
                <span className="text-[var(--color-fg)]">
                  <span className="mr-1.5 font-mono text-[var(--color-muted)]">{ws.step}.</span>
                  {ws.label}
                </span>
                {ws.queue_position ? (
                  <QueuePositionChip queue={ws.queue_position} />
                ) : (
                  <span
                    className={
                      ws.status === "done"
                        ? "font-medium text-[var(--color-success)]"
                        : ws.status === "failed"
                          ? "font-medium text-[var(--color-danger)]"
                          : "text-[var(--color-muted)]"
                    }
                  >
                    {ws.status === "done"
                      ? t("clone.sourceCard.workflowDone")
                      : ws.status === "active"
                        ? t("clone.sourceCard.workflowActive")
                        : ws.status === "failed"
                          ? t("clone.sourceCard.workflowFailed")
                          : t("clone.sourceCard.workflowPending")}
                  </span>
                )}
              </li>
            ))}
          </ol>
        </div>
      ) : null}

      <p className="text-xs text-[var(--color-muted)]">
        {t("clone.sourceCard.retentionNote", { days: retentionDays })}
      </p>

      {(source.spec_href || (source.unknowns_href && source.counts && source.counts.unknowns > 0)) ? (
        <div className="flex flex-wrap items-center gap-2">
          {source.spec_href ? (
            <Link
              href={source.spec_href}
              data-action="open-clone-spec"
              data-appmcp-hint="Open CLONE_SPEC.md"
              className="inline-flex min-h-[40px] items-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3.5 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40"
            >
              {t("clone.sourceCard.openSpec")}
            </Link>
          ) : null}
          {source.unknowns_href && source.counts && source.counts.unknowns > 0 ? (
            <Link
              href={source.unknowns_href}
              data-action="review-clone-unknowns"
              data-appmcp-hint="Review clone spec unknowns"
              className="inline-flex min-h-[40px] items-center rounded-xl border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-3.5 text-xs font-medium text-[var(--color-warn-text)] hover:opacity-90"
            >
              {t("clone.sourceCard.reviewUnknowns", { count: source.counts.unknowns })}
            </Link>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
