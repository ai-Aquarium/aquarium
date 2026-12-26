"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { PrioritySheet } from "@/components/queue/PrioritySheet";
import { ResourceSection } from "@/components/queue/ResourceSection";
import { WorkQueueSkeleton } from "@/components/queue/WorkQueueSkeleton";
import {
  AGING_OPTIONS,
  PRIORITY_LEVELS,
  WORK_QUEUE_ROLES,
  displayUnitTitle,
  formatDuration,
  resolveResourceLabel,
  resolveResources,
} from "@/components/queue/queue-helpers";
import { ActionButton } from "@/components/ui/ActionButton";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useT } from "@/i18n/client";
import type {
  WorkQueueResourceSnapshot,
  WorkQueueRole,
  WorkQueueSettings,
  WorkQueueSnapshot,
  WorkQueueWaitingUnit,
} from "@/types";

const POLL_INTERVAL_MS = 5_000;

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

function initialCapacityDrafts(snapshot: WorkQueueSnapshot | null): Record<string, number> {
  if (!snapshot) return {};
  const out: Record<string, number> = {};
  for (const res of resolveResources(snapshot)) {
    out[res.name] = res.capacity;
  }
  return out;
}

function LockIcon() {
  return (
    <svg
      width={13}
      height={13}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="shrink-0"
    >
      <rect x="3" y="7.5" width="10" height="6.5" rx="1.5" />
      <path d="M5.5 7.5V5.2a2.5 2.5 0 0 1 5 0v2.3" />
    </svg>
  );
}

/**
 * Shared Work queue dashboard (`/queue`):
 * - Renders one section per resource returned by `GET /api/work-queue` (no hard-coded resource list).
 * - Owner/admin mode: 4-card summary strip, per-resource `Runs at once` capacity stepper,
 *   priority picker sheet, cancel confirmation, and role-default / aging settings.
 * - Member/viewer read-only mode: read-only badge + privacy notice, own rows highlighted with
 *   `You` badge, others' titles redacted by the backend, no mutation controls.
 * - Polls every 5 s while visible, keeps last good snapshot on error, responsive at 390/768/1440.
 */
