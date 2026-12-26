"use client";

import { useRef, useState, type ReactNode } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import { QueueChip } from "@/components/queue/QueueChip";
import { useT } from "@/i18n/client";
import { cloneSourceOfTool } from "@/lib/clone/provenance";
import type {
  CloneReviewData,
  CloneSourceRef,
  ProjectLinkedApp,
  QueuePositionRef,
  Tool,
  WorkQueueMyPosition,
} from "@/types";

import { AppKindIcon, AppKindPill, type ResolvedAppKind } from "./AppKindBadge";
import { CloneReviewPanel } from "./CloneReviewPanel";
import { MakeItLiveDialog, type LiveVisibility } from "./MakeItLiveDialog";
import { QueuePositionChip } from "./QueuePositionChip";

export type AppCardState =
  | "preview"
  | "asleep"
  | "archived"
  | "making_live"
  | "live"
  | "approval_pending"
  | "failed";

/** Normalized app data accepted by AppCard across Tools, Project Outputs, Needs You, and Chat. */
export interface AppCardItem {
  name: string;
  display_name?: string | null;
  app_kind?: ResolvedAppKind | null;
  url?: string | null;
  preview_path?: string | null;
  live_path?: string | null;
  state?: "preview" | "live" | "asleep" | "archived" | null;
  preview_only?: boolean;
  preview_opened_at?: string | null;
  can_promote?: boolean;
  icon?: string | null;
  icon_color?: string | null;
  icon_source?: string | null;
  icon_asset_id?: string | null;
  visibility?: string | null;
  clone_source?: CloneSourceRef | null;
  queue_position?: QueuePositionRef | null;
  clone_review?: CloneReviewData | null;
}

export interface PromoteResult {
  ok?: boolean;
  tool_name?: string;
  status?: string;
  approval_status?: string;
  pending_approval?: boolean;
  approval_ref?: string | null;
  detail?: string | null;
}

export function isApprovalPending(data: PromoteResult | null | undefined): boolean {
  if (!data) return false;
  if (data.pending_approval === true) return true;
  if (data.status === "pending_approval" || data.approval_status === "pending") return true;
  if (data.ok === false && Boolean(data.approval_ref)) return true;
  return false;
}

export function itemFromTool(tool: Tool, canPromote = true): AppCardItem {
  const appKind: ResolvedAppKind =
    tool.app_kind === "external" || tool.hosting === "external" || tool.kind === "external"
      ? "external"
      : "internal";
  return {
    name: tool.name,
    display_name: tool.display_name,
    app_kind: appKind,
    url: tool.public_url ?? null,
    preview_path: tool.preview_path ?? `/apps-dev/${encodeURIComponent(tool.name)}/`,
    live_path: tool.live_path ?? (tool.preview_only ? null : tool.mode === "prod" ? `/apps/${encodeURIComponent(tool.name)}/` : null),
    state: tool.state ?? (tool.preview_only ? "preview" : tool.mode === "prod" ? "live" : "preview"),
    preview_only: tool.preview_only,
    preview_opened_at: tool.preview_opened_at,
    can_promote: appKind === "internal" ? canPromote : false,
    icon: tool.icon,
    icon_color: tool.icon_color,
    icon_source: tool.icon_source,
    icon_asset_id: tool.icon_asset_id,
    visibility: tool.visibility,
    clone_source: cloneSourceOfTool(tool),
    queue_position: tool.queue_position ?? null,
    clone_review: tool.clone_review ?? null,
  };
}

export function itemFromLinkedApp(app: ProjectLinkedApp): AppCardItem {
  const appKind: ResolvedAppKind =
    app.app_kind === "external" || app.hosting === "external" || app.link_kind === "external_app"
      ? "external"
      : "internal";
  return {
    name: app.name,
    display_name: app.display_name,
    app_kind: appKind,
    url: app.url ?? null,
    preview_path: app.preview_path ?? (appKind === "internal" ? `/apps-dev/${encodeURIComponent(app.name)}/` : null),
    live_path: app.live_path,
    state: app.state,
    preview_only: appKind === "internal" && !app.live_path && app.state !== "live" && app.state !== "archived",
    preview_opened_at: app.preview_opened_at,
    can_promote: appKind === "internal" ? app.can_promote : false,
    clone_source: app.clone_source ?? null,
    queue_position: app.queue_position ?? null,
    clone_review: app.clone_review ?? null,
  };
}

