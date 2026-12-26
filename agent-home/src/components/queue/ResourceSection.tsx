"use client";

import Link from "next/link";

import {
  displayUnitTitle,
  formatDuration,
  kindBadgeClass,
  priorityBadgeClass,
  resolveKindLabel,
  resolveResourceLabel,
  unitHref,
  waitedMinutes,
} from "@/components/queue/queue-helpers";
import { ActionButton } from "@/components/ui/ActionButton";
import { useT } from "@/i18n/client";
import type {
  WorkQueueResourceSnapshot,
  WorkQueueRunningUnit,
  WorkQueueWaitingUnit,
} from "@/types";

function LockIcon() {
  return (
    <svg
      width={12}
      height={12}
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

export interface ResourceSectionProps {
  resource: WorkQueueResourceSnapshot;
  isReadOnly: boolean;
  viewerId?: string | null;
  highlighted?: boolean;
  capacityDraft: number;
  capacityDirty: boolean;
  busyUnits: ReadonlySet<string>;
  onChangeCapacity: (resourceName: string, next: number) => void;
  onSaveCapacity: (resourceName: string) => Promise<void>;
  onOpenPriority: (unit: WorkQueueWaitingUnit, waiting: readonly WorkQueueWaitingUnit[]) => void;
  onOpenCancel: (unit: WorkQueueWaitingUnit) => void;
}

/**
 * One dynamic resource card on `/queue` (e.g. Model work, App builds, Web
 * capture, or any custom resource registered in `config.yaml`).
 *
 * Owner/admin sees per-resource `Runs at once` capacity controls, priority
 * selectors, and cancel actions. Members/viewers see a read-only view with
 * others' titles redacted and their own rows highlighted with a `You` badge.
 */
export function ResourceSection({
  resource,
  isReadOnly,
  viewerId,
  highlighted = false,
  capacityDraft,
  capacityDirty,
  busyUnits,
  onChangeCapacity,
  onSaveCapacity,
  onOpenPriority,
  onOpenCancel,
}: ResourceSectionProps) {
  const t = useT("queue");
  const label = resolveResourceLabel(resource, t);
  const allBusy = resource.counts.running >= resource.capacity && resource.capacity > 0;

  const isOwnUnit = (unit: WorkQueueRunningUnit | WorkQueueWaitingUnit): boolean => {
    if (!viewerId || !unit.user?.id) return false;
    return unit.user.id === viewerId;
  };

  const renderRoleBadge = (role: WorkQueueRunningUnit["role"]) => (
    <span className="inline-flex shrink-0 items-center rounded-md border border-[var(--color-border)] bg-[var(--color-surface-2)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--color-muted)]">
      {role ? t(`role.${role}`) : t("role.system")}
    </span>
  );

  return (
    <section
      id={resource.name}
      data-component="WorkQueueResourceSection"
      data-resource={resource.name}
      aria-labelledby={`queue-resource-${resource.name}`}
      className={`scroll-mt-20 rounded-2xl border bg-[var(--color-surface)] p-4 transition-colors ${
        highlighted
          ? "border-[var(--color-accent)] ring-1 ring-[var(--color-accent)]/40"
          : "border-[var(--color-border)]"
      }`}
    >
      {/* Resource header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2
            id={`queue-resource-${resource.name}`}
            className="text-[15px] font-semibold text-[var(--color-text)] sm:text-[16px]"
          >
            {label}
          </h2>
          <span
            className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums ${
              allBusy
                ? "border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] text-[var(--color-warn-text)]"
                : "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-muted)]"
            }`}
          >
            <span className="hidden sm:inline">
              {t("running.slots", {
                running: resource.counts.running,
                capacity: resource.capacity,
              })}
            </span>
            <span className="sm:hidden">
              {allBusy
                ? t("running.slotsBusyPhone", {
                    running: resource.counts.running,
                    capacity: resource.capacity,
                  })
                : t("running.slots", {
                    running: resource.counts.running,
                    capacity: resource.capacity,
                  })}
            </span>
          </span>
          {resource.counts.waiting > 0 && (
            <span className="inline-flex items-center rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2 py-0.5 text-[11px] font-medium tabular-nums text-[var(--color-muted)]">
              {t("resource.waitingCount", { count: resource.counts.waiting })}
            </span>
          )}
        </div>

        {/* Right header control: per-resource Runs at once (admin) or Read-only badge (member/viewer) */}
        {!isReadOnly ? (
          <div
            data-component="ResourceCapacityControl"
            data-resource={resource.name}
            className="flex w-full items-center justify-between gap-2 sm:w-auto sm:justify-end"
          >
            <span className="text-[11px] font-medium text-[var(--color-muted)]">
              <span className="hidden sm:inline">{t("summary.runsAtOnceColon")}</span>
              <span className="sm:hidden">{t("summary.runsAtOnce")}</span>
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => onChangeCapacity(resource.name, Math.max(1, capacityDraft - 1))}
                disabled={capacityDraft <= 1}
                aria-label={t("summary.decreaseResourceCapacity", { resource: label })}
                data-appmcp-hint={`Decrease runs at once for ${label}`}
                title={t("summary.decreaseResourceCapacity", { resource: label })}
                className="flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[14px] font-medium text-[var(--color-text)] hover:opacity-90 disabled:opacity-40"
              >
                −
              </button>
              <span
                data-testid={`capacity-value-${resource.name}`}
                className="min-w-[1.5rem] text-center text-[13px] font-semibold tabular-nums text-[var(--color-text)]"
              >
                {capacityDraft}
              </span>
              <button
                type="button"
                onClick={() => onChangeCapacity(resource.name, Math.min(20, capacityDraft + 1))}
                disabled={capacityDraft >= 20}
                aria-label={t("summary.increaseResourceCapacity", { resource: label })}
                data-appmcp-hint={`Increase runs at once for ${label}`}
                title={t("summary.increaseResourceCapacity", { resource: label })}
                className="flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[14px] font-medium text-[var(--color-text)] hover:opacity-90 disabled:opacity-40"
              >
                +
              </button>
              <ActionButton
                type="button"
                disabled={!capacityDirty}
                busyLabel={t("summary.saving")}
                onAction={() => onSaveCapacity(resource.name)}
                data-appmcp-hint={`Save capacity for ${label}`}
                title={t("summary.saveResource", { resource: label })}
                className="rounded-lg bg-[var(--color-accent)] px-2.5 py-1 text-[11px] font-semibold text-[var(--color-accent-fg)] hover:opacity-90 disabled:opacity-45"
              >
                {t("summary.save")}
              </ActionButton>
            </div>
          </div>
        ) : (
          <span className="hidden items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--color-muted)] sm:inline-flex">
            <LockIcon />
            {t("readOnly.badge")}
          </span>
        )}
      </div>

      {/* Empty resource (neither running nor waiting) */}
      {resource.running.length === 0 && resource.waiting.length === 0 ? (
        <p className="mt-3 rounded-xl border border-dashed border-[var(--color-border)] bg-[var(--color-bg)]/40 px-3 py-2.5 text-[12px] text-[var(--color-muted)]">
          {t("resource.idle")}
        </p>
      ) : (
        <div className="mt-3.5 space-y-4">
          {/* Running now subsection */}
          {resource.running.length > 0 && (
            <div>
              <div className="mb-2 hidden text-[10px] font-semibold uppercase tracking-wider text-[var(--color-muted)] sm:block">
                {t("running.sectionHeading", { count: resource.running.length })}
              </div>

              {/* Desktop rows */}
              <div className="hidden divide-y divide-[var(--color-border)] overflow-hidden rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)]/50 sm:block">
                {resource.running.map((unit) => {
                  const own = isReadOnly && isOwnUnit(unit);
                  const { text: titleText, redacted } = displayUnitTitle(unit, t);
                  const kindLabel = resolveKindLabel(unit.kind, t);
                  const who = unit.user?.name ?? t("who.system");
                  const href = unitHref(unit.ref, unit.profile);
                  return (
                    <div
                      key={unit.id}
                      data-testid={`running-row-${unit.id}`}
                      data-own={own ? "true" : undefined}
                      className={`flex items-center justify-between gap-3 px-3 py-2.5 ${
                        own ? "bg-[var(--color-accent)]/10" : ""
                      }`}
                    >
                      <div className="flex min-w-0 flex-1 items-center gap-2">
                        <span
                          className={`inline-flex shrink-0 items-center rounded-md px-2 py-0.5 text-[10px] font-medium ${kindBadgeClass(
                            unit.kind,
                          )}`}
                        >
                          {kindLabel}
                        </span>
                        <span
                          className={`truncate text-[12.5px] ${
                            redacted
                              ? "font-normal text-[var(--color-muted)]"
                              : "font-medium text-[var(--color-text)]"
                          }`}
                        >
                          {titleText}
                        </span>
                        {own && (
                          <span className="inline-flex shrink-0 items-center rounded-full bg-[var(--color-accent)]/20 px-2 py-0.5 text-[10px] font-semibold text-[var(--color-accent)]">
                            {t("readOnly.you")}
                          </span>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-2.5">
                        <span className="text-[12px] font-medium text-[var(--color-text)]">
                          {who}
                        </span>
                        {renderRoleBadge(unit.role)}
                        <span className="inline-flex items-center gap-1 rounded-full bg-[var(--color-success)]/15 px-2 py-0.5 text-[10px] font-medium text-[var(--color-success)]">
                          <span
                            aria-hidden="true"
                            className="h-1.5 w-1.5 rounded-full bg-[var(--color-success)]"
                          />
                          {t("running.status")}
                        </span>
                        <span className="min-w-[3.2rem] text-right text-[11px] tabular-nums text-[var(--color-muted)]">
                          {formatDuration(unit.running_s)}
                        </span>
                        {href && (
                          <Link
                            href={href}
                            data-appmcp-hint={`Open ${titleText}`}
                            title={t("waiting.open")}
                            className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)]"
                          >
                            {t("waiting.open")}
                          </Link>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Mobile cards */}
              <div className="space-y-2 sm:hidden">
                {resource.running.map((unit) => {
                  const own = isReadOnly && isOwnUnit(unit);
                  const { text: titleText, redacted } = displayUnitTitle(unit, t);
                  const kindLabel = resolveKindLabel(unit.kind, t);
                  const who = unit.user?.name ?? t("who.system");
                  const roleLabel = unit.role ? t(`role.${unit.role}`) : t("role.system");
                  const href = unitHref(unit.ref, unit.profile);
                  return (
                    <div
                      key={unit.id}
                      data-testid={`running-card-${unit.id}`}
                      data-own={own ? "true" : undefined}
                      className={`rounded-xl border p-3 ${
                        own
                          ? "border-[var(--color-accent)]/45 bg-[var(--color-accent)]/10"
                          : "border-[var(--color-border)] bg-[var(--color-bg)]/50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="inline-flex items-center gap-1 rounded-full bg-[var(--color-success)]/15 px-2 py-0.5 text-[10px] font-medium text-[var(--color-success)]">
                            <span
                              aria-hidden="true"
                              className="h-1.5 w-1.5 rounded-full bg-[var(--color-success)]"
                            />
                            {t("running.status")}
                          </span>
                          <span
                            className={`inline-flex items-center rounded-md px-2 py-0.5 text-[10px] font-medium ${kindBadgeClass(
                              unit.kind,
                            )}`}
                          >
                            {kindLabel}
                          </span>
                          {own && (
                            <span className="inline-flex items-center rounded-full bg-[var(--color-accent)]/20 px-1.5 py-0.5 text-[9.5px] font-semibold text-[var(--color-accent)]">
                              {t("readOnly.you")}
                            </span>
                          )}
                        </div>
                        <span className="shrink-0 text-[10.5px] tabular-nums text-[var(--color-muted)]">
                          {formatDuration(unit.running_s)}
                        </span>
                      </div>
                      <p
                        className={`mt-1.5 text-[12.5px] leading-snug ${
                          redacted
                            ? "font-normal text-[var(--color-muted)]"
                            : "font-semibold text-[var(--color-text)]"
                        }`}
                      >
                        {href ? (
                          <Link
                            href={href}
                            data-appmcp-hint={`Open ${titleText}`}
                            className="hover:underline"
                          >
                            {titleText}
                          </Link>
                        ) : (
                          titleText
                        )}
                      </p>
                      <p className="mt-1 text-[11px] text-[var(--color-muted)]">
                        {who} · {roleLabel}
                      </p>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Waiting subsection */}
          {resource.waiting.length > 0 && (
            <div>
              <div className="mb-2 hidden text-[10px] font-semibold uppercase tracking-wider text-[var(--color-muted)] sm:block">
                {t("waiting.sectionHeading", { count: resource.waiting.length })}
              </div>

              {/* Desktop rows */}
              <div className="hidden divide-y divide-[var(--color-border)] overflow-hidden rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)]/50 sm:block">
                {resource.waiting.map((unit) => {
                  const own = isReadOnly && isOwnUnit(unit);
                  const { text: titleText, redacted } = displayUnitTitle(unit, t);
                  const kindLabel = resolveKindLabel(unit.kind, t);
                  const who = unit.user?.name ?? t("who.system");
                  const href = unitHref(unit.ref, unit.profile);
                  const isBusy = busyUnits.has(unit.id);
                  const minutes = waitedMinutes(unit.waited_s);
                  return (
                    <div
                      key={unit.id}
                      data-testid={`waiting-row-${unit.id}`}
                      data-own={own ? "true" : undefined}
                      className={`flex items-center justify-between gap-3 px-3 py-2.5 ${
                        own ? "bg-[var(--color-accent)]/10" : ""
                      }`}
                    >
                      <div className="flex min-w-0 flex-1 items-start gap-2">
                        <span className="mt-0.5 min-w-[1.6rem] shrink-0 text-[12px] font-bold tabular-nums text-[var(--color-warn-text)]">
                          #{unit.position}
                        </span>
                        <span
                          className={`mt-0.5 inline-flex shrink-0 items-center rounded-md px-2 py-0.5 text-[10px] font-medium ${kindBadgeClass(
                            unit.kind,
                          )}`}
                        >
                          {kindLabel}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span
                              className={`truncate text-[12.5px] ${
                                redacted
                                  ? "font-normal text-[var(--color-muted)]"
                                  : "font-medium text-[var(--color-text)]"
                              }`}
                            >
                              {titleText}
                            </span>
                            {own && (
                              <span className="inline-flex shrink-0 items-center rounded-full bg-[var(--color-accent)]/20 px-2 py-0.5 text-[10px] font-semibold text-[var(--color-accent)]">
                                {t("readOnly.you")}
                              </span>
                            )}
                          </div>
                          {unit.aged_levels > 0 && (
                            <p className="mt-0.5 text-[10.5px] text-[var(--color-warn-text)]">
                              {isReadOnly
                                ? t("waiting.agedReadOnly", { minutes })
                                : t("waiting.aged", { base: unit.priority, minutes })}
                            </p>
                          )}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        <span className="text-[12px] font-medium text-[var(--color-text)]">
                          {who}
                        </span>
                        {renderRoleBadge(unit.role)}
                        {!isReadOnly && (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => onOpenPriority(unit, resource.waiting)}
                            aria-label={t("priority.changeLabel", { title: titleText })}
                            data-appmcp-hint={`Change priority for ${titleText}`}
                            title={t("priority.changeLabel", { title: titleText })}
                            className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition hover:opacity-90 disabled:opacity-50 ${priorityBadgeClass(
                              unit.effective_priority,
                            )}`}
                          >
                            <span>{t(`priority.${unit.effective_priority}`)}</span>
                            <span aria-hidden="true" className="text-[10px]">
                              ▾
                            </span>
                          </button>
                        )}
                        <span className="min-w-[4.5rem] text-right text-[11px] tabular-nums text-[var(--color-muted)]">
                          {t("waiting.waitedMeta", { duration: formatDuration(unit.waited_s) })}
                        </span>
                        {href && (
                          <Link
                            href={href}
                            data-appmcp-hint={`Open ${titleText}`}
                            title={t("waiting.open")}
                            className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text)] hover:bg-[var(--color-surface-2)]"
                          >
                            {t("waiting.open")}
                          </Link>
                        )}
                        {!isReadOnly && (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => onOpenCancel(unit)}
                            data-appmcp-hint={`Cancel ${titleText}`}
                            title={t("waiting.cancel")}
                            className="rounded-lg border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-2.5 py-1 text-[11px] font-medium text-[var(--color-danger)] hover:bg-[var(--color-danger)]/20 disabled:opacity-50"
                          >
                            {isBusy ? t("waiting.cancelling") : t("waiting.cancel")}
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Mobile cards */}
              <div className="space-y-2 sm:hidden">
                {resource.waiting.map((unit) => {
                  const own = isReadOnly && isOwnUnit(unit);
                  const { text: titleText, redacted } = displayUnitTitle(unit, t);
                  const kindLabel = resolveKindLabel(unit.kind, t);
                  const who = unit.user?.name ?? t("who.system");
                  const roleLabel = unit.role ? t(`role.${unit.role}`) : t("role.system");
                  const href = unitHref(unit.ref, unit.profile);
                  const isBusy = busyUnits.has(unit.id);
                  const minutes = waitedMinutes(unit.waited_s);
                  return (
                    <div
                      key={unit.id}
                      data-testid={`waiting-card-${unit.id}`}
                      data-own={own ? "true" : undefined}
                      className={`rounded-xl border p-3 ${
                        own
                          ? "border-[var(--color-accent)]/45 bg-[var(--color-accent)]/10"
                          : "border-[var(--color-border)] bg-[var(--color-bg)]/50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-[11px] font-bold tabular-nums text-[var(--color-warn-text)]">
                            #{unit.position}
                          </span>
                          <span
                            className={`inline-flex items-center rounded-md px-2 py-0.5 text-[10px] font-medium ${kindBadgeClass(
                              unit.kind,
                            )}`}
                          >
                            {kindLabel}
                          </span>
                          {own && (
                            <span className="inline-flex items-center rounded-full bg-[var(--color-accent)]/20 px-1.5 py-0.5 text-[9.5px] font-semibold text-[var(--color-accent)]">
                              {t("readOnly.you")}
                            </span>
                          )}
                        </div>
                        <span className="shrink-0 text-[10.5px] tabular-nums text-[var(--color-muted)]">
                          {t("waiting.waitedMeta", { duration: formatDuration(unit.waited_s) })}
                        </span>
                      </div>
                      <p
                        className={`mt-1.5 text-[12.5px] leading-snug ${
                          redacted
                            ? "font-normal text-[var(--color-muted)]"
                            : "font-semibold text-[var(--color-text)]"
                        }`}
                      >
                        {href ? (
                          <Link
                            href={href}
                            data-appmcp-hint={`Open ${titleText}`}
                            className="hover:underline"
                          >
                            {titleText}
                          </Link>
                        ) : (
                          titleText
                        )}
                      </p>
                      <p className="mt-1 text-[11px] text-[var(--color-muted)]">
                        {who} · {roleLabel}
                      </p>
                      {unit.aged_levels > 0 && (
                        <p className="mt-1 text-[10.5px] text-[var(--color-warn-text)]">
                          {isReadOnly
                            ? t("waiting.agedReadOnlyPhone", { minutes })
                            : t("waiting.aged", { base: unit.priority, minutes })}
                        </p>
                      )}
                      {!isReadOnly && (
                        <div className="mt-2.5 flex items-center justify-between gap-2">
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => onOpenPriority(unit, resource.waiting)}
                            aria-label={t("priority.changeLabel", { title: titleText })}
                            data-appmcp-hint={`Change priority for ${titleText}`}
                            title={t("priority.changeLabel", { title: titleText })}
                            className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition hover:opacity-90 disabled:opacity-50 ${priorityBadgeClass(
                              unit.effective_priority,
                            )}`}
                          >
                            <span>{t(`priority.${unit.effective_priority}`)}</span>
                            <span aria-hidden="true" className="text-[10px]">
                              ▾
                            </span>
                          </button>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => onOpenCancel(unit)}
                            data-appmcp-hint={`Cancel ${titleText}`}
                            title={t("waiting.cancel")}
                            className="rounded-lg border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-3 py-1 text-[11px] font-medium text-[var(--color-danger)] hover:bg-[var(--color-danger)]/20 disabled:opacity-50"
                          >
                            {isBusy ? t("waiting.cancelling") : t("waiting.cancel")}
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
