"use client";

import { durationLabel } from "@/components/projects/format";
import { useT } from "@/i18n";
import type { ProjectStepHints } from "@/types";

/** "typical ~4m": how long a step usually took before. Renders nothing without history. */
export function StepHint({
  hints,
  stepKey,
  className = "",
}: {
  hints: ProjectStepHints | undefined;
  stepKey: string | null | undefined;
  className?: string;
}) {
  const t = useT("playbook");
  const hint = stepKey ? hints?.[stepKey] : undefined;
  if (!hint) return null;
  return (
    <span
      data-component="StepHint"
      title={t("typicalDurationTitle", { samples: hint.samples })}
      className={`shrink-0 whitespace-nowrap text-xs text-[var(--color-muted)] ${className}`}
    >
      {t("typicalDuration", { duration: durationLabel(hint.median_duration_seconds) })}
    </span>
  );
}
