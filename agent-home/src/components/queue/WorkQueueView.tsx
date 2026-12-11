"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { PrioritySheet } from "@/components/queue/PrioritySheet";
import { WorkQueueSkeleton } from "@/components/queue/WorkQueueSkeleton";
import {
  AGING_OPTIONS,
  PRIORITY_LEVELS,
  WORK_QUEUE_ROLES,
  formatDuration,
  kindBadgeClass,
  priorityBadgeClass,
  unitHref,
  waitedMinutes,
} from "@/components/queue/queue-helpers";
import { ActionButton } from "@/components/ui/ActionButton";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useT } from "@/i18n/client";
import type {
  WorkQueueRole,
  WorkQueueRunningUnit,
  WorkQueueSettings,
  WorkQueueSnapshot,
  WorkQueueWaitingUnit,
} from "@/types";

const POLL_INTERVAL_MS = 5_000;

type PhoneTab = "waiting" | "running" | "defaults";

function sameRolePriority(
  a: Record<WorkQueueRole, number>,
  b: Record<WorkQueueRole, number>,
): boolean {
  return WORK_QUEUE_ROLES.every((r) => a[r] === b[r]);
}

function readErrorMessage(body: unknown, fallback: string): { code: string; detail: string } {
  if (body && typeof body === "object" && !Array.isArray(body)) {
    const rec = body as Record<string, unknown>;
    const code = typeof rec.error === "string" ? rec.error : "api_error";
    const detail =
      typeof rec.detail === "string" && rec.detail.trim() !== "" ? rec.detail : fallback;
    return { code, detail };
  }
  return { code: "api_error", detail: fallback };
}

/**
 * Owner/admin Work queue dashboard (`/queue`):
 * - Summary strip (Running now, Waiting, Longest wait, Runs at once stepper)
 * - Running now list (never paused)
 * - Waiting list (priority 1..5 with aging badge, change-priority sheet, cancel confirm)
 * - Priority by role & aging interval card
 * - Polls every 5 s while visible, keeps last good list on error, responsive at 390/768/1440.
 */
