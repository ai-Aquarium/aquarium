"use client";

import type { ReactNode } from "react";

import {
  ArrowLeftRightIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  PanelLeftIcon,
  PanelRightIcon,
} from "@/components/ui/icons";

import type { PanelSize } from "./useThreePanels";

export type { PanelSize } from "./useThreePanels";

/** Three-state size + setter for one desktop side panel. */
export interface PanelState {
  size: PanelSize;
  onSizeChange: (size: PanelSize) => void;
  /** Shown on the collapsed rail. */
  badge?: number | null;
  /** The badge counts something urgent: danger tone. */
  badgeUrgent?: boolean;
}

export const SIDEBAR_WIDTH = "280px";
export const ASIDE_WIDTH = "320px";
export const RAIL_WIDTH = "48px";

const EDGE_BUTTON =
  "absolute top-4 z-10 hidden h-6 w-6 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-bg)] text-[var(--color-muted)] shadow-sm hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] lg:inline-flex";

const STEP_BUTTON =
  "inline-flex h-5 w-5 items-center justify-center rounded-full text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-[var(--color-muted)]";

/**
 * A collapsed desktop panel: a slim 48px rail whose button (and vertical label)
 * expands it again.
 */
export function PanelRail({
  side,
  label,
  title,
  controls,
  onExpand,
  badge,
  badgeLabel,
  badgeUrgent = false,
  actionName,
  icon,
}: {
  side: "left" | "right";
  label: string;
  title: string;
  controls: string;
  onExpand: () => void;
  badge?: number | null;
  badgeLabel?: string;
  badgeUrgent?: boolean;
  actionName?: string;
  icon?: ReactNode;
}) {
  const showBadge = typeof badge === "number" && badge > 0;
  const Icon = side === "left" ? PanelLeftIcon : PanelRightIcon;
  const action = actionName ?? (side === "left" ? "expand-chats" : "expand-tasks");
  return (
    <button
      type="button"
      data-action={action}
      data-appmcp-hint={title}
      aria-label={showBadge && badgeLabel ? `${title}, ${badgeLabel}` : title}
      aria-expanded={false}
      aria-controls={controls}
      title={title}
      onClick={onExpand}
      className="hidden h-full w-full flex-col items-center gap-3 pt-4 text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] lg:flex"
    >
      <span className="inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-md)]">
        {icon ?? <Icon size={18} />}
      </span>
      {showBadge ? (
        <span
          data-slot="rail-badge"
          aria-hidden
          className={`min-w-5 rounded-full px-1 text-center text-[10px] font-semibold leading-4 tabular-nums ${
            badgeUrgent
              ? "bg-[var(--color-danger)] text-white"
              : "bg-[var(--color-warn)] text-[var(--color-bg)]"
          }`}
        >
          {badge > 99 ? "99+" : badge}
        </span>
      ) : null}
      <span aria-hidden className="text-[11px] font-semibold uppercase tracking-[0.06em] [writing-mode:vertical-rl]">
        {label}
      </span>
    </button>
  );
}

/**
 * Slim centre rail shown when either side panel is maximized; clicking it
 * restores the normal three-column layout.
 */
export function CenterRail({
  label,
  title,
  controls,
  onRestore,
  icon,
  hint = "restore-landing-layout",
}: {
  label: string;
  title: string;
  controls: string;
  onRestore: () => void;
  icon?: ReactNode;
  hint?: string;
}) {
  return (
    <button
      type="button"
      data-action="restore-layout"
      data-appmcp-hint={hint}
      aria-label={title}
      aria-expanded={false}
      aria-controls={controls}
      title={title}
      onClick={onRestore}
      className="hidden h-full w-full flex-col items-center gap-3 pt-4 text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] lg:flex"
    >
      <span className="inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-md)]">
        <ArrowLeftRightIcon size={16} />
      </span>
      {icon ? (
        <span aria-hidden className="inline-flex h-6 w-6 items-center justify-center">
          {icon}
        </span>
      ) : null}
      <span aria-hidden className="text-[11px] font-semibold uppercase tracking-[0.06em] [writing-mode:vertical-rl]">
        {label}
      </span>
    </button>
  );
}

/**
 * Three-state size pill (`‹ ••• ›`) for a desktop side panel.
 * Arrows point the way the panel's inner edge moves:
 * - left panel: `‹` smaller, `›` bigger; dots go minimized → normal → maximized
 * - right panel: `‹` bigger, `›` smaller; dots go maximized → normal → minimized
 */
