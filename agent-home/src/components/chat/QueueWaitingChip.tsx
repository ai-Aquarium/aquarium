"use client";

import { ActionButton } from "@/components/ui/ActionButton";
import { InfoTip } from "@/components/ui/InfoTip";
import { useT } from "@/i18n/client";
import type { ChatQueuePosition } from "@/types";

/**
 * Shown directly above the chat composer when a turn is waiting for a
 * box-wide work-queue slot (`queued` SSE event). Cleared on `queue_started`
 * or `queue_cancelled`.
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
  const title =
    queued.waiting > 1
      ? t("chat.waitingTitle", { position: queued.position, waiting: queued.waiting })
      : t("chat.waitingTitleShort", { position: queued.position });

  return (
    <div
      data-component="QueueWaitingChip"
      role="status"
      aria-live="polite"
      className="mb-2 flex items-center justify-between gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-attention-bg)] px-2.5 py-2.5 text-[var(--color-text)] sm:items-start sm:gap-3 sm:px-3.5"
    >
      <div className="flex min-w-0 items-center gap-1.5 sm:items-start sm:gap-2.5">
        <span
          aria-hidden="true"
          className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-surface)] text-[11px] font-semibold text-[var(--color-warn-text)] sm:mt-0.5"
        >
          ◷
        </span>
        <div className="min-w-0">
          <div className="flex flex-nowrap items-center gap-1 text-[12px] font-medium leading-snug text-[var(--color-text)] sm:gap-1.5 sm:text-[13px]">
            <span className="truncate">{title}</span>
            <span className="shrink-0">
              <InfoTip label={t("chat.waitingInfoLabel")}>
                {t("chat.waitingInfo", { capacity: queued.capacity })}
              </InfoTip>
            </span>
          </div>
          {!compact && (
            <p className="mt-0.5 text-[12px] leading-snug text-[var(--color-muted)]">
              {t("chat.waitingBody", { capacity: queued.capacity })}
            </p>
          )}
        </div>
      </div>
      <ActionButton
        type="button"
        busy={stopping}
        busyLabel={t("chat.cancelling")}
        onAction={onCancel}
        data-appmcp-hint="Cancel this queued message"
        title={t("chat.cancel")}
        className="shrink-0 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-[12px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)] disabled:opacity-50 sm:px-2.5"
      >
        {t("chat.cancel")}
      </ActionButton>
    </div>
  );
}