export function WorkQueueView({
  initialSnapshot,
  initialError,
}: {
  initialSnapshot: WorkQueueSnapshot | null;
  initialError: string | null;
}) {
  const t = useT("queue");
  const [snapshot, setSnapshot] = useState<WorkQueueSnapshot | null>(initialSnapshot);
  const snapshotRef = useRef<WorkQueueSnapshot | null>(initialSnapshot);
  const [error, setError] = useState<string | null>(initialError);
  const [showErrorDetails, setShowErrorDetails] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<number>(() => Date.now());
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  // Phone tab state
  const [phoneTab, setPhoneTab] = useState<PhoneTab>("waiting");

  // Capacity stepper draft
  const [capacityDraft, setCapacityDraft] = useState<number>(initialSnapshot?.capacity ?? 4);
  const capacityDirty = snapshot !== null && capacityDraft !== snapshot.capacity;
  const capacityDirtyRef = useRef(capacityDirty);

  // Role defaults draft
  const [roleDraft, setRoleDraft] = useState<Record<WorkQueueRole, number>>(
    initialSnapshot?.role_priority ?? { owner: 1, admin: 2, member: 3, viewer: 4 },
  );
  const [systemDraft, setSystemDraft] = useState<number>(initialSnapshot?.system_priority ?? 5);
  const [agingDraft, setAgingDraft] = useState<number>(initialSnapshot?.aging_minutes ?? 5);
  const defaultsDirty =
    snapshot !== null &&
    (!sameRolePriority(roleDraft, snapshot.role_priority) ||
      systemDraft !== snapshot.system_priority ||
      agingDraft !== snapshot.aging_minutes);

  useEffect(() => {
    snapshotRef.current = snapshot;
  }, [snapshot]);

  useEffect(() => {
    capacityDirtyRef.current = capacityDirty;
  }, [capacityDirty]);

  // Modals & per-row busy tracking
  const [priorityTarget, setPriorityTarget] = useState<WorkQueueWaitingUnit | null>(null);
  const [cancelTarget, setCancelTarget] = useState<WorkQueueWaitingUnit | null>(null);
  const [busyUnits, setBusyUnits] = useState<ReadonlySet<string>>(() => new Set());

  const applySnapshot = useCallback((next: WorkQueueSnapshot) => {
    const prevSnap = snapshotRef.current;
    snapshotRef.current = next;
    setSnapshot(next);
    setError(null);
    setLastUpdatedAt(Date.now());
    if (!capacityDirtyRef.current) setCapacityDraft(next.capacity);
    if (!prevSnap) {
      setRoleDraft(next.role_priority);
      setSystemDraft(next.system_priority);
      setAgingDraft(next.aging_minutes);
    } else {
      setRoleDraft((cur) => {
        const merged = { ...cur };
        for (const role of WORK_QUEUE_ROLES) {
          if (cur[role] === prevSnap.role_priority[role]) {
            merged[role] = next.role_priority[role];
          }
        }
        return merged;
      });
      setSystemDraft((cur) =>
        cur === prevSnap.system_priority ? next.system_priority : cur,
      );
      setAgingDraft((cur) =>
        cur === prevSnap.aging_minutes ? next.aging_minutes : cur,
      );
    }
  }, []);

  const refresh = useCallback(async () => {
    try {
      const res = await fetch("/api/work-queue", { cache: "no-store" });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        const { detail } = readErrorMessage(body, `HTTP ${res.status}`);
        setError(detail);
        return;
      }
      const data = (await res.json()) as WorkQueueSnapshot;
      applySnapshot(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Network error");
    }
  }, [applySnapshot]);

  // Poll every 5 s while the tab is visible; refresh immediately on returning to visible.
  useEffect(() => {
    let timer: number | null = null;

    const start = () => {
      if (timer !== null) return;
      timer = window.setInterval(() => {
        if (document.visibilityState === "visible") {
          void refresh();
        }
      }, POLL_INTERVAL_MS);
    };

    const stop = () => {
      if (timer !== null) {
        window.clearInterval(timer);
        timer = null;
      }
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        void refresh();
        start();
      } else {
        stop();
      }
    };

    if (document.visibilityState === "visible") {
      start();
    }
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [refresh]);

  // Tick the "Updated N s ago" clock while mounted.
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1_000);
    return () => window.clearInterval(id);
  }, []);

  const withUnitBusy = async (unitId: string, fn: () => Promise<void>) => {
    setBusyUnits((prev) => new Set(prev).add(unitId));
    try {
      await fn();
    } finally {
      setBusyUnits((prev) => {
        const next = new Set(prev);
        next.delete(unitId);
        return next;
      });
    }
  };

  const handleSaveCapacity = async () => {
    setNotice(null);
    const res = await fetch("/api/work-queue/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ max_running: capacityDraft }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      const { detail } = readErrorMessage(body, `HTTP ${res.status}`);
      setError(detail);
      return;
    }
    const updated = (await res.json()) as WorkQueueSettings;
    setCapacityDraft(updated.capacity);
    setNotice(t("summary.saved"));
    await refresh();
  };

  const handleSaveDefaults = async () => {
    if (!snapshot) return;
    const changedRoles: Partial<Record<WorkQueueRole, number>> = {};
    for (const role of WORK_QUEUE_ROLES) {
      if (roleDraft[role] !== snapshot.role_priority[role]) {
        changedRoles[role] = roleDraft[role];
      }
    }
    const patch: Record<string, unknown> = {};
    if (Object.keys(changedRoles).length > 0) patch.role_priority = changedRoles;
    if (systemDraft !== snapshot.system_priority) patch.system_priority = systemDraft;
    if (agingDraft !== snapshot.aging_minutes) patch.aging_minutes = agingDraft;
    if (Object.keys(patch).length === 0) return;

    setNotice(null);
    const res = await fetch("/api/work-queue/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      const { detail } = readErrorMessage(body, `HTTP ${res.status}`);
      setError(detail);
      return;
    }
    const updated = (await res.json()) as WorkQueueSettings;
    setRoleDraft(updated.role_priority);
    setSystemDraft(updated.system_priority);
    setAgingDraft(updated.aging_minutes);
    setNotice(t("defaults.saved"));
    await refresh();
  };

  const handleResetDefaults = () => {
    if (!snapshot) return;
    setRoleDraft(snapshot.role_priority);
    setSystemDraft(snapshot.system_priority);
    setAgingDraft(snapshot.aging_minutes);
  };

  const handleSetPriority = async (unitId: string, priority: number) => {
    setNotice(null);
    await withUnitBusy(unitId, async () => {
      const res = await fetch(`/api/work-queue/${encodeURIComponent(unitId)}/priority`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ priority }),
      });
      if (res.status === 409) {
        setPriorityTarget(null);
        setNotice(t("cancel.alreadyStarted"));
        await refresh();
        return;
      }
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        const { detail } = readErrorMessage(body, `HTTP ${res.status}`);
        setError(detail);
        return;
      }
      setPriorityTarget(null);
      await refresh();
    });
  };

  const handleConfirmCancel = async () => {
    if (!cancelTarget) return;
    const unit = cancelTarget;
    setNotice(null);
    await withUnitBusy(unit.id, async () => {
      const res = await fetch(`/api/work-queue/${encodeURIComponent(unit.id)}/cancel`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (res.status === 409) {
        setCancelTarget(null);
        setNotice(t("cancel.alreadyStarted"));
        await refresh();
        return;
      }
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        const { detail } = readErrorMessage(body, `HTTP ${res.status}`);
        setError(detail);
        return;
      }
      setCancelTarget(null);
      await refresh();
    });
  };

  // Initial loading state (client-only mount with neither snapshot nor error)
  if (snapshot === null && error === null) {
    return <WorkQueueSkeleton />;
  }

  // Initial hard error (no previous snapshot to keep)
  if (snapshot === null && error !== null) {
    return (
      <div
        data-component="WorkQueueError"
        role="alert"
        className="rounded-2xl border border-[var(--color-danger)]/30 bg-[var(--color-surface)] p-5"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1">
            <h2 className="text-[15px] font-semibold text-[var(--color-text)]">
              {t("error.heading")}
            </h2>
            <p className="mt-1 text-[13px] text-[var(--color-muted)]">
              {t("error.bodyInitial")}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton
              type="button"
              busyLabel={t("error.trying")}
              onAction={refresh}
              data-appmcp-hint="Retry loading the work queue"
              title={t("error.tryAgain")}
              className="rounded-xl bg-[var(--color-accent)] px-3.5 py-1.5 text-[13px] font-medium text-white hover:opacity-90 disabled:opacity-50"
            >
              {t("error.tryAgain")}
            </ActionButton>
            <Link
              href="/settings"
              data-appmcp-hint="Go back to Settings"
              className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1.5 text-[13px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)]"
            >
              {t("error.goBack")}
            </Link>
          </div>
        </div>
        <div className="mt-3">
          <button
            type="button"
            onClick={() => setShowErrorDetails((v) => !v)}
            data-appmcp-hint="Toggle technical error details"
            title={showErrorDetails ? t("error.hideDetails") : t("error.details")}
            className="text-[12px] font-medium text-[var(--color-muted)] underline hover:text-[var(--color-text)]"
          >
            {showErrorDetails ? t("error.hideDetails") : t("error.details")}
          </button>
          {showErrorDetails && (
            <pre className="mt-2 overflow-x-auto rounded-lg bg-[var(--color-surface-2)] p-3 text-[12px] text-[var(--color-danger)]">
              {error}
            </pre>
          )}
        </div>
      </div>
    );
  }

  // Snapshot is guaranteed non-null below.
  const data = snapshot!;
  const freeSlots = Math.max(0, data.capacity - data.counts.running);
  const allBusy = data.counts.running >= data.capacity;
  const nextWaiting = data.waiting[0] ?? null;
  const longestUnit =
    data.waiting.length > 0
      ? data.waiting.reduce((best, u) => (u.waited_s > best.waited_s ? u : best), data.waiting[0])
      : null;
  const updatedAgoSec = Math.max(0, Math.floor((nowMs - lastUpdatedAt) / 1000));

  const cancelBody = (unit: WorkQueueWaitingUnit): string => {
    const name = unit.user?.name ?? t("who.system");
    if (unit.kind === "chat") return t("cancel.bodyChat", { title: unit.title, name });
    if (unit.kind === "card") return t("cancel.bodyCard", { title: unit.title });
    if (unit.kind === "cron") return t("cancel.bodyCron", { title: unit.title });
    return t("cancel.bodyOther", { title: unit.title });
  };

  const renderCapacityStepper = (compact = false) => {
    if (compact) {
      return (
        <div
          data-component="WorkQueueCapacityPhone"
          className="flex items-center justify-between gap-2 pt-3 border-t border-[var(--color-border)]"
        >
          <span className="text-[12px] font-medium text-[var(--color-muted)]">
            {t("summary.runsAtOnce")}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setCapacityDraft((v) => Math.max(1, v - 1))}
              disabled={capacityDraft <= 1}
              aria-label={t("summary.decreaseCapacity")}
              data-appmcp-hint="Decrease runs at once"
              title={t("summary.decreaseCapacity")}
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[15px] font-medium text-[var(--color-text)] hover:opacity-90 disabled:opacity-40"
            >
              −
            </button>
            <span
              data-testid="capacity-value-phone"
              className="min-w-[1.5rem] text-center text-[16px] font-semibold tabular-nums text-[var(--color-text)]"
            >
              {capacityDraft}
            </span>
            <button
              type="button"
              onClick={() => setCapacityDraft((v) => Math.min(20, v + 1))}
              disabled={capacityDraft >= 20}
              aria-label={t("summary.increaseCapacity")}
              data-appmcp-hint="Increase runs at once"
              title={t("summary.increaseCapacity")}
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[15px] font-medium text-[var(--color-text)] hover:opacity-90 disabled:opacity-40"
            >
              +
            </button>
            <ActionButton
              type="button"
              disabled={!capacityDirty}
              busyLabel={t("summary.saving")}
              onAction={handleSaveCapacity}
              data-appmcp-hint="Save queue capacity"
              title={t("summary.save")}
              className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-[12px] font-medium text-white hover:opacity-90 disabled:opacity-45"
            >
              {t("summary.save")}
            </ActionButton>
          </div>
        </div>
      );
    }

    return (
      <div className="flex h-full flex-col justify-between">
        <span className="text-[12px] font-medium text-[var(--color-muted)]">
          {t("summary.runsAtOnce")}
        </span>
        <div className="mt-2 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setCapacityDraft((v) => Math.max(1, v - 1))}
              disabled={capacityDraft <= 1}
              aria-label={t("summary.decreaseCapacity")}
              data-appmcp-hint="Decrease runs at once"
              title={t("summary.decreaseCapacity")}
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] text-[15px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)] disabled:opacity-40"
            >
              −
            </button>
            <span
              data-testid="capacity-value"
              className="min-w-[2rem] text-center text-[22px] font-semibold tabular-nums text-[var(--color-text)]"
            >
              {capacityDraft}
            </span>
            <button
              type="button"
              onClick={() => setCapacityDraft((v) => Math.min(20, v + 1))}
              disabled={capacityDraft >= 20}
              aria-label={t("summary.increaseCapacity")}
              data-appmcp-hint="Increase runs at once"
              title={t("summary.increaseCapacity")}
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] text-[15px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)] disabled:opacity-40"
            >
              +
            </button>
          </div>
          <ActionButton
            type="button"
            disabled={!capacityDirty}
            busyLabel={t("summary.saving")}
            onAction={handleSaveCapacity}
            data-appmcp-hint="Save queue capacity"
            title={t("summary.save")}
            className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-[12px] font-medium text-white hover:opacity-90 disabled:opacity-45"
          >
            {t("summary.save")}
          </ActionButton>
        </div>
        <p className="mt-1.5 text-[11px] leading-snug text-[var(--color-muted)]">
          {t("summary.runsAtOnceHint")}
        </p>
      </div>
    );
  };

  const renderEmptyWaiting = () => (
    <div
      data-component="WorkQueueEmpty"
      className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-[var(--color-border)] bg-[var(--color-surface)] px-6 py-10 text-center"
    >
      <span
        aria-hidden="true"
        className="flex h-10 w-10 items-center justify-center rounded-full bg-[var(--color-success)]/15 text-[16px] text-[var(--color-success)]"
      >
        ✓
      </span>
      <h3 className="mt-3 text-[15px] font-semibold text-[var(--color-text)]">
        {t("empty.heading")}
      </h3>
      <p className="mt-1 max-w-sm text-[13px] text-[var(--color-muted)]">
        {data.counts.running === 0
          ? t("empty.bodyFree", { capacity: data.capacity })
          : t("empty.bodyOpen")}
      </p>
      <Link
        href="/capacity"
        data-appmcp-hint="Open the Capacity page"
        className="mt-4 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)]"
      >
        {t("empty.openCapacity")}
      </Link>
    </div>
  );

  const renderRunningRowDesktop = (unit: WorkQueueRunningUnit) => {
    const href = unitHref(unit.ref, unit.profile);
    const who = unit.user?.name ?? t("who.system");
    const roleLabel = unit.role ? t(`role.${unit.role}`) : t("role.system");
    return (
      <tr
        key={unit.id}
        className="border-t border-[var(--color-border)] align-top hover:bg-[var(--color-surface-2)]/60"
      >
        <td className="py-3 pr-3">
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${kindBadgeClass(unit.kind)}`}
            >
              {t(`kind.${unit.kind}`)}
            </span>
            {href ? (
              <Link
                href={href}
                data-appmcp-hint={`Open running work ${unit.title}`}
                className="text-[13px] font-medium text-[var(--color-text)] hover:underline"
              >
                {unit.title}
              </Link>
            ) : (
              <span className="text-[13px] font-medium text-[var(--color-text)]">{unit.title}</span>
            )}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-[var(--color-muted)]">
            <span className="rounded bg-[var(--color-surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--color-muted)]">
              {unit.profile || t("waiting.allProfiles")}
            </span>
            {unit.kind === "chat" && unit.watched && (
              <span className="inline-flex items-center gap-1 text-[var(--color-success)]">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current" />
                {t("waiting.watching")}
              </span>
            )}
          </div>
        </td>
        <td className="py-3 pr-3 whitespace-nowrap">
          <div className="flex items-center gap-1.5 text-[13px] text-[var(--color-text)]">
            <span>{who}</span>
            <span className="rounded-full bg-[var(--color-surface-2)] px-2 py-0.5 text-[11px] text-[var(--color-muted)]">
              {roleLabel}
            </span>
          </div>
        </td>
        <td className="py-3 pr-3 whitespace-nowrap">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--color-success)]/15 px-2.5 py-0.5 text-[11px] font-medium text-[var(--color-success)]">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current" />
            {t("running.status")}
          </span>
        </td>
        <td className="py-3 pr-3 font-mono text-[12px] tabular-nums text-[var(--color-muted)] whitespace-nowrap">
          {formatDuration(unit.running_s)}
        </td>
        <td className="py-3 text-right whitespace-nowrap">
          {href && (
            <Link
              href={href}
              data-appmcp-hint={`Open running work ${unit.title}`}
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)]"
            >
              {t("waiting.open")}
            </Link>
          )}
        </td>
      </tr>
    );
  };

  const renderWaitingRowDesktop = (unit: WorkQueueWaitingUnit) => {
    const href = unitHref(unit.ref, unit.profile);
    const who = unit.user?.name ?? t("who.system");
    const roleLabel = unit.role ? t(`role.${unit.role}`) : t("role.system");
    const isBusy = busyUnits.has(unit.id);
    return (
      <tr
        key={unit.id}
        className="border-t border-[var(--color-border)] align-top hover:bg-[var(--color-surface-2)]/60"
      >
        <td className="py-3 pr-2 font-mono text-[12px] font-semibold tabular-nums text-[var(--color-muted)]">
          {unit.position}
        </td>
        <td className="py-3 pr-3">
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${kindBadgeClass(unit.kind)}`}
            >
              {t(`kind.${unit.kind}`)}
            </span>
            <span className="text-[13px] font-medium text-[var(--color-text)]">{unit.title}</span>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-[var(--color-muted)]">
            <span className="rounded bg-[var(--color-surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--color-muted)]">
              {unit.profile || t("waiting.allProfiles")}
            </span>
            {unit.kind === "chat" && unit.watched && (
              <span className="inline-flex items-center gap-1 text-[var(--color-success)]">
                <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current" />
                {t("waiting.watching")}
              </span>
            )}
          </div>
        </td>
        <td className="py-3 pr-3 whitespace-nowrap">
          <div className="flex items-center gap-1.5 text-[13px] text-[var(--color-text)]">
            <span>{who}</span>
            <span className="rounded-full bg-[var(--color-surface-2)] px-2 py-0.5 text-[11px] text-[var(--color-muted)]">
              {roleLabel}
            </span>
          </div>
        </td>
        <td className="py-3 pr-3">
          <button
            type="button"
            disabled={isBusy}
            onClick={() => setPriorityTarget(unit)}
            data-appmcp-hint={`Change priority for ${unit.title}`}
            title={t("priority.changeLabel", { title: unit.title })}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[12px] font-medium transition hover:opacity-90 disabled:opacity-50 ${priorityBadgeClass(
              unit.effective_priority,
            )}`}
          >
            <span>{t(`priority.${unit.effective_priority}`)}</span>
            <span aria-hidden="true" className="text-[10px] opacity-70">
              ▾
            </span>
          </button>
          {unit.aged_levels > 0 && (
            <p className="mt-1 text-[11px] text-[var(--color-warn-text)]">
              {t("waiting.aged", {
                base: unit.priority,
                minutes: waitedMinutes(unit.waited_s),
              })}
            </p>
          )}
        </td>
        <td className="py-3 pr-3 font-mono text-[12px] tabular-nums text-[var(--color-muted)] whitespace-nowrap">
          {formatDuration(unit.waited_s)}
        </td>
        <td className="py-3 text-right whitespace-nowrap">
          <div className="inline-flex items-center gap-2">
            {href && (
              <Link
                href={href}
                data-appmcp-hint={`Open waiting work ${unit.title}`}
                className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)]"
              >
                {t("waiting.open")}
              </Link>
            )}
            <button
              type="button"
              disabled={isBusy}
              onClick={() => setCancelTarget(unit)}
              data-appmcp-hint={`Cancel waiting request ${unit.title}`}
              title={t("waiting.cancel")}
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-danger)] hover:bg-[var(--color-danger)]/15 disabled:opacity-50"
            >
              {isBusy ? t("waiting.cancelling") : t("waiting.cancel")}
            </button>
          </div>
        </td>
      </tr>
    );
  };

  const renderRoleDefaultsCard = () => (
    <section
      data-component="WorkQueueDefaults"
      className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:p-5"
    >
      <h2 className="text-[15px] font-semibold text-[var(--color-text)]">{t("defaults.heading")}</h2>
      <p className="mt-1 text-[13px] leading-relaxed text-[var(--color-muted)]">
        {t("defaults.description")}
      </p>

      <div className="mt-4 divide-y divide-[var(--color-border)] rounded-xl border border-[var(--color-border)]">
        {WORK_QUEUE_ROLES.map((role) => (
          <div
            key={role}
            className="flex items-center justify-between gap-3 px-3.5 py-2.5"
          >
            <label
              htmlFor={`queue-role-${role}`}
              className="text-[13px] font-medium text-[var(--color-text)]"
            >
              {t(`role.${role}`)}
            </label>
            <select
              id={`queue-role-${role}`}
              value={roleDraft[role]}
              onChange={(e) =>
                setRoleDraft((prev) => ({ ...prev, [role]: Number(e.target.value) }))
              }
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1.5 text-[13px] text-[var(--color-text)]"
            >
              {PRIORITY_LEVELS.map((lvl) => (
                <option key={lvl} value={lvl}>
                  {t(`priority.${lvl}`)}
                </option>
              ))}
            </select>
          </div>
        ))}
        <div className="flex items-center justify-between gap-3 px-3.5 py-2.5">
          <label
            htmlFor="queue-role-system"
            className="text-[13px] font-medium text-[var(--color-text)]"
          >
            {t("role.systemLong")}
          </label>
          <select
            id="queue-role-system"
            value={systemDraft}
            onChange={(e) => setSystemDraft(Number(e.target.value))}
            className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1.5 text-[13px] text-[var(--color-text)]"
          >
            {PRIORITY_LEVELS.map((lvl) => (
              <option key={lvl} value={lvl}>
                {t(`priority.${lvl}`)}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2 text-[13px] text-[var(--color-muted)]">
        <span>{t("defaults.agingPrefix")}</span>
        <select
          aria-label={t("defaults.agingPrefix")}
          value={agingDraft}
          onChange={(e) => setAgingDraft(Number(e.target.value))}
          className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-[13px] font-medium text-[var(--color-text)]"
        >
          {AGING_OPTIONS.map((mins) => (
            <option key={mins} value={mins}>
              {t("defaults.agingOption", { minutes: mins })}
            </option>
          ))}
        </select>
        <span>{t("defaults.agingSuffix")}</span>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <ActionButton
          type="button"
          disabled={!defaultsDirty}
          busyLabel={t("defaults.saving")}
          onAction={handleSaveDefaults}
          data-appmcp-hint="Save role default priorities and aging interval"
          title={t("defaults.save")}
          className="rounded-xl bg-[var(--color-accent)] px-4 py-1.5 text-[13px] font-medium text-white hover:opacity-90 disabled:opacity-45"
        >
          {t("defaults.save")}
        </ActionButton>
        {defaultsDirty && (
          <button
            type="button"
            onClick={handleResetDefaults}
            data-appmcp-hint="Discard unsaved role priority changes"
            title={t("defaults.cancel")}
            className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1.5 text-[13px] font-medium text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
          >
            {t("defaults.cancel")}
          </button>
        )}
      </div>
    </section>
  );

  return (
    <div data-component="WorkQueueView" className="space-y-4">
      {/* Inline error banner keeping the last good snapshot visible below */}
      {error && (
        <div
          data-component="WorkQueueStaleError"
          role="alert"
          className="rounded-2xl border border-[var(--color-danger)]/30 bg-[var(--color-danger)]/10 p-4"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <p className="text-[14px] font-semibold text-[var(--color-danger)]">
                {t("error.heading")}
              </p>
              <p className="mt-0.5 text-[12px] text-[var(--color-muted)]">{t("error.body")}</p>
            </div>
            <ActionButton
              type="button"
              busyLabel={t("error.trying")}
              onAction={refresh}
              data-appmcp-hint="Retry loading the work queue"
              title={t("error.tryAgain")}
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1 text-[12px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)] disabled:opacity-50"
            >
              {t("error.tryAgain")}
            </ActionButton>
          </div>
          <div className="mt-2">
            <button
              type="button"
              onClick={() => setShowErrorDetails((v) => !v)}
              data-appmcp-hint="Toggle technical error details"
              title={showErrorDetails ? t("error.hideDetails") : t("error.details")}
              className="text-[12px] font-medium text-[var(--color-muted)] underline hover:text-[var(--color-text)]"
            >
              {showErrorDetails ? t("error.hideDetails") : t("error.details")}
            </button>
            {showErrorDetails && (
              <pre className="mt-2 overflow-x-auto rounded-lg bg-[var(--color-surface)] p-2.5 text-[12px] text-[var(--color-danger)]">
                {error}
              </pre>
            )}
          </div>
        </div>
      )}

      {/* Non-blocking status notice (saved settings / 409 already started) */}
      {notice && (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center justify-between gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3.5 py-2 text-[13px] text-[var(--color-text)]"
        >
          <span>{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            data-appmcp-hint="Dismiss notice"
            title="Dismiss"
            className="text-[12px] text-[var(--color-muted)] hover:text-[var(--color-text)]"
          >
            ✕
          </button>
        </div>
      )}

      {/* Phone summary card (< md): 3 metrics + Runs at once stepper with Save */}
      <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 space-y-3 md:hidden">
        <div className="grid grid-cols-3 gap-2">
          <div>
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("summary.runningPhone")}
            </p>
            <p
              className={`mt-1 text-[18px] font-semibold tabular-nums ${
                allBusy ? "text-[var(--color-warn-text)]" : "text-[var(--color-text)]"
              }`}
            >
              {t("summary.runningValue", {
                running: data.counts.running,
                capacity: data.capacity,
              })}
            </p>
          </div>
          <div>
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("summary.waiting")}
            </p>
            <p className="mt-1 text-[18px] font-semibold tabular-nums text-[var(--color-text)]">
              {data.counts.waiting}
            </p>
          </div>
          <div>
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("summary.longestPhone")}
            </p>
            <p className="mt-1 text-[18px] font-semibold tabular-nums text-[var(--color-text)]">
              {data.counts.waiting > 0 ? formatDuration(data.counts.longest_wait_s) : "0s"}
            </p>
          </div>
        </div>
        {renderCapacityStepper(true)}
      </div>

      {/* Desktop & Tablet summary strip (md+): 4 cards including Runs at once */}
      <div className="hidden gap-3 md:grid md:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
          <p className="text-[12px] font-medium text-[var(--color-muted)]">
            {t("summary.running")}
          </p>
          <p className="mt-1 text-[24px] font-semibold tabular-nums text-[var(--color-text)]">
            {t("summary.runningValue", {
              running: data.counts.running,
              capacity: data.capacity,
            })}
          </p>
          <p
            className={`mt-1 text-[11px] font-medium ${
              allBusy ? "text-[var(--color-warn-text)]" : "text-[var(--color-success)]"
            }`}
          >
            {allBusy
              ? t("summary.allBusy")
              : t("summary.slotsFree", { free: freeSlots, capacity: data.capacity })}
          </p>
        </div>

        <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
          <p className="text-[12px] font-medium text-[var(--color-muted)]">
            {t("summary.waiting")}
          </p>
          <p className="mt-1 text-[24px] font-semibold tabular-nums text-[var(--color-text)]">
            {data.counts.waiting}
          </p>
          <p className="mt-1 truncate text-[11px] text-[var(--color-muted)]">
            {nextWaiting
              ? t("summary.nextUp", {
                  who: nextWaiting.user?.name ?? t("who.system"),
                  kind: t(`kind.${nextWaiting.kind}`).toLowerCase(),
                })
              : t("summary.noneWaiting")}
          </p>
        </div>

        <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
          <p className="text-[12px] font-medium text-[var(--color-muted)]">
            {t("summary.longest")}
          </p>
          <p className="mt-1 text-[24px] font-semibold tabular-nums text-[var(--color-text)]">
            {data.counts.waiting > 0 ? formatDuration(data.counts.longest_wait_s) : "0s"}
          </p>
          <p className="mt-1 truncate text-[11px] text-[var(--color-muted)]">
            {longestUnit
              ? longestUnit.user
                ? longestUnit.title
                : t("summary.longestSystem", { title: longestUnit.title })
              : t("summary.longestNone")}
          </p>
        </div>

        <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
          {renderCapacityStepper(false)}
        </div>
      </div>

      {/* Disabled or all-busy banner */}
      {!data.enabled ? (
        <div
          role="status"
          className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 py-2.5 text-[13px] text-[var(--color-muted)]"
        >
          {t("banner.disabled")}
        </div>
      ) : allBusy && data.counts.waiting > 0 ? (
        <div
          role="status"
          className="rounded-xl border border-[var(--color-warn-text)]/25 bg-[var(--color-attention-bg)] px-4 py-2.5 text-[13px] text-[var(--color-warn-text)]"
        >
          <span className="md:hidden">
            {t("banner.allBusyPhone", { capacity: data.capacity })}
          </span>
          <span className="hidden md:inline">
            {t("banner.allBusy", { capacity: data.capacity })}
          </span>
        </div>
      ) : null}

      {/* Phone segmented tabs (< md) */}
      <div className="md:hidden">
        <div
          role="tablist"
          aria-label={t("title")}
          className="grid grid-cols-3 gap-1 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] p-1"
        >
          {(
            [
              { id: "waiting", label: t("tab.waiting", { count: data.counts.waiting }) },
              { id: "running", label: t("tab.running", { count: data.counts.running }) },
              { id: "defaults", label: t("tab.defaults") },
            ] as const
          ).map((tab) => {
            const active = phoneTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setPhoneTab(tab.id)}
                data-appmcp-hint={`Switch to ${tab.label} tab`}
                title={tab.label}
                className={`rounded-lg px-2 py-1.5 text-[12px] font-medium transition ${
                  active
                    ? "bg-[var(--color-surface)] text-[var(--color-text)] shadow-xs"
                    : "text-[var(--color-muted)] hover:text-[var(--color-text)]"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        <div className="mt-3 space-y-3">
          {phoneTab === "waiting" &&
            (data.waiting.length === 0 ? (
              renderEmptyWaiting()
            ) : (
              <div className="space-y-2.5">
                {data.waiting.map((unit) => {
                  const isBusy = busyUnits.has(unit.id);
                  const who = unit.user?.name ?? t("who.system");
                  const roleLabel = unit.role ? t(`role.${unit.role}`) : t("role.system");
                  return (
                    <article
                      key={unit.id}
                      className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3.5"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <span className="font-mono text-[12px] font-semibold text-[var(--color-muted)]">
                            #{unit.position}
                          </span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${kindBadgeClass(
                              unit.kind,
                            )}`}
                          >
                            {t(`kind.${unit.kind}`)}
                          </span>
                        </div>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => setPriorityTarget(unit)}
                          data-appmcp-hint={`Change priority for ${unit.title}`}
                          title={t("priority.changeLabel", { title: unit.title })}
                          className={`inline-flex shrink-0 items-center gap-1 rounded-lg border px-2 py-0.5 text-[12px] font-medium disabled:opacity-50 ${priorityBadgeClass(
                            unit.effective_priority,
                          )}`}
                        >
                          <span>{t(`priority.${unit.effective_priority}`)}</span>
                          <span aria-hidden="true" className="text-[10px] opacity-70">
                            ▾
                          </span>
                        </button>
                      </div>
                      <p className="mt-2 text-[14px] font-medium text-[var(--color-text)]">
                        {unit.title}
                      </p>
                      <p className="mt-1 text-[12px] text-[var(--color-muted)]">
                        {who} ({roleLabel}) · {unit.profile || t("waiting.allProfiles")} ·{" "}
                        {t("waiting.waitedMeta", { duration: formatDuration(unit.waited_s) })}
                      </p>
                      {unit.aged_levels > 0 && (
                        <p className="mt-1 text-[11px] text-[var(--color-warn-text)]">
                          {t("waiting.aged", {
                            base: unit.priority,
                            minutes: waitedMinutes(unit.waited_s),
                          })}
                        </p>
                      )}
                      <div className="mt-3 flex items-center justify-end gap-2">
                        {unitHref(unit.ref, unit.profile) && (
                          <Link
                            href={unitHref(unit.ref, unit.profile)!}
                            data-appmcp-hint={`Open waiting work ${unit.title}`}
                            className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1 text-[12px] font-medium text-[var(--color-text)]"
                          >
                            {t("waiting.open")}
                          </Link>
                        )}
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => setCancelTarget(unit)}
                          data-appmcp-hint={`Cancel waiting request ${unit.title}`}
                          title={t("waiting.cancel")}
                          className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1 text-[12px] font-medium text-[var(--color-danger)] disabled:opacity-50"
                        >
                          {isBusy ? t("waiting.cancelling") : t("waiting.cancel")}
                        </button>
                      </div>
                    </article>
                  );
                })}
              </div>
            ))}

          {phoneTab === "running" && (
            <div className="space-y-2.5">
              {data.running.length === 0 ? (
                <p className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 text-[13px] text-[var(--color-muted)]">
                  {t("running.empty")}
                </p>
              ) : (
                data.running.map((unit) => {
                  const href = unitHref(unit.ref, unit.profile);
                  const who = unit.user?.name ?? t("who.system");
                  const roleLabel = unit.role ? t(`role.${unit.role}`) : t("role.system");
                  return (
                    <article
                      key={unit.id}
                      className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${kindBadgeClass(
                            unit.kind,
                          )}`}
                        >
                          {t(`kind.${unit.kind}`)}
                        </span>
                        <span className="font-mono text-[12px] tabular-nums text-[var(--color-muted)]">
                          {formatDuration(unit.running_s)}
                        </span>
                      </div>
                      <p className="mt-2 text-[14px] font-medium text-[var(--color-text)]">
                        {unit.title}
                      </p>
                      <div className="mt-1 flex items-center justify-between gap-2">
                        <p className="text-[12px] text-[var(--color-muted)]">
                          {who} ({roleLabel}) · {unit.profile || t("waiting.allProfiles")}
                        </p>
                        {href && (
                          <Link
                            href={href}
                            data-appmcp-hint={`Open running work ${unit.title}`}
                            className="shrink-0 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-[12px] font-medium text-[var(--color-text)]"
                          >
                            {t("waiting.open")}
                          </Link>
                        )}
                      </div>
                    </article>
                  );
                })
              )}
            </div>
          )}

          {phoneTab === "defaults" && (
            <div className="space-y-3">{renderRoleDefaultsCard()}</div>
          )}
        </div>
      </div>

      {/* Desktop & Tablet sections (md+) */}
      <div className="hidden space-y-4 md:block">
        {/* Running now */}
        <section
          data-component="WorkQueueRunning"
          className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:p-5"
        >
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-[15px] font-semibold text-[var(--color-text)]">
              {t("running.heading")}
            </h2>
            <span className="text-[12px] text-[var(--color-muted)]">
              {t("running.slots", { running: data.counts.running, capacity: data.capacity })}
            </span>
          </div>
          {data.running.length === 0 ? (
            <p className="mt-3 text-[13px] text-[var(--color-muted)]">{t("running.empty")}</p>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="text-[11px] font-medium uppercase tracking-wide text-[var(--color-muted)]">
                    <th className="pb-2 pr-3">{t("col.work")}</th>
                    <th className="pb-2 pr-3">{t("col.for")}</th>
                    <th className="pb-2 pr-3">{t("col.status")}</th>
                    <th className="pb-2 pr-3">{t("col.runningFor")}</th>
                    <th className="pb-2 text-right">{t("col.actions")}</th>
                  </tr>
                </thead>
                <tbody>{data.running.map(renderRunningRowDesktop)}</tbody>
              </table>
            </div>
          )}
        </section>

        {/* Waiting */}
        <section
          data-component="WorkQueueWaiting"
          className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:p-5"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-[15px] font-semibold text-[var(--color-text)]">
              {t("waiting.heading")}
            </h2>
            <span className="text-[12px] text-[var(--color-muted)]">
              {t("waiting.subtitle")}
            </span>
          </div>
          {data.waiting.length === 0 ? (
            <div className="mt-3">{renderEmptyWaiting()}</div>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="text-[11px] font-medium uppercase tracking-wide text-[var(--color-muted)]">
                    <th className="pb-2 pr-2">{t("col.position")}</th>
                    <th className="pb-2 pr-3">{t("col.work")}</th>
                    <th className="pb-2 pr-3">{t("col.for")}</th>
                    <th className="pb-2 pr-3">{t("col.priority")}</th>
                    <th className="pb-2 pr-3">{t("col.waited")}</th>
                    <th className="pb-2 text-right">{t("col.actions")}</th>
                  </tr>
                </thead>
                <tbody>{data.waiting.map(renderWaitingRowDesktop)}</tbody>
              </table>
            </div>
          )}
        </section>

        {/* Priority by role */}
        {renderRoleDefaultsCard()}
      </div>

      {/* Footer note */}
      <p className="pt-1 text-[12px] text-[var(--color-muted)]">
        {updatedAgoSec <= 1
          ? t("footer.updatedJustNow")
          : t("footer.updated", { seconds: updatedAgoSec })}
      </p>

      {/* Priority picker sheet/dialog */}
      {priorityTarget && (
        <PrioritySheet
          unit={priorityTarget}
          waiting={data.waiting}
          rolePriority={data.role_priority}
          systemPriority={data.system_priority}
          onSave={handleSetPriority}
          onClose={() => setPriorityTarget(null)}
        />
      )}

      {/* Cancel confirmation dialog */}
      {cancelTarget && (
        <ConfirmDialog
          title={
            cancelTarget.user
              ? t("cancel.title", { name: cancelTarget.user.name })
              : t("cancel.titleSystem")
          }
          body={cancelBody(cancelTarget)}
          confirmLabel={t("cancel.confirm")}
          cancelLabel={t("cancel.keep")}
          busy={busyUnits.has(cancelTarget.id)}
          onConfirm={handleConfirmCancel}
          onCancel={() => setCancelTarget(null)}
        />
      )}
    </div>
  );
}
