"use client";

import type { ReactNode } from "react";

import {
  ArrowLeftRightIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  PanelLeftIcon,
  PanelRightIcon,
} from "@/components/ui/icons";
import { useT } from "@/i18n";

import type { PanelSize } from "./useLandingPanels";

/** Three-state size + setter for one desktop side panel. */
export interface PanelState {
  size: PanelSize;
  onSizeChange: (size: PanelSize) => void;
  /** Shown on the collapsed rail (left: incomings waiting; right: needs-you waits). */
  badge?: number | null;
  /** The badge counts something urgent: danger tone. */
  badgeUrgent?: boolean;
}

const SIDEBAR_WIDTH = "280px";
const ASIDE_WIDTH = "320px";
const RAIL_WIDTH = "48px";

const EDGE_BUTTON =
  "absolute top-4 z-10 hidden h-6 w-6 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-bg)] text-[var(--color-muted)] shadow-sm hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] lg:inline-flex";

const STEP_BUTTON =
  "inline-flex h-5 w-5 items-center justify-center rounded-full text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-[var(--color-muted)]";

/**
 * A collapsed desktop panel: a slim rail whose button (and vertical label)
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
}: {
  side: "left" | "right";
  label: string;
  title: string;
  controls: string;
  onExpand: () => void;
  badge?: number | null;
  badgeLabel?: string;
  badgeUrgent?: boolean;
}) {
  const showBadge = typeof badge === "number" && badge > 0;
  const Icon = side === "left" ? PanelLeftIcon : PanelRightIcon;
  return (
    <button
      type="button"
      data-action={side === "left" ? "expand-chats" : "expand-tasks"}
      aria-label={showBadge && badgeLabel ? `${title}, ${badgeLabel}` : title}
      aria-expanded={false}
      aria-controls={controls}
      title={title}
      onClick={onExpand}
      className="hidden h-full w-full flex-col items-center gap-3 pt-4 text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] lg:flex"
    >
      <span className="inline-flex h-8 w-8 items-center justify-center rounded-[var(--radius-md)]">
        <Icon size={18} />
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
}: {
  label: string;
  title: string;
  controls: string;
  onRestore: () => void;
}) {
  return (
    <button
      type="button"
      data-action="restore-layout"
      data-appmcp-hint="restore-landing-layout"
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
      <span aria-hidden className="text-[11px] font-semibold uppercase tracking-[0.06em] [writing-mode:vertical-rl]">
        {label}
      </span>
    </button>
  );
}

/**
 * Three-state size pill (`‹ ••• ›`) for a desktop landing side panel.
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
}: {
  side: "left" | "right";
  size: PanelSize;
  controls: string;
  groupLabel: string;
  collapseLabel: string;
  maximizeLabel: string;
  restoreLabel: string;
  onSizeChange: (next: PanelSize) => void;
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

  const leftAction = isLeft
    ? size === "maximized"
      ? "restore-chats"
      : "collapse-chats"
    : "maximize-tasks";
  const rightAction = isLeft
    ? "maximize-chats"
    : size === "maximized"
      ? "restore-tasks"
      : "collapse-tasks";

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

/**
 * Landing page frame (Figma `5:2` desktop, `6:90` mobile; three-state panels
 * in Figma `4e1ZBDzynBFSLrwk18hfKp`).
 * Desktop: top bar over a 280px chats sidebar, the centre composer, and a
 * 320px needs-you/work panel. Each side panel steps `minimized | normal | maximized`:
 * - minimized collapses to a 48px rail and the centre takes the space;
 * - maximized takes the main track (`minmax(0,1fr)`) while the centre and the
 *   other side panel become 48px rails (clicking either rail restores normal).
 * Below `lg` the sidebar moves into the Chats drawer, the panel opens as a
 * sheet, and `dock` sits at the bottom above the Coral launchers.
 */
