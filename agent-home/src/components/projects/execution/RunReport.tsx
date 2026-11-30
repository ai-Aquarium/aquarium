"use client";

import { useState } from "react";

import { useT } from "@/i18n";
import type { ProjectRunReport } from "@/types";

/** A run's report, clamped to a few lines on the list and in full on the
 * run's own panel, with where it came from. */
export function RunReport({
  report,
  compact = false,
}: {
  report: ProjectRunReport | null | undefined;
  compact?: boolean;
}) {
  const t = useT("execution");
  const [open, setOpen] = useState(false);
  if (!report?.text) return null;
  if (compact) {
    return (
      <span
        data-testid="run-report-preview"
        className="mt-1 line-clamp-2 block whitespace-pre-line text-[11px] leading-snug text-[var(--color-text)]"
      >
        {report.text}
      </span>
    );
  }
  const long = report.text.length > 400;
  return (
    <div
      data-testid="run-report"
      className="mt-3 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2"
    >
      <p className="text-xs font-semibold">{t("workspace.reportHeading")}</p>
      <p
        className={`mt-1 whitespace-pre-line text-sm leading-relaxed ${
          long && !open ? "line-clamp-6" : ""
        }`}
      >
        {report.text}
      </p>
      <div className="mt-1 flex items-center gap-2 text-[11px] text-[var(--color-muted)]">
        <span className="flex-1">
          {report.source === "delivery"
            ? t("workspace.reportFromDelivery")
            : t("workspace.reportFromCard", { card: report.card_title ?? "" })}
        </span>
        {long ? (
          <button
            data-appmcp-hint="Show or hide the run's full summary"
            type="button"
            onClick={() => setOpen((v) => !v)}
            className="font-semibold text-[var(--color-accent)]"
          >
            {open ? t("workspace.reportLess") : t("workspace.reportMore")}
          </button>
        ) : null}
      </div>
    </div>
  );
}