export function PanelSizeControl({
  side,
  size,
  controls,
  groupLabel,
  collapseLabel,
  maximizeLabel,
  restoreLabel,
  onSizeChange,
  actions,
}: {
  side: "left" | "right";
  size: PanelSize;
  controls: string;
  groupLabel: string;
  collapseLabel: string;
  maximizeLabel: string;
  restoreLabel: string;
  onSizeChange: (next: PanelSize) => void;
  actions?: { collapse: string; maximize: string; restore: string };
}) {
  const isLeft = side === "left";
  const stepSmaller = (): PanelSize => (size === "maximized" ? "normal" : "minimized");
  const stepBigger = (): PanelSize => (size === "minimized" ? "normal" : "maximized");

  const leftDisabled = isLeft ? size === "minimized" : size === "maximized";
  const rightDisabled = isLeft ? size === "maximized" : size === "minimized";

  const leftLabel = isLeft
    ? size === "maximized"
      ? restoreLabel
      : collapseLabel
    : size === "minimized"
      ? restoreLabel
      : maximizeLabel;
  const rightLabel = isLeft
    ? size === "minimized"
      ? restoreLabel
      : maximizeLabel
    : size === "maximized"
      ? restoreLabel
      : collapseLabel;

  const collapseAct = actions?.collapse ?? (isLeft ? "collapse-chats" : "collapse-tasks");
  const maximizeAct = actions?.maximize ?? (isLeft ? "maximize-chats" : "maximize-tasks");
  const restoreAct = actions?.restore ?? (isLeft ? "restore-chats" : "restore-tasks");

  const leftAction = isLeft
    ? size === "maximized"
      ? restoreAct
      : collapseAct
    : maximizeAct;
  const rightAction = isLeft
    ? maximizeAct
    : size === "maximized"
      ? restoreAct
      : collapseAct;

  const activeDot = isLeft
    ? size === "minimized"
      ? 0
      : size === "normal"
        ? 1
        : 2
    : size === "maximized"
      ? 0
      : size === "normal"
        ? 1
        : 2;

  return (
    <div
      role="group"
      aria-label={groupLabel}
      data-slot="panel-size-control"
      data-size={size}
      className="inline-flex items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-bg)] px-1 py-0.5 text-[var(--color-muted)] shadow-sm"
    >
      <button
        type="button"
        disabled={leftDisabled}
        data-action={leftAction}
        data-appmcp-hint={leftAction}
        aria-label={leftLabel}
        aria-expanded={size !== "minimized"}
        aria-controls={controls}
        title={leftLabel}
        onClick={() => onSizeChange(isLeft ? stepSmaller() : stepBigger())}
        className={STEP_BUTTON}
      >
        <ChevronLeftIcon size={12} />
      </button>
      <span aria-hidden className="inline-flex items-center gap-1 px-0.5">
        {[0, 1, 2].map((idx) => (
          <span
            key={idx}
            data-active={idx === activeDot || undefined}
            className={`h-1.5 w-1.5 rounded-full ${
              idx === activeDot ? "bg-[var(--color-accent)]" : "bg-[var(--color-border)]"
            }`}
          />
        ))}
      </span>
      <button
        type="button"
        disabled={rightDisabled}
        data-action={rightAction}
        data-appmcp-hint={rightAction}
        aria-label={rightLabel}
        aria-expanded={size !== "minimized"}
        aria-controls={controls}
        title={rightLabel}
        onClick={() => onSizeChange(isLeft ? stepBigger() : stepSmaller())}
        className={STEP_BUTTON}
      >
        <ChevronRightIcon size={12} />
      </button>
    </div>
  );
}

/**
 * Two-state size pill (`‹ •• ›`) for the centre panel: `›` maximizes it (both
 * side panels become rails), `‹` restores the normal three-column layout.
 */
