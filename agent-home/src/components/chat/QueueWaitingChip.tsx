"use client";

import { QueueChip } from "@/components/queue/QueueChip";
import { ActionButton } from "@/components/ui/ActionButton";
import { InfoTip } from "@/components/ui/InfoTip";
import { useT } from "@/i18n/client";
import type { ChatQueuePosition } from "@/types";

/**
 * Shown directly above the chat composer when a turn is waiting for a
 * box-wide work-queue slot (`queued` SSE event). Embeds the shared
 * `Waiting · #N in <resource> →` chip linking to `/queue#<resource>`, plus
 * cancel and explanation copy. Cleared on `queue_started` or `queue_cancelled`.
 */
export function QueueWaitingChip({
  queued,
  stopping,
  onCancel,
  compact = false,
}: {
  queued: ChatQueuePosition;
  stopping: boolean;
  onCancel: () => void | Promise<void>;
  compact?: boolean;
}) {
  const t = useT("queue");
  const resource = queued.resource?.trim() || "model";

  return (
    <div
      data-component="QueueWaitingChip"
      role="status"
      aria-live="polite"
      className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-2 text-[var(--color-text)] sm:items-start sm:gap-3 sm:px-3.5 sm:py-2.5"
    >
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <QueueChip
            position={queued.position}
            resource={resource}
            resourceLabel={queued.resource_label}
            resourceLabelKey={queued.resource_label_key}
            size={compact ? "sm" : "md"}
          />
          {!compact && (
            <span className="text-[11px] text-[var(--color-muted)]">
              {t("chip.opensQueue")}
            </span>
          )}
          <span className="shrink-0">
            <InfoTip label={t("chat.waitingInfoLabel")}>
              {t("chat.waitingInfo", { capacity: queued.capacity })}
            </InfoTip>
          </span>
        </div>
        {!compact && (
          <p className="mt-1 text-[12px] leading-snug text-[var(--color-muted)]">
            {t("chat.waitingBody", { capacity: queued.capacity })}
          </p>
        )}
      </div>
      <ActionButton
        type="button"
        busy={stopping}
        busyLabel={t("chat.cancelling")}
        onAction={onCancel}
        data-appmcp-hint="Cancel this queued message"
        title={t("chat.cancel")}
        className="shrink-0 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2 py-1 text-[12px] font-medium text-[var(--color-text)] hover:opacity-90 disabled:opacity-50 sm:px-2.5"
      >
        {t("chat.cancel")}
      </ActionButton>
    </div>
  );
}