function initialCardState(item: AppCardItem): "preview" | "asleep" | "archived" | "live" {
  if (item.state === "archived") return "archived";
  if (item.state === "live" || Boolean(item.live_path)) return "live";
  if (item.state === "asleep") return "asleep";
  return "preview";
}

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]";

const PRIMARY_BTN = `inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95 disabled:cursor-default disabled:opacity-60 ${FOCUS_RING}`;

const SECONDARY_BTN = `inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40 disabled:cursor-default disabled:opacity-50 ${FOCUS_RING}`;

function ExternalIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
      <polyline points="15 3 21 3 21 9" />
      <line x1="10" y1="14" x2="21" y2="3" />
    </svg>
  );
}

function PromoteIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M12 19V5M5 12l7-7 7 7" />
      <path d="M5 19h14" />
    </svg>
  );
}

function MoonIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
    </svg>
  );
}

function CheckCircleIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <circle cx="12" cy="12" r="10" />
      <polyline points="9 12 11 14 15 10" />
    </svg>
  );
}

function AlertCircleIcon() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <circle cx="12" cy="12" r="10" />
      <line x1="12" y1="8" x2="12" y2="12" />
      <line x1="12" y1="16" x2="12.01" y2="16" />
    </svg>
  );
}

function SpinnerIcon() {
  return (
    <span
      aria-hidden="true"
      className="inline-block h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent"
    />
  );
}

function RetryIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <polyline points="23 4 23 10 17 10" />
      <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
    </svg>
  );
}

/**
 * One reusable App Card across Tools, Project Outputs, Needs You, and Chat.
 * Supports `full` and `compact` variants and all lifecycle states:
 * preview, asleep, making_live, live, approval_pending, and failed (+ retry).
 */
