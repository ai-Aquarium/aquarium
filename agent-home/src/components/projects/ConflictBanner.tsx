"use client";

import { ActionButton } from "@/components/projects/ActionButton";

export function isLockConflict(action: {
  status: number | null;
  error: string | null;
}): boolean {
  return (
    action.status === 409 &&
    Boolean(action.error && /updated concurrently|conflict/i.test(action.error))
  );
}

/**
 * Inline banner shown when a PATCH fails with HTTP 409 due to a concurrent
 * optimistic-locking (`lock_version`) conflict, offering a one-click Reload
 * so the user never silently overwrites or loses edits.
 */
export function ConflictBanner({
  message,
  busy = false,
  onReload,
}: {
  message: string;
  busy?: boolean;
  onReload: () => void;
}) {
  return (
    <div
      data-component="ConflictBanner"
      role="alert"
      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--color-warn)] bg-[var(--color-attention-bg)] px-3 py-2 text-xs text-[var(--color-warn-text)]"
    >
      <span className="min-w-0 flex-1">{message}</span>
      <ActionButton
        busy={busy}
        disabled={busy}
        pendingLabel="Reloading…"
        onClick={onReload}
        title="Reload the latest version from the server"
        data-appmcp-hint="Reload the latest saved version after a concurrent edit conflict"
        className="rounded-lg border border-[var(--color-warn)] bg-[var(--color-surface)] px-2.5 py-1 text-xs font-medium text-[var(--color-text)] disabled:opacity-50"
      >
        Reload latest
      </ActionButton>
    </div>
  );
}
