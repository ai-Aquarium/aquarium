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
      className="mb-2 flex items-start justify-between gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-attention-bg)] px-3.5 py-2.5 text-[var(--color-text)]"
    >
      <div className="flex min-w-0 items-start gap-2.5">
        <span
          aria-hidden="true"
          className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--color-surface)] text-[11px] font-semibold text-[var(--color-warn-text)]"
        >
          ◷
        </span>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5 text-[13px] font-medium leading-snug text-[var(--color-text)]">
            <span>{title}</span>
            <InfoTip label={t("chat.waitingInfoLabel")}>
              {t("chat.waitingInfo", { capacity: queued.capacity })}
            </InfoTip>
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
        className="shrink-0 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)] disabled:opacity-50"
      >
        {t("chat.cancel")}
      </ActionButton>
    </div>
  );
}
