"use client";

import { useState } from "react";

import {
  PRIORITY_LEVELS,
  defaultPriorityForUnit,
  displayUnitTitle,
  formatDuration,
  predictPosition,
  resolveKindLabel,
} from "@/components/queue/queue-helpers";
import { ActionButton } from "@/components/ui/ActionButton";
import { Sheet } from "@/components/ui/Sheet";
import { useT } from "@/i18n/client";
import type { WorkQueueRole, WorkQueueWaitingUnit } from "@/types";

/**
 * Priority picker modal (bottom sheet on phones, centred dialog on desktop).
 * Shows all 5 priority levels, marks the person's role default, previews
 * where the item moves in the waiting list, and submits via a busy-stated button.
 */
export function PrioritySheet({
  unit,
  waiting,
  rolePriority,
  systemPriority,
  onSave,
  onClose,
}: {
  unit: WorkQueueWaitingUnit;
  waiting: readonly WorkQueueWaitingUnit[];
  rolePriority: Record<WorkQueueRole, number>;
  systemPriority: number;
  onSave: (unitId: string, priority: number) => Promise<void>;
  onClose: () => void;
}) {
  const t = useT("queue");
  const [selected, setSelected] = useState<number>(unit.priority);
  const roleDefault = defaultPriorityForUnit(unit, rolePriority, systemPriority);
  const kindLabel = resolveKindLabel(unit.kind, t);
  const roleLabel = unit.role ? t(`role.${unit.role}`) : t("role.system");
  const { text: unitTitle } = displayUnitTitle(unit, t);
  const title = unit.user
    ? t("priority.sheetTitle", { name: unit.user.name, kind: kindLabel.toLowerCase() })
    : t("priority.sheetTitleSystem");

  return (
    <Sheet
      component="PrioritySheet"
      title={title}
      onClose={onClose}
      footer={
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-[12px] text-[var(--color-muted)]">
            {unit.user
              ? t("priority.onlyThis", { name: unit.user.name, level: roleDefault })
              : t("priority.onlyThisSystem", { level: roleDefault })}
          </p>
          <ActionButton
            type="button"
            disabled={selected === unit.priority}
            busyLabel={t("waiting.updating")}
            onAction={() => onSave(unit.id, selected)}
            data-appmcp-hint={`Set priority to ${selected}`}
            title={t("priority.setButton", { level: selected })}
            className="w-full shrink-0 rounded-xl bg-[var(--color-accent)] px-4 py-2 text-[13px] font-medium text-[var(--color-accent-fg)] hover:opacity-90 disabled:opacity-45 sm:w-auto"
          >
            {t("priority.setButton", { level: selected })}
          </ActionButton>
        </div>
      }
    >
      <p className="mb-3 text-[12px] text-[var(--color-muted)]">
        {t("priority.sheetMeta", {
          title: unitTitle,
          duration: formatDuration(unit.waited_s),
          position: unit.position,
          total: waiting.length,
        })}
      </p>

      <div role="radiogroup" aria-label={t("priority.menuTitle")} className="space-y-2">
        {PRIORITY_LEVELS.map((level) => {
          const isSelected = selected === level;
          const isDefault = level === roleDefault;
          const nextPos = predictPosition(waiting, unit.id, level);
          const moves = nextPos !== unit.position;
          return (
            <button
              key={level}
              type="button"
              role="radio"
              aria-checked={isSelected}
              onClick={() => setSelected(level)}
              data-appmcp-hint={`Choose priority ${level}`}
              title={t(`priority.${level}`)}
              className={`flex w-full items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5 text-left transition ${
                isSelected
                  ? "border-[var(--color-accent)] bg-[var(--color-accent)]/10 text-[var(--color-text)]"
                  : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-text)] hover:bg-[var(--color-surface-2)]"
              }`}
            >
              <span className="flex items-center gap-2.5">
                <span
                  aria-hidden="true"
                  className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                    isSelected
                      ? "border-[var(--color-accent)] bg-[var(--color-accent)]"
                      : "border-[var(--color-border)] bg-[var(--color-surface)]"
                  }`}
                >
                  {isSelected && <span className="h-1.5 w-1.5 rounded-full bg-white" />}
                </span>
                <span className="text-[13px] font-medium">{t(`priority.${level}`)}</span>
                {isDefault && (
                  <span className="rounded-full bg-[var(--color-surface-2)] px-2 py-0.5 text-[11px] text-[var(--color-muted)]">
                    {t("priority.roleDefault", { role: roleLabel })}
                  </span>
                )}
              </span>
              {moves && (
                <span className="shrink-0 text-[12px] font-medium text-[var(--color-accent)]">
                  {t("priority.movesTo", { position: nextPos })}
                </span>
              )}
            </button>
          );
        })}
      </div>
    </Sheet>
  );
}