export function CenterSizeControl({
  maximized,
  controls,
  groupLabel,
  maximizeLabel,
  restoreLabel,
  onMaximizedChange,
  actions = { maximize: "maximize-center", restore: "restore-center" },
}: {
  maximized: boolean;
  controls: string;
  groupLabel: string;
  maximizeLabel: string;
  restoreLabel: string;
  onMaximizedChange: (next: boolean) => void;
  actions?: { maximize: string; restore: string };
}) {
  return (
    <div
      role="group"
      aria-label={groupLabel}
      data-slot="center-size-control"
      data-size={maximized ? "maximized" : "normal"}
      className="hidden shrink-0 items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-bg)] px-1 py-0.5 text-[var(--color-muted)] shadow-sm lg:inline-flex"
    >
      <button
        type="button"
        disabled={!maximized}
        data-action={actions.restore}
        data-appmcp-hint={actions.restore}
        aria-label={restoreLabel}
        aria-controls={controls}
        title={restoreLabel}
        onClick={() => onMaximizedChange(false)}
        className={STEP_BUTTON}
      >
        <ChevronLeftIcon size={12} />
      </button>
      <span aria-hidden className="inline-flex items-center gap-1 px-0.5">
        {[false, true].map((dot) => (
          <span
            key={String(dot)}
            data-active={dot === maximized || undefined}
            className={`h-1.5 w-1.5 rounded-full ${
              dot === maximized ? "bg-[var(--color-accent)]" : "bg-[var(--color-border)]"
            }`}
          />
        ))}
      </span>
      <button
        type="button"
        disabled={maximized}
        data-action={actions.maximize}
        data-appmcp-hint={actions.maximize}
        aria-label={maximizeLabel}
        aria-controls={controls}
        title={maximizeLabel}
        onClick={() => onMaximizedChange(true)}
        className={STEP_BUTTON}
      >
        <ChevronRightIcon size={12} />
      </button>
    </div>
  );
}

/** The round edge button that collapses a desktop side panel into its rail (used by ChatPane). */
export function PanelCollapseButton({
  side,
  title,
  controls,
  onCollapse,
}: {
  side: "left" | "right";
  title: string;
  controls: string;
  onCollapse: () => void;
}) {
  const Icon = side === "left" ? ChevronLeftIcon : ChevronRightIcon;
  return (
    <button
      type="button"
      data-action={side === "left" ? "collapse-chats" : "collapse-tasks"}
      aria-label={title}
      aria-expanded
      aria-controls={controls}
      title={title}
      onClick={onCollapse}
      className={`${EDGE_BUTTON} ${side === "left" ? "-right-3" : "-left-3"}`}
    >
      <Icon size={14} />
    </button>
  );
}

/** Computes the desktop CSS `grid-template-columns` and resolved states for a 3-panel layout. */
export function resolveThreePanelGrid({
  hasLeft,
  hasRight,
  leftRawSize,
  rightRawSize,
  centerRawMaximized = false,
  leftWidth = SIDEBAR_WIDTH,
  rightWidth = ASIDE_WIDTH,
  railWidth = RAIL_WIDTH,
}: {
  hasLeft: boolean;
  hasRight: boolean;
  leftRawSize: PanelSize;
  rightRawSize: PanelSize;
  /** The centre panel is maximized: both side panels show as rails. */
  centerRawMaximized?: boolean;
  leftWidth?: string;
  rightWidth?: string;
  railWidth?: string;
}) {
  const leftMaximized = Boolean(hasLeft && leftRawSize === "maximized");
  const rightMaximized = Boolean(hasRight && !leftMaximized && rightRawSize === "maximized");
  const anyMaximized = leftMaximized || rightMaximized;
  const centerMaximized = !anyMaximized && centerRawMaximized;
  const leftMinimized = Boolean(
    hasLeft && (leftRawSize === "minimized" || rightMaximized || centerMaximized),
  );
  const rightMinimized = Boolean(
    hasRight && (rightRawSize === "minimized" || leftMaximized || centerMaximized),
  );
  const leftSize: PanelSize = leftMaximized ? "maximized" : leftMinimized ? "minimized" : "normal";
  const rightSize: PanelSize = rightMaximized ? "maximized" : rightMinimized ? "minimized" : "normal";

  const columns = leftMaximized
    ? ["minmax(0,1fr)", railWidth, hasRight ? railWidth : rightWidth].join(" ")
    : rightMaximized
      ? [hasLeft ? railWidth : leftWidth, railWidth, "minmax(0,1fr)"].join(" ")
      : [
          leftMinimized ? railWidth : leftWidth,
          "minmax(0,1fr)",
          hasRight ? (rightMinimized ? railWidth : rightWidth) : rightWidth,
        ].join(" ");

  return {
    leftMaximized,
    rightMaximized,
    anyMaximized,
    centerMaximized,
    leftMinimized,
    rightMinimized,
    leftSize,
    rightSize,
    columns,
  };
}