export function AppCard({
  item,
  variant = "full",
  stateOverride,
  errorOverride,
  queuePositions,
  onOpenPreview,
  onPromoted,
  extraActions,
  skipRefresh = false,
  fetchImpl,
}: {
  item: AppCardItem;
  variant?: "full" | "compact";
  /** Optional controlled state (useful for previews and deterministic tests). */
  stateOverride?: AppCardState;
  errorOverride?: string | null;
  /** Optional waiting queue entries for this app (e.g. App builds / Web capture). */
  queuePositions?: readonly WorkQueueMyPosition[];
  /** Called when the user clicks Open preview / Wake & open preview. */
  onOpenPreview?: (item: AppCardItem) => void;
  /** Called after Make it live succeeds (live or approval_pending). */
  onPromoted?: (item: AppCardItem, result: PromoteResult) => void;
  /** Extra trailing controls in the action row (e.g. "Not now" in Needs You). */
  extraActions?: ReactNode;
  /** Skip router.refresh() after promote (e.g. Needs You refreshes its own feed). */
  skipRefresh?: boolean;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("tools");
  const promote = useProjectAction<PromoteResult>(fetchImpl);
  const visibilityAction = useProjectAction(fetchImpl);
  const enableAction = useProjectAction(fetchImpl);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [localOutcome, setLocalOutcome] = useState<"live" | "approval_pending" | null>(null);
  const [approvalMessage, setApprovalMessage] = useState<string | null>(null);
  const [lastVisibility, setLastVisibility] = useState<LiveVisibility>("private");
  const promotedDataRef = useRef<PromoteResult | null>(null);
  const visibilityDoneRef = useRef<LiveVisibility | null>(null);

  const displayName = item.display_name?.trim() || item.name;
  const previewPath = item.preview_path ?? `/apps-dev/${encodeURIComponent(item.name)}/`;
  const targetLivePath = item.live_path ?? `/apps/${encodeURIComponent(item.name)}/`;
  const canPromote = item.can_promote !== false;

  const activeError = promote.error ?? visibilityAction.error ?? enableAction.error;
  const anyPending =
    promote.phase === "pending" ||
    visibilityAction.phase === "pending" ||
    enableAction.phase === "pending";

  const derivedState: AppCardState = stateOverride
    ? stateOverride
    : anyPending
      ? "making_live"
      : activeError
        ? "failed"
        : localOutcome === "live"
          ? "live"
          : localOutcome === "approval_pending"
            ? "approval_pending"
            : initialCardState(item);

  const errorText = errorOverride ?? activeError;
  const isBusy =
    derivedState === "making_live" ||
    promote.busy ||
    visibilityAction.busy ||
    enableAction.busy;

  const runPromote = async (visibility: LiveVisibility) => {
    setLastVisibility(visibility);
    setConfirmOpen(false);
    let promoteData = promotedDataRef.current;
    if (!promoteData) {
      const res = await promote.run(`/api/tools/apps/${encodeURIComponent(item.name)}/promote`, {
        method: "POST",
        body: { mode: "dev" },
        skipRefresh: true,
      });
      if (!res?.ok) return;
      promoteData = res.data ?? {};
      if (isApprovalPending(promoteData)) {
        setLocalOutcome("approval_pending");
        setApprovalMessage(promoteData.detail ?? null);
        onPromoted?.(item, promoteData);
        return;
      }
      promotedDataRef.current = promoteData;
    }
    if (visibilityDoneRef.current !== visibility) {
      const visRes = await visibilityAction.run(
        `/api/tools/apps/${encodeURIComponent(item.name)}/visibility`,
        {
          method: "PUT",
          body: { visibility, mode: "prod" },
          skipRefresh: true,
        },
      );
      if (!visRes?.ok) return;
      visibilityDoneRef.current = visibility;
    }
    const enableRes = await enableAction.run(
      `/api/tools/apps/${encodeURIComponent(item.name)}/enabled`,
      {
        method: "POST",
        body: { enabled: true, mode: "prod" },
        skipRefresh,
      },
    );
    if (!enableRes?.ok) return;
    setLocalOutcome("live");
    onPromoted?.(item, promoteData);
  };

  const retryPromote = async () => {
    await runPromote(lastVisibility);
  };

  const resolvedKind: ResolvedAppKind = item.app_kind === "external" ? "external" : "internal";
  const iconPx = variant === "compact" ? 40 : 44;

  const dotClass =
    derivedState === "live"
      ? "bg-[var(--color-success)]"
      : derivedState === "making_live" || derivedState === "approval_pending"
        ? "bg-[var(--color-warn)]"
        : derivedState === "failed"
          ? "bg-[var(--color-danger)]"
          : derivedState === "asleep" || derivedState === "archived"
            ? "bg-[var(--color-muted)]"
            : "bg-[var(--color-accent)]";

  const cardBorder =
    derivedState === "live"
      ? "border-[var(--color-success)]/45"
      : derivedState === "failed"
        ? "border-[var(--color-danger)]/45"
        : "border-[var(--color-border)]";

  const pathLine =
    resolvedKind === "external" && item.url
      ? item.url
      : derivedState === "live"
        ? t("appCard.liveAddress", { path: targetLivePath })
        : t("appCard.previewAddress", { path: previewPath });

  return (
    <div
      data-component="AppCard"
      data-variant={variant}
      data-state={derivedState}
      data-app-kind={resolvedKind}
      data-app-name={item.name}
      className={`flex flex-col gap-3 rounded-2xl border bg-[var(--color-surface)] ${cardBorder} ${
        variant === "compact" ? "p-3" : "p-4"
      }`}
    >
      <div className="flex items-start gap-3">
        <AppKindIcon
          name={item.name}
          displayName={displayName}
          kind={resolvedKind}
          icon={item.icon}
          iconColor={item.icon_color}
          iconSource={item.icon_source}
          iconAssetId={item.icon_asset_id}
          size={iconPx}
          dotClass={dotClass}
        />

        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="truncate text-sm font-semibold text-[var(--color-fg)]">{displayName}</span>
            <AppKindPill kind={resolvedKind} />
            {derivedState === "preview" ? (
              <span
                data-testid="app-state-pill"
                className="inline-flex items-center gap-1 rounded-full border border-[var(--color-accent)]/40 bg-[var(--color-accent)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-accent)]"
              >
                {t("appCard.statePreview")}
              </span>
            ) : null}
            {derivedState === "asleep" ? (
              <span
                data-testid="app-state-pill"
                className="inline-flex items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-0.5 text-xs font-medium text-[var(--color-muted)]"
              >
                <MoonIcon />
                {t("appCard.stateAsleep")}
              </span>
            ) : null}
            {derivedState === "archived" ? (
              <span
                data-testid="app-state-pill"
                className="inline-flex items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-0.5 text-xs font-medium text-[var(--color-muted)]"
              >
                {t("appCard.stateArchived")}
              </span>
            ) : null}
            {derivedState === "making_live" ? (
              <span
                data-testid="app-state-pill"
                className="inline-flex items-center gap-1 rounded-full border border-[var(--color-warn)]/40 bg-[var(--color-warn)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-warn-text)]"
              >
                <SpinnerIcon />
                {t("appCard.makingLive")}
              </span>
            ) : null}
            {derivedState === "approval_pending" ? (
              <span
                data-testid="app-state-pill"
                className="inline-flex items-center gap-1 rounded-full border border-[var(--color-warn)]/40 bg-[var(--color-warn)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-warn-text)]"
              >
                <AlertCircleIcon />
                {t("appCard.stateApprovalPending")}
              </span>
            ) : null}
            {derivedState === "live" ? (
              <span
                data-testid="app-state-pill"
                className="inline-flex items-center gap-1 rounded-full border border-[var(--color-success)]/40 bg-[var(--color-success)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-success)]"
              >
                <CheckCircleIcon />
                {t("appCard.stateLive")}
              </span>
            ) : null}
            {derivedState === "failed" ? (
              <span
                data-testid="app-state-pill"
                className="inline-flex items-center gap-1 rounded-full border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-danger)]"
              >
                <AlertCircleIcon />
                {t("appCard.stateFailed")}
              </span>
            ) : null}
          </div>
          <p className="mt-0.5 break-all text-xs text-[var(--color-muted)]">{pathLine}</p>
          {item.clone_source?.site ? (
            <p
              data-testid="app-cloned-from"
              className="mt-1 truncate text-xs text-[var(--color-muted)]"
            >
              {t("clone.clonedFrom", { site: item.clone_source.site })}
            </p>
          ) : null}
          {queuePositions && queuePositions.length > 0 ? (
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              {queuePositions.map((pos) => (
                <QueueChip
                  key={pos.id}
                  position={pos.position}
                  resource={pos.resource}
                  resourceLabel={pos.resource_label}
                  resourceLabelKey={pos.resource_label_key}
                  size={variant === "compact" ? "sm" : "md"}
                />
              ))}
            </div>
          ) : item.queue_position ? (
            <div className="mt-1.5">
              <QueuePositionChip queue={item.queue_position} />
            </div>
          ) : null}
        </div>
      </div>

      {derivedState === "asleep" && variant === "full" ? (
        <div className="flex items-start gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/70 px-3 py-2.5 text-xs text-[var(--color-muted)]">
          <span className="mt-0.5 shrink-0">
            <MoonIcon />
          </span>
          <span>{t("appCard.asleepNotice")}</span>
        </div>
      ) : null}

      {derivedState === "making_live" ? (
        <div className="flex flex-col gap-2" role="status" aria-live="polite">
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--color-surface-2)]">
            <div className="h-full w-3/5 animate-pulse rounded-full bg-[var(--color-accent)]" />
          </div>
          <p className="text-xs text-[var(--color-muted)]">{t("appCard.makingLiveDetail")}</p>
        </div>
      ) : null}

      {derivedState === "approval_pending" ? (
        <div
          role="status"
          className="flex items-start gap-2 rounded-xl border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-3 py-2.5 text-xs text-[var(--color-warn-text)]"
        >
          <span className="mt-0.5 shrink-0">
            <AlertCircleIcon />
          </span>
          <span>{approvalMessage || t("appCard.approvalPendingNotice")}</span>
        </div>
      ) : null}

      {derivedState === "failed" ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-3 py-2.5 text-xs text-[var(--color-danger)]"
        >
          <span className="mt-0.5 shrink-0">
            <AlertCircleIcon />
          </span>
          <span>{errorText || t("appCard.failedFallback")}</span>
        </div>
      ) : null}

      {item.clone_review && variant === "full" ? (
        <CloneReviewPanel review={item.clone_review} />
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        {derivedState === "archived" ? null : derivedState === "live" ? (
          <>
            <a
              href={targetLivePath}
              target="_blank"
              rel="noopener noreferrer"
              data-action="open-live-app"
              data-appmcp-hint={`Open live app ${displayName}`}
              className={PRIMARY_BTN}
            >
              <ExternalIcon />
              {t("appCard.openLive")}
            </a>
            {previewPath ? (
              <a
                href={previewPath}
                target="_blank"
                rel="noopener noreferrer"
                data-action="open-preview"
                data-appmcp-hint={`Open preview of ${displayName}`}
                onClick={() => onOpenPreview?.(item)}
                className={SECONDARY_BTN}
              >
                <ExternalIcon />
                {t("appCard.openPreview")}
              </a>
            ) : null}
          </>
        ) : derivedState === "making_live" ? (
          <>
            <button
              type="button"
              disabled
              data-action="making-live"
              data-appmcp-hint="Making this app live"
              className={PRIMARY_BTN}
            >
              <SpinnerIcon />
              {t("appCard.makingLive")}
            </button>
            <button
              type="button"
              disabled
              data-action="open-preview"
              data-appmcp-hint="Open preview is disabled while making live"
              className={SECONDARY_BTN}
            >
              <ExternalIcon />
              {t("appCard.openPreview")}
            </button>
          </>
        ) : derivedState === "failed" ? (
          <>
            <button
              type="button"
              disabled={isBusy}
              data-action="retry-make-live"
              data-appmcp-hint={`Retry making ${displayName} live`}
              onClick={() => void retryPromote()}
              className={PRIMARY_BTN}
            >
              <RetryIcon />
              {t("appCard.tryAgain")}
            </button>
            <a
              href={previewPath}
              target="_blank"
              rel="noopener noreferrer"
              data-action="open-preview"
              data-appmcp-hint={`Open preview of ${displayName}`}
              onClick={() => onOpenPreview?.(item)}
              className={SECONDARY_BTN}
            >
              <ExternalIcon />
              {t("appCard.openPreview")}
            </a>
          </>
        ) : (
          <>
            <a
              href={previewPath}
              target="_blank"
              rel="noopener noreferrer"
              data-action="open-preview"
              data-appmcp-hint={
                derivedState === "asleep"
                  ? `Wake and open preview of ${displayName}`
                  : `Open preview of ${displayName}`
              }
              onClick={() => onOpenPreview?.(item)}
              className={PRIMARY_BTN}
            >
              <ExternalIcon />
              {derivedState === "asleep" ? t("appCard.wakeAndOpen") : t("appCard.openPreview")}
            </a>
            {canPromote && derivedState !== "approval_pending" ? (
              <button
                type="button"
                disabled={isBusy}
                data-action="make-it-live"
                data-appmcp-hint={`Review and make ${displayName} live`}
                onClick={() => setConfirmOpen(true)}
                className={SECONDARY_BTN}
              >
                <PromoteIcon />
                {t("actions.promote")}
              </button>
            ) : null}
          </>
        )}
        {extraActions}
      </div>

      {confirmOpen ? (
        <MakeItLiveDialog
          target={{
            name: item.name,
            displayName,
            previewPath,
            livePath: targetLivePath,
            icon: item.icon,
            iconColor: item.icon_color,
            iconSource: item.icon_source,
            iconAssetId: item.icon_asset_id,
            initialVisibility: item.visibility === "shared" ? "shared" : "private",
          }}
          busy={isBusy}
          onConfirm={(vis) => void runPromote(vis)}
          onClose={() => setConfirmOpen(false)}
        />
      ) : null}
    </div>
  );
}