export function WorkQueueView({
  initialSnapshot,
  initialError,
  isAdmin = true,
  viewerId = null,
  viewerName = null,
  viewerRole = "owner",
}: {
  initialSnapshot: WorkQueueSnapshot | null;
  initialError: string | null;
  isAdmin?: boolean;
  viewerId?: string | null;
  viewerName?: string | null;
  viewerRole?: WorkQueueRole;
}) {
  const t = useT("queue");
  const [snapshot, setSnapshot] = useState<WorkQueueSnapshot | null>(initialSnapshot);
  const snapshotRef = useRef<WorkQueueSnapshot | null>(initialSnapshot);
  const [error, setError] = useState<string | null>(initialError);
  const [showErrorDetails, setShowErrorDetails] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<number>(() => Date.now());
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  // Mobile resource filter pill ("all" or a resource name)
  const [activeFilter, setActiveFilter] = useState<string>("all");
  const [hashTarget, setHashTarget] = useState<string | null>(null);

  // Per-resource capacity drafts
  const [capacityDrafts, setCapacityDrafts] = useState<Record<string, number>>(() =>
    initialCapacityDrafts(initialSnapshot),
  );

  // Role defaults draft (admin only)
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

  // Highlight and scroll to `/queue#<resource>` hash target when navigated from a QueueChip
  useEffect(() => {
    if (typeof window === "undefined") return;
    const syncHash = () => {
      const raw = window.location.hash.replace(/^#/, "").trim();
      if (!raw) {
        setHashTarget(null);
        return;
      }
      const decoded = decodeURIComponent(raw);
      setHashTarget(decoded);
      const el = document.getElementById(decoded);
      if (el && typeof el.scrollIntoView === "function") {
        el.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    };
    syncHash();
    window.addEventListener("hashchange", syncHash);
    return () => window.removeEventListener("hashchange", syncHash);
  }, []);

  // Modals & per-row busy tracking
  const [priorityTarget, setPriorityTarget] = useState<{
    unit: WorkQueueWaitingUnit;
    waiting: readonly WorkQueueWaitingUnit[];
  } | null>(null);
  const [cancelTarget, setCancelTarget] = useState<WorkQueueWaitingUnit | null>(null);
  const [busyUnits, setBusyUnits] = useState<ReadonlySet<string>>(() => new Set());

  const applySnapshot = useCallback((next: WorkQueueSnapshot) => {
    const prevSnap = snapshotRef.current;
    snapshotRef.current = next;
    setSnapshot(next);
    setError(null);
    setLastUpdatedAt(Date.now());

    const prevResMap = new Map<string, number>();
    if (prevSnap) {
      for (const r of resolveResources(prevSnap)) {
        prevResMap.set(r.name, r.capacity);
      }
    }
    const nextResources = resolveResources(next);
    setCapacityDrafts((cur) => {
      const merged: Record<string, number> = {};
      for (const r of nextResources) {
        const prevCap = prevResMap.get(r.name);
        const curDraft = cur[r.name];
        // Preserve unsaved admin edits; otherwise sync to latest server capacity.
        if (curDraft !== undefined && prevCap !== undefined && curDraft !== prevCap) {
          merged[r.name] = curDraft;
        } else {
          merged[r.name] = r.capacity;
        }
      }
      return merged;
    });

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

  const handleChangeResourceCapacity = (resourceName: string, nextVal: number) => {
    setCapacityDrafts((prev) => ({ ...prev, [resourceName]: nextVal }));
  };

  const handleSaveResourceCapacity = async (resourceName: string) => {
    const draft = capacityDrafts[resourceName];
    if (draft === undefined) return;
    setNotice(null);
    const res = await fetch("/api/work-queue/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ resources: { [resourceName]: { max_running: draft } } }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      const { detail } = readErrorMessage(body, `HTTP ${res.status}`);
      setError(detail);
      return;
    }
    const updated = (await res.json()) as WorkQueueSettings;
    const savedCap = updated.resources?.[resourceName]?.max_running ?? draft;
    setCapacityDrafts((prev) => ({ ...prev, [resourceName]: savedCap }));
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

  const resources: WorkQueueResourceSnapshot[] = useMemo(
    () => (snapshot ? resolveResources(snapshot) : []),
    [snapshot],
  );

  // Initial loading state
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
              className="rounded-xl bg-[var(--color-accent)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--color-accent-fg)] hover:opacity-90 disabled:opacity-50"
            >
              {t("error.tryAgain")}
            </ActionButton>
            <Link
              href={isAdmin ? "/settings" : "/"}
              data-appmcp-hint="Go back from work queue"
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
  const isReadOnly = !isAdmin || Boolean(data.read_only);
  const resourceCount = resources.length;
  const totalRunning = resources.reduce((sum, r) => sum + r.counts.running, 0);
  const totalCapacity = resources.reduce((sum, r) => sum + r.capacity, 0);
  const totalWaiting = resources.reduce((sum, r) => sum + r.counts.waiting, 0);
  const freeSlots = Math.max(0, totalCapacity - totalRunning);
  const allBusy = totalCapacity > 0 && totalRunning >= totalCapacity;

  const allWaiting = resources.flatMap((r) => r.waiting);
  const longestUnit =
    allWaiting.length > 0
      ? allWaiting.reduce((best, u) => (u.waited_s > best.waited_s ? u : best), allWaiting[0])
      : null;
  const longestWaitS =
    longestUnit?.waited_s ??
    resources.reduce((m, r) => Math.max(m, r.counts.longest_wait_s), 0);

  const waitingBreakdown = resources
    .filter((r) => r.counts.waiting > 0)
    .map((r) => `${r.counts.waiting} ${resolveResourceLabel(r, t)}`)
    .join(" · ");

  const resourceLabelsList = resources.map((r) => resolveResourceLabel(r, t)).join(", ");
  const updatedAgoSec = Math.max(0, Math.floor((nowMs - lastUpdatedAt) / 1000));
  const roleLabel = t(`role.${viewerRole}`);

  const visibleResources =
    activeFilter === "all"
      ? resources
      : resources.filter((r) => r.name === activeFilter);

  const cancelBody = (unit: WorkQueueWaitingUnit): string => {
    const name = unit.user?.name ?? t("who.system");
    const { text: unitTitle } = displayUnitTitle(unit, t);
    if (unit.kind === "chat") return t("cancel.bodyChat", { title: unitTitle, name });
    if (unit.kind === "card") return t("cancel.bodyCard", { title: unitTitle });
    if (unit.kind === "cron") return t("cancel.bodyCron", { title: unitTitle });
    return t("cancel.bodyOther", { title: unitTitle });
  };

  return (
    <div data-component="WorkQueueView" data-mode={isReadOnly ? "read-only" : "admin"} className="space-y-4">
      {/* Top status bar: role pill + refresh pill */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        {isReadOnly ? (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-muted)]">
            <LockIcon />
            <span className="hidden sm:inline">
              {t("readOnly.rolePill", { role: roleLabel })}
            </span>
            <span className="sm:hidden">{t("readOnly.badge")}</span>
          </span>
        ) : (
          <span className="inline-flex items-center rounded-full border border-[var(--color-accent)]/35 bg-[var(--color-accent)]/15 px-2.5 py-1 text-[11px] font-medium text-[var(--color-accent)]">
            {t("header.adminBadge")}
          </span>
        )}
        <span className="hidden rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1 text-[11px] font-medium text-[var(--color-muted)] sm:inline-flex">
          {t("header.refreshPill", { count: resourceCount })}
        </span>
      </div>

      {/* Member/viewer privacy notice */}
      {isReadOnly && (
        <div
          data-component="WorkQueueReadOnlyNotice"
          className="flex items-start gap-2.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3.5 py-2.5 text-[12px] text-[var(--color-muted)]"
        >
          <span className="mt-0.5 hidden shrink-0 text-[var(--color-accent)] sm:inline">
            <LockIcon />
          </span>
          <p className="hidden sm:block">
            {viewerName
              ? t("readOnly.noticeNamed", { name: viewerName, role: roleLabel })
              : t("readOnly.notice", { role: roleLabel })}
          </p>
          <p className="sm:hidden">{t("readOnly.noticePhone")}</p>
        </div>
      )}

      {/* Refresh error banner (keeps last good snapshot below) */}
      {error && (
        <div
          role="alert"
          className="rounded-xl border border-[var(--color-danger)]/35 bg-[var(--color-surface)] px-4 py-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0 flex-1">
              <p className="text-[13px] font-semibold text-[var(--color-danger)]">
                {t("error.heading")}
              </p>
              <p className="text-[12px] text-[var(--color-muted)]">{t("error.body")}</p>
            </div>
            <ActionButton
              type="button"
              busyLabel={t("error.trying")}
              onAction={refresh}
              data-appmcp-hint="Retry refreshing the work queue"
              title={t("error.tryAgain")}
              className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-[12px] font-medium text-[var(--color-accent-fg)] hover:opacity-90 disabled:opacity-50"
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
              className="text-[11px] font-medium text-[var(--color-muted)] underline hover:text-[var(--color-text)]"
            >
              {showErrorDetails ? t("error.hideDetails") : t("error.details")}
            </button>
            {showErrorDetails && (
              <pre className="mt-1.5 overflow-x-auto rounded-lg bg-[var(--color-surface-2)] p-2.5 text-[11px] text-[var(--color-danger)]">
                {error}
              </pre>
            )}
          </div>
        </div>
      )}

      {/* Action notice */}
      {notice && (
        <div
          role="status"
          aria-live="polite"
          className="rounded-xl border border-[var(--color-accent)]/35 bg-[var(--color-accent)]/10 px-3.5 py-2 text-[12.5px] font-medium text-[var(--color-text)]"
        >
          {notice}
        </div>
      )}

      {/* Queue turned off in config */}
      {!data.enabled && (
        <div
          data-component="WorkQueueDisabled"
          className="rounded-2xl border border-[var(--color-warn)]/40 bg-[var(--color-surface)] p-4"
        >
          <div className="rounded-xl border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-3.5 py-3">
            <h2 className="text-[14px] font-semibold text-[var(--color-warn-text)]">
              {t("disabled.heading")}
            </h2>
            <p className="mt-1 text-[12px] text-[var(--color-text)]/85">
              {t("banner.disabled")}
            </p>
          </div>
          <p className="mt-3 text-[12px] text-[var(--color-muted)]">
            {t("disabled.resourceNote", { resources: resourceLabelsList })}
          </p>
          <div className="mt-3">
            <Link
              href="/capacity"
              data-appmcp-hint="Open System health and Capacity"
              className="inline-flex items-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-1.5 text-[12px] font-medium text-[var(--color-text)] hover:opacity-90"
            >
              {t("disabled.openSystemHealth")}
            </Link>
          </div>
        </div>
      )}

      {/* 4-card summary strip (Owner/Admin desktop) */}
      {!isReadOnly && data.enabled && (
        <div
          data-component="WorkQueueSummaryStrip"
          className="hidden grid-cols-2 gap-3 sm:grid lg:grid-cols-4"
        >
          <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("summary.running")}
            </p>
            <p className="mt-1.5 text-[22px] font-bold tabular-nums text-[var(--color-text)]">
              {t("summary.runningValue", { running: totalRunning, capacity: totalCapacity })}
            </p>
            <p
              className={`mt-1 text-[11px] font-medium ${
                allBusy ? "text-[var(--color-warn-text)]" : "text-[var(--color-success)]"
              }`}
            >
              {allBusy
                ? t("summary.allBusyAcross", { count: resourceCount })
                : t("summary.slotsFree", { free: freeSlots, capacity: totalCapacity })}
            </p>
          </div>

          <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("summary.waiting")}
            </p>
            <p className="mt-1.5 text-[22px] font-bold tabular-nums text-[var(--color-text)]">
              {totalWaiting}
            </p>
            <p className="mt-1 truncate text-[11px] text-[var(--color-muted)]">
              {waitingBreakdown || t("summary.noneWaiting")}
            </p>
          </div>

          <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("summary.longest")}
            </p>
            <p className="mt-1.5 text-[22px] font-bold tabular-nums text-[var(--color-text)]">
              {longestWaitS > 0 ? formatDuration(longestWaitS) : t("summary.longestNone")}
            </p>
            <p className="mt-1 truncate text-[11px] text-[var(--color-muted)]">
              {longestUnit
                ? `${displayUnitTitle(longestUnit, t).text} (${
                    longestUnit.user?.name ?? t("who.system")
                  })`
                : t("summary.noneWaiting")}
            </p>
          </div>

          <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
            <p className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("summary.resources")}
            </p>
            <p className="mt-1.5 text-[22px] font-bold tabular-nums text-[var(--color-text)]">
              {t("summary.resourcesActive", { count: resourceCount })}
            </p>
            <p className="mt-1 text-[11px] font-medium text-[var(--color-success)]">
              {t("summary.resourcesHint")}
            </p>
          </div>
        </div>
      )}

      {/* Mobile resource filter pills */}
      {resources.length > 1 && (
        <div
          role="tablist"
          aria-label={t("filter.ariaLabel")}
          className="flex items-center gap-1.5 overflow-x-auto pb-0.5 sm:hidden"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeFilter === "all"}
            onClick={() => setActiveFilter("all")}
            data-appmcp-hint="Show all queue resources"
            title={t("filter.all", { count: resourceCount })}
            className={`shrink-0 rounded-full border px-3 py-1 text-[11px] font-medium transition ${
              activeFilter === "all"
                ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)]"
            }`}
          >
            {t("filter.all", { count: resourceCount })}
          </button>
          {resources.map((res) => {
            const label = resolveResourceLabel(res, t);
            const selected = activeFilter === res.name;
            return (
              <button
                key={res.name}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setActiveFilter(res.name)}
                data-appmcp-hint={`Filter work queue to ${label}`}
                title={`${label} ${res.counts.running}/${res.capacity}`}
                className={`shrink-0 rounded-full border px-3 py-1 text-[11px] font-medium tabular-nums transition ${
                  selected
                    ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                    : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)]"
                }`}
              >
                {label} {res.counts.running}/{res.capacity}
              </button>
            );
          })}
        </div>
      )}

      {/* Empty waiting state banner (when enabled and nothing is waiting across all resources) */}
      {data.enabled && totalWaiting === 0 && (
        <div
          data-component="WorkQueueEmpty"
          className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
        >
          <div className="mb-3 flex flex-wrap items-center gap-2">
            {resources.map((res) => {
              const label = resolveResourceLabel(res, t);
              const active = res.counts.running > 0;
              return (
                <span
                  key={res.name}
                  className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium tabular-nums ${
                    active
                      ? "border-[var(--color-success)]/40 bg-[var(--color-success)]/15 text-[var(--color-success)]"
                      : "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-muted)]"
                  }`}
                >
                  {label}: {res.counts.running} / {res.capacity}
                </span>
              );
            })}
          </div>
          <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-[var(--color-border)] bg-[var(--color-bg)]/40 px-6 py-8 text-center">
            <span
              aria-hidden="true"
              className="flex h-9 w-9 items-center justify-center rounded-full bg-[var(--color-success)]/15 text-[15px] text-[var(--color-success)]"
            >
              ✓
            </span>
            <h3 className="mt-3 text-[15px] font-semibold text-[var(--color-text)]">
              {t("empty.heading")}
            </h3>
            <p className="mt-1 max-w-sm text-[12.5px] text-[var(--color-muted)]">
              {t("empty.bodyResources", { count: resourceCount })}
            </p>
            <Link
              href="/capacity"
              data-appmcp-hint="Open the Capacity page"
              className="mt-4 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3.5 py-1.5 text-[12px] font-medium text-[var(--color-text)] hover:opacity-90"
            >
              {t("empty.openCapacity")}
            </Link>
          </div>
        </div>
      )}

      {/* Dynamic per-resource sections from GET /api/work-queue */}
      <div className="space-y-4">
        {visibleResources.map((res) => {
          const draft = capacityDrafts[res.name] ?? res.capacity;
          return (
            <ResourceSection
              key={res.name}
              resource={res}
              isReadOnly={isReadOnly}
              viewerId={viewerId}
              highlighted={hashTarget === res.name}
              capacityDraft={draft}
              capacityDirty={draft !== res.capacity}
              busyUnits={busyUnits}
              onChangeCapacity={handleChangeResourceCapacity}
              onSaveCapacity={handleSaveResourceCapacity}
              onOpenPriority={(unit, waiting) => setPriorityTarget({ unit, waiting })}
              onOpenCancel={(unit) => setCancelTarget(unit)}
            />
          );
        })}
      </div>

      {/* Priority by role & aging defaults (Owner/Admin only) */}
      {!isReadOnly && (
        <section
          data-component="WorkQueueDefaults"
          aria-labelledby="queue-defaults-heading"
          className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2
                id="queue-defaults-heading"
                className="text-[14px] font-semibold text-[var(--color-text)]"
              >
                {t("defaults.heading")}
              </h2>
              <p className="mt-1 text-[12px] text-[var(--color-muted)]">
                {t("defaults.description")}
              </p>
            </div>
          </div>

          <div className="mt-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
            {WORK_QUEUE_ROLES.map((role) => (
              <label
                key={role}
                className="flex items-center justify-between gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)]/50 px-3 py-2 text-[12px]"
              >
                <span className="font-medium text-[var(--color-text)]">{t(`role.${role}`)}</span>
                <select
                  aria-label={t(`role.${role}`)}
                  value={roleDraft[role]}
                  onChange={(e) =>
                    setRoleDraft((prev) => ({ ...prev, [role]: Number(e.target.value) }))
                  }
                  data-appmcp-hint={`Default priority for ${role}`}
                  title={t(`role.${role}`)}
                  className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-[12px] text-[var(--color-text)]"
                >
                  {PRIORITY_LEVELS.map((lvl) => (
                    <option key={lvl} value={lvl}>
                      {t(`priority.${lvl}`)}
                    </option>
                  ))}
                </select>
              </label>
            ))}

            <label className="flex items-center justify-between gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)]/50 px-3 py-2 text-[12px]">
              <span className="font-medium text-[var(--color-text)]">{t("role.system")}</span>
              <select
                aria-label={t("role.systemLong")}
                value={systemDraft}
                onChange={(e) => setSystemDraft(Number(e.target.value))}
                data-appmcp-hint="Default priority for system work"
                title={t("role.systemLong")}
                className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-[12px] text-[var(--color-text)]"
              >
                {PRIORITY_LEVELS.map((lvl) => (
                  <option key={lvl} value={lvl}>
                    {t(`priority.${lvl}`)}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--color-border)] pt-3">
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-[var(--color-muted)]">
              <span>{t("defaults.agingPrefix")}</span>
              <select
                aria-label={t("defaults.agingPrefix")}
                value={agingDraft}
                onChange={(e) => setAgingDraft(Number(e.target.value))}
                data-appmcp-hint="Aging interval in minutes"
                title={t("defaults.agingPrefix")}
                className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2 py-1 text-[12px] font-medium text-[var(--color-text)]"
              >
                {AGING_OPTIONS.map((mins) => (
                  <option key={mins} value={mins}>
                    {t("defaults.agingOption", { minutes: mins })}
                  </option>
                ))}
              </select>
              <span>{t("defaults.agingSuffix")}</span>
            </div>

            <div className="flex items-center gap-2">
              {defaultsDirty && (
                <button
                  type="button"
                  onClick={handleResetDefaults}
                  data-appmcp-hint="Reset unsaved role defaults"
                  title={t("defaults.cancel")}
                  className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1.5 text-[12px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)]"
                >
                  {t("defaults.cancel")}
                </button>
              )}
              <ActionButton
                type="button"
                disabled={!defaultsDirty}
                busyLabel={t("defaults.saving")}
                onAction={handleSaveDefaults}
                data-appmcp-hint="Save priority by role defaults"
                title={t("defaults.save")}
                className="rounded-xl bg-[var(--color-accent)] px-3.5 py-1.5 text-[12px] font-medium text-[var(--color-accent-fg)] hover:opacity-90 disabled:opacity-45"
              >
                {t("defaults.save")}
              </ActionButton>
            </div>
          </div>
        </section>
      )}

      {/* Footer note */}
      <p className="text-[11px] text-[var(--color-muted)]">
        {!isReadOnly ? `${t("footer.dynamicResources")} ` : ""}
        {updatedAgoSec < 2
          ? t("footer.updatedJustNow")
          : t("footer.updated", { seconds: updatedAgoSec })}
      </p>

      {/* Priority picker sheet (admin only) */}
      {!isReadOnly && priorityTarget && (
        <PrioritySheet
          unit={priorityTarget.unit}
          waiting={priorityTarget.waiting}
          rolePriority={data.role_priority}
          systemPriority={data.system_priority}
          onSave={handleSetPriority}
          onClose={() => setPriorityTarget(null)}
        />
      )}

      {/* Cancel confirmation dialog (admin only) */}
      {!isReadOnly && cancelTarget && (
        <ConfirmDialog
          title={
            cancelTarget.user
              ? t("cancel.title", { name: cancelTarget.user.name })
              : t("cancel.titleSystem")
          }
          body={cancelBody(cancelTarget)}
          confirmLabel={t("cancel.confirm")}
          cancelLabel={t("cancel.keep")}
          tone="danger"
          onConfirm={handleConfirmCancel}
          onCancel={() => setCancelTarget(null)}
        />
      )}
    </div>
  );
}