export function LandingLayout({
  topBar,
  sidebar,
  sidebarHeader,
  main,
  aside,
  asideHeader,
  dock,
  chats,
  tasks,
  onRestoreLayout,
}: {
  topBar: ReactNode;
  sidebar?: ReactNode;
  /** Optional micro-heading placed on the left of the left panel's size control row. */
  sidebarHeader?: ReactNode;
  main: ReactNode;
  aside?: ReactNode;
  /** Optional micro-heading placed on the left of the right panel's size control row. */
  asideHeader?: ReactNode;
  dock?: ReactNode;
  chats?: PanelState;
  tasks?: PanelState;
  onRestoreLayout?: () => void;
}) {
  const t = useT("landing");
  const chatsRawSize: PanelSize = sidebar ? (chats?.size ?? "normal") : "normal";
  const tasksRawSize: PanelSize = aside ? (tasks?.size ?? "normal") : "normal";
  const chatsMaximized = Boolean(sidebar && chatsRawSize === "maximized");
  const tasksMaximized = Boolean(aside && !chatsMaximized && tasksRawSize === "maximized");
  const anyMaximized = chatsMaximized || tasksMaximized;

  const chatsMinimized = Boolean(sidebar && (chatsRawSize === "minimized" || tasksMaximized));
  const tasksMinimized = Boolean(aside && (tasksRawSize === "minimized" || chatsMaximized));

  const chatsSize: PanelSize = chatsMaximized ? "maximized" : chatsMinimized ? "minimized" : "normal";
  const tasksSize: PanelSize = tasksMaximized ? "maximized" : tasksMinimized ? "minimized" : "normal";

  const columns = chatsMaximized
    ? ["minmax(0,1fr)", RAIL_WIDTH, aside ? RAIL_WIDTH : ASIDE_WIDTH].join(" ")
    : tasksMaximized
      ? [sidebar ? RAIL_WIDTH : SIDEBAR_WIDTH, RAIL_WIDTH, "minmax(0,1fr)"].join(" ")
      : [
          chatsMinimized ? RAIL_WIDTH : SIDEBAR_WIDTH,
          "minmax(0,1fr)",
          aside ? (tasksMinimized ? RAIL_WIDTH : ASIDE_WIDTH) : ASIDE_WIDTH,
        ].join(" ");

  const restoreLayout = () => {
    if (onRestoreLayout) {
      onRestoreLayout();
    } else {
      chats?.onSizeChange("normal");
      tasks?.onSizeChange("normal");
    }
  };

  return (
    <div data-component="LandingLayout" className="relative flex h-dvh flex-col overflow-hidden">
      {/* Not sticky: a sticky wrapper is a stacking context and would trap the
          top bar's dialogs (sign-out, health) under the Coral launchers. */}
      <div style={{ paddingTop: "var(--safe-top)" }}>
        {topBar}
      </div>
      <div
        data-chats-collapsed={chatsMinimized || undefined}
        data-tasks-collapsed={tasksMinimized || undefined}
        data-chats-size={chatsSize}
        data-tasks-size={tasksSize}
        data-maximized={chatsMaximized ? "chats" : tasksMaximized ? "tasks" : undefined}
        style={{ gridTemplateColumns: columns }}
        className="flex min-h-0 flex-1 flex-col lg:grid motion-safe:lg:transition-[grid-template-columns] motion-safe:lg:duration-200"
      >
        {sidebar ? (
          <div className="relative hidden min-h-0 border-r border-[var(--color-border)] bg-[var(--color-surface)] lg:flex lg:flex-col">
            {chatsMinimized ? (
              <PanelRail
                side="left"
                label={chats?.badge === undefined ? t("panels.chats") : t("panels.chatsAndIncomings")}
                title={t("panels.expandChats")}
                controls="landing-sidebar"
                onExpand={anyMaximized ? restoreLayout : () => chats?.onSizeChange("normal")}
                badge={chats?.badge}
                badgeLabel={t("panels.incomingsWaiting", { count: chats?.badge ?? 0 })}
                badgeUrgent={chats?.badgeUrgent}
              />
            ) : null}
            {chats && !chatsMinimized ? (
              <div
                className={`flex shrink-0 items-center gap-2 px-3 pt-2.5 ${
                  sidebarHeader ? "justify-between" : "justify-end"
                }`}
              >
                {sidebarHeader}
                <PanelSizeControl
                  side="left"
                  size={chatsSize}
                  controls="landing-sidebar"
                  groupLabel={t("panels.sizeControl")}
                  collapseLabel={t("panels.collapseChats")}
                  maximizeLabel={t("panels.maximizeChats")}
                  restoreLabel={t("panels.restoreChats")}
                  onSizeChange={chats.onSizeChange}
                />
              </div>
            ) : null}
            <aside
              id="landing-sidebar"
              data-component="landing-sidebar"
              aria-label="Chats"
              hidden={chatsMinimized}
              className="relative min-h-0 flex-1 overflow-y-auto"
            >
              {sidebar}
            </aside>
          </div>
        ) : (
          <div className="hidden lg:block" />
        )}
        <div className="relative flex min-h-0 flex-1 flex-col">
          {anyMaximized ? (
            <CenterRail
              label={t("panels.chatRail")}
              title={t("panels.restoreLayout")}
              controls="landing-main"
              onRestore={restoreLayout}
            />
          ) : null}
          <main
            id="landing-main"
            data-component="landing-main"
            className={`relative flex min-h-0 flex-1 flex-col items-center overflow-y-auto px-4 pt-6 lg:justify-center lg:px-10 lg:py-8 ${
              anyMaximized ? "lg:hidden" : ""
            }`}
          >
            {main}
          </main>
        </div>
        {aside ? (
          <div className="relative hidden min-h-0 border-l border-[var(--color-border)] lg:flex lg:flex-col">
            {tasksMinimized ? (
              <PanelRail
                side="right"
                label={t("panels.tasks")}
                title={t("panels.expandTasks")}
                controls="landing-aside"
                onExpand={anyMaximized ? restoreLayout : () => tasks?.onSizeChange("normal")}
                badge={tasks?.badge}
                badgeLabel={t("panels.needsYouWaiting", { count: tasks?.badge ?? 0 })}
                badgeUrgent={tasks?.badgeUrgent}
              />
            ) : null}
            {tasks && !tasksMinimized ? (
              <div
                className={`flex shrink-0 items-center gap-2 px-4 pt-2.5 ${
                  asideHeader ? "justify-between" : "justify-end"
                }`}
              >
                {asideHeader}
                <PanelSizeControl
                  side="right"
                  size={tasksSize}
                  controls="landing-aside"
                  groupLabel={t("panels.sizeControl")}
                  collapseLabel={t("panels.collapseTasks")}
                  maximizeLabel={t("panels.maximizeTasks")}
                  restoreLabel={t("panels.restoreTasks")}
                  onSizeChange={tasks.onSizeChange}
                />
              </div>
            ) : null}
            <aside
              id="landing-aside"
              data-component="landing-aside"
              aria-label="Needs you and background work"
              hidden={tasksMinimized}
              className="relative min-h-0 flex-1 overflow-y-auto px-4 pb-4 pt-2"
            >
              {aside}
            </aside>
          </div>
        ) : null}
      </div>
      {dock ? (
        <div
          data-component="landing-dock"
          className="bg-[var(--color-bg)] px-3 pt-2 pb-[calc(var(--coral-clearance)+var(--safe-bottom))] lg:hidden"
        >
          {dock}
        </div>
      ) : null}
    </div>
  );
}
