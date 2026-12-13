"use client";

import { useEffect, useRef, type ReactNode } from "react";

import {
  CenterRail,
  CenterSizeControl,
  PanelRail,
  PanelSizeControl,
  resolveThreePanelGrid,
  type PanelSize,
} from "@/components/ui/ThreePanelLayout";
import {
  MessageIcon,
  PanelLeftIcon,
  PlayIcon,
  XIcon,
} from "@/components/ui/icons";
import { useT } from "@/i18n";
import { lockBodyScroll } from "@/lib/body-scroll-lock";

export const PROJECT_LEFT_SIZE_KEY = "aquarium.projects.leftSize";
export const PROJECT_RIGHT_SIZE_KEY = "aquarium.projects.rightSize";

export type ProjectLeftTab = "requirements" | "plan" | "cards";
export type ProjectPhoneDrawer = "steps" | "runs" | null;

export interface LeftTabMeta {
  pill?: string;
  warn?: boolean;
  /** Accessible note for screen readers (e.g. open scope questions count). */
  note?: string;
}

const LEFT_TABS: readonly ProjectLeftTab[] = ["requirements", "plan", "cards"];

/**
 * Three-panel segmented tabs for the left Project steps panel (desktop + phone drawer).
 */
export function ProjectLeftTabs({
  active,
  onSelect,
  meta,
  idPrefix = "project-left",
}: {
  active: ProjectLeftTab;
  onSelect: (tab: ProjectLeftTab) => void;
  meta: Record<ProjectLeftTab, LeftTabMeta>;
  idPrefix?: string;
}) {
  const t = useT("projects");
  return (
    <div
      data-component="ProjectLeftTabs"
      role="tablist"
      aria-label={t("panels.stepsHeading")}
      className="flex shrink-0 items-center gap-1 rounded-xl bg-[var(--color-surface-2)] p-1"
    >
      {LEFT_TABS.map((tab) => {
        const selected = active === tab;
        const info = meta[tab];
        return (
          <button
            key={tab}
            id={`${idPrefix}-tab-${tab}`}
            type="button"
            role="tab"
            aria-selected={selected}
            data-step={tab}
            data-warn={info.warn ? "true" : undefined}
            data-appmcp-hint={`Switch left panel to ${tab}`}
            onClick={() => onSelect(tab)}
            className={`flex min-w-0 flex-1 items-center justify-center gap-1 rounded-lg px-2 py-1.5 text-xs transition-colors ${
              selected
                ? "bg-[var(--color-bg)] font-semibold text-[var(--color-fg)] shadow-sm"
                : "font-medium text-[var(--color-muted)] hover:text-[var(--color-fg)]"
            }`}
          >
            <span className="truncate">{t(`steps.${tab}`)}</span>
            {info.note ? (
              <span data-warn={info.warn ? "true" : undefined} className="sr-only">
                {" "}— {info.note}
              </span>
            ) : null}
            {info.pill ? (
              <span
                data-warn={info.warn ? "true" : undefined}
                className={`shrink-0 rounded-full px-1.5 text-[10px] font-semibold leading-4 tabular-nums ${
                  info.warn
                    ? "bg-[var(--color-warn)] text-[var(--color-bg)]"
                    : selected
                      ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                      : "bg-[var(--color-surface)] text-[var(--color-muted)]"
                }`}
              >
                {info.pill}
              </span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}

/** Desktop `‹ •• ›` pill that maximizes / restores the middle Project chat. */
export function ProjectChatSizeControl({
  maximized,
  onMaximizedChange,
}: {
  maximized: boolean;
  onMaximizedChange: (next: boolean) => void;
}) {
  const t = useT("projects");
  return (
    <CenterSizeControl
      maximized={maximized}
      controls="project-center-panel"
      groupLabel={t("panels.sizeControl")}
      maximizeLabel={t("panels.maximizeChat")}
      restoreLabel={t("panels.restoreChat")}
      onMaximizedChange={onMaximizedChange}
      actions={{ maximize: "maximize-project-chat", restore: "restore-project-chat" }}
    />
  );
}

/**
 * Full-screen slide-over drawer for phone viewports (matching Home's ChatsDrawer).
 */
function ProjectDrawer({
  open,
  side,
  title,
  component,
  onClose,
  headerExtra,
  children,
}: {
  open: boolean;
  side: "left" | "right";
  title: string;
  component: string;
  onClose: () => void;
  headerExtra?: ReactNode;
  children: ReactNode;
}) {
  const t = useT("projects");
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const unlock = lockBodyScroll();
    const opener = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      unlock();
      window.removeEventListener("keydown", onKey);
      opener?.focus?.();
    };
  }, [open, onClose]);

  if (!open) return null;

  const titleId = `${component}-title`;
  return (
    <div
      data-component={component}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      className={`fixed inset-0 z-[70] flex bg-black/60 lg:hidden ${
        side === "right" ? "justify-end" : "justify-start"
      }`}
      onClick={onClose}
    >
      <div
        className={`flex h-full w-full max-w-md flex-col gap-3 bg-[var(--color-bg)] px-3 pb-[calc(var(--safe-bottom,0px)+1rem)] pt-[calc(var(--safe-top,0px)+1rem)] ${
          side === "right"
            ? "border-l border-[var(--color-border)]"
            : "border-r border-[var(--color-border)]"
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center gap-2 pl-1">
          <h2 id={titleId} className="flex-1 text-base font-semibold leading-6 text-[var(--color-fg)]">
            {title}
          </h2>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            data-action={`close-${component.toLowerCase()}`}
            data-appmcp-hint="Close this drawer"
            aria-label={t("panels.closeDrawer")}
            className="grid size-10 place-items-center rounded-[var(--radius-md)] border border-[var(--color-border)] text-[var(--color-muted)] outline-none hover:text-[var(--color-fg)] focus-visible:ring-2 focus-visible:ring-[var(--color-accent)]"
          >
            <XIcon size={18} />
          </button>
        </div>
        {headerExtra}
        <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
      </div>
    </div>
  );
}

/**
 * Three-panel desktop workspace + phone drawers for `/projects/[slug]`:
 * - Left panel: Requirements / Plan / Cards tabs (280px normal, 48px rail, ≈90% maximized)
 * - Middle panel: shared Project chat (full height; 48px rail when a side panel is maximized,
 *   or maximized itself with both side panels as rails)
 * - Right panel: Runs (320px normal, 48px rail, ≈90% maximized)
 * - Phone (`< lg`): drawer trigger bar over Project chat, with full-screen drawers for
 *   Project steps and Runs.
 */
export function ProjectThreePanelLayout({
  leftTab,
  onSelectLeftTab,
  leftMeta,
  leftSize: rawLeftSize,
  onLeftSizeChange,
  leftBadge,
  leftBadgeUrgent = false,
  rightSize: rawRightSize,
  onRightSizeChange,
  centerMaximized: rawCenterMaximized = false,
  runsCount,
  onRestoreLayout,
  phoneDrawer,
  onPhoneDrawerChange,
  renderLeft,
  center,
  renderRight,
}: {
  leftTab: ProjectLeftTab;
  onSelectLeftTab: (tab: ProjectLeftTab) => void;
  leftMeta: Record<ProjectLeftTab, LeftTabMeta>;
  leftSize: PanelSize;
  onLeftSizeChange: (next: PanelSize) => void;
  leftBadge?: number | null;
  leftBadgeUrgent?: boolean;
  rightSize: PanelSize;
  onRightSizeChange: (next: PanelSize) => void;
  /** The Project chat is maximized (its `ProjectChatSizeControl` sets this). */
  centerMaximized?: boolean;
  runsCount: number;
  onRestoreLayout: () => void;
  phoneDrawer: ProjectPhoneDrawer;
  onPhoneDrawerChange: (next: ProjectPhoneDrawer) => void;
  /** Left panel content; `maximized` is true only when desktop left panel is maximized. */
  renderLeft: (opts: { maximized: boolean }) => ReactNode;
  /** Center Project chat element (mounted once so drafts & streams survive resize). */
  center: ReactNode;
  /** Right Runs panel content; `maximized` is true when maximized on desktop or in phone drawer. */
  renderRight: (opts: { maximized: boolean }) => ReactNode;
}) {
  const t = useT("projects");
  const {
    leftMaximized,
    rightMaximized,
    anyMaximized,
    centerMaximized,
    leftMinimized,
    rightMinimized,
    leftSize,
    rightSize,
    columns,
  } = resolveThreePanelGrid({
    hasLeft: true,
    hasRight: true,
    leftRawSize: rawLeftSize,
    rightRawSize: rawRightSize,
    centerRawMaximized: rawCenterMaximized,
  });
  const restoreFromRail = anyMaximized || centerMaximized;

  return (
    <div data-component="ProjectThreePanelLayout" className="flex min-w-0 flex-col gap-3">
      {/* Phone drawer triggers above the main Project chat */}
      <div
        data-component="ProjectMobileBar"
        className="flex items-center gap-2 lg:hidden"
      >
        <button
          type="button"
          data-action="open-project-steps"
          data-appmcp-hint="Open Requirements, Plan and Cards drawer"
          onClick={() => onPhoneDrawerChange("steps")}
          className="flex min-h-10 min-w-0 flex-1 items-center justify-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
        >
          <PanelLeftIcon size={15} className="text-[var(--color-muted)]" />
          <span className="truncate">{t("panels.stepsDrawerButton")}</span>
        </button>
        <button
          type="button"
          data-action="open-project-runs"
          data-appmcp-hint="Open Runs drawer"
          onClick={() => onPhoneDrawerChange("runs")}
          className="flex min-h-10 shrink-0 items-center justify-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
        >
          <PlayIcon size={13} className="text-[var(--color-muted)]" />
          <span>{t("panels.runsHeading")}</span>
          {runsCount > 0 ? (
            <span className="rounded-full bg-[var(--color-surface-2)] px-1.5 text-[10px] font-semibold leading-4 tabular-nums text-[var(--color-fg)]">
              {runsCount}
            </span>
          ) : null}
        </button>
      </div>

      {/* Desktop 3-column grid; on phone only the middle Project chat column shows */}
      <div
        data-component="ProjectPanelsGrid"
        data-left-size={leftSize}
        data-right-size={rightSize}
        data-maximized={
          leftMaximized ? "left" : rightMaximized ? "right" : centerMaximized ? "center" : undefined
        }
        style={{ gridTemplateColumns: columns }}
        className="flex min-h-[480px] min-w-0 flex-col overflow-hidden rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] max-lg:h-[calc(100dvh-16rem)] lg:grid lg:h-[calc(100dvh-13rem)] lg:min-h-[540px] motion-safe:lg:transition-[grid-template-columns] motion-safe:lg:duration-200"
      >
        {/* ── Left panel: Requirements / Plan / Cards ────────────────── */}
        <div className="relative hidden min-h-0 min-w-0 border-r border-[var(--color-border)] bg-[var(--color-surface)] lg:flex lg:flex-col">
          {leftMinimized ? (
            <PanelRail
              side="left"
              actionName="expand-project-steps"
              label={t("panels.stepsRail")}
              title={t("panels.expandSteps")}
              controls="project-left-panel"
              onExpand={restoreFromRail ? onRestoreLayout : () => onLeftSizeChange("normal")}
              badge={leftBadge}
              badgeUrgent={leftBadgeUrgent}
            />
          ) : null}
          {!leftMinimized ? (
            <div className="flex shrink-0 flex-col gap-2 px-3 pb-2 pt-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-[11px] font-semibold uppercase tracking-[0.06em] text-[var(--color-muted)]">
                  {t("panels.stepsHeading")}
                </span>
                <PanelSizeControl
                  side="left"
                  size={leftSize}
                  controls="project-left-panel"
                  groupLabel={t("panels.sizeControl")}
                  collapseLabel={t("panels.collapseSteps")}
                  maximizeLabel={t("panels.maximizeSteps")}
                  restoreLabel={t("panels.restoreSteps")}
                  onSizeChange={onLeftSizeChange}
                  actions={{
                    collapse: "collapse-project-steps",
                    maximize: "maximize-project-steps",
                    restore: "restore-project-steps",
                  }}
                />
              </div>
              <ProjectLeftTabs
                active={leftTab}
                onSelect={onSelectLeftTab}
                meta={leftMeta}
              />
            </div>
          ) : null}
          <aside
            id="project-left-panel"
            data-component="ProjectLeftPanel"
            role="tabpanel"
            data-active-tab={leftTab}
            aria-label={t("panels.stepsHeading")}
            hidden={leftMinimized}
            className="relative min-h-0 flex-1 overflow-y-auto px-3 pb-4 pt-1"
          >
            {!leftMinimized ? renderLeft({ maximized: leftMaximized }) : null}
          </aside>
        </div>

        {/* ── Middle panel: Project chat ─────────────────────────────── */}
        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
          {anyMaximized ? (
            <CenterRail
              label={t("panels.chatRail")}
              title={t("panels.restoreLayout")}
              controls="project-center-panel"
              icon={<MessageIcon size={16} />}
              hint="restore-project-layout"
              onRestore={onRestoreLayout}
            />
          ) : null}
          <div
            id="project-center-panel"
            data-component="ProjectCenterPanel"
            className={`flex min-h-0 flex-1 flex-col ${anyMaximized ? "lg:hidden" : ""}`}
          >
            {center}
          </div>
        </div>

        {/* ── Right panel: Runs ──────────────────────────────────────── */}
        <div className="relative hidden min-h-0 min-w-0 border-l border-[var(--color-border)] bg-[var(--color-surface)] lg:flex lg:flex-col">
          {rightMinimized ? (
            <PanelRail
              side="right"
              actionName="expand-project-runs"
              icon={<PlayIcon size={16} />}
              label={t("panels.runsRail")}
              title={t("panels.expandRuns")}
              controls="project-right-panel"
              onExpand={restoreFromRail ? onRestoreLayout : () => onRightSizeChange("normal")}
              badge={runsCount > 0 ? runsCount : null}
              badgeLabel={t("panels.runsCount", { count: runsCount })}
            />
          ) : null}
          {!rightMinimized ? (
            <div className="flex shrink-0 items-center justify-between gap-2 px-3 pb-2 pt-2.5">
              <PanelSizeControl
                side="right"
                size={rightSize}
                controls="project-right-panel"
                groupLabel={t("panels.sizeControl")}
                collapseLabel={t("panels.collapseRuns")}
                maximizeLabel={t("panels.maximizeRuns")}
                restoreLabel={t("panels.restoreRuns")}
                onSizeChange={onRightSizeChange}
                actions={{
                  collapse: "collapse-project-runs",
                  maximize: "maximize-project-runs",
                  restore: "restore-project-runs",
                }}
              />
              <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-[var(--color-muted)]">
                {t("panels.runsHeading")}
                {runsCount > 0 ? (
                  <span className="rounded-full bg-[var(--color-surface-2)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--color-fg)]">
                    {runsCount}
                  </span>
                ) : null}
              </span>
            </div>
          ) : null}
          <aside
            id="project-right-panel"
            data-component="ProjectRightPanel"
            aria-label={t("panels.runsHeading")}
            hidden={rightMinimized}
            className="relative min-h-0 flex-1 overflow-y-auto px-3 pb-4 pt-1"
          >
            {!rightMinimized ? renderRight({ maximized: rightMaximized }) : null}
          </aside>
        </div>
      </div>

      {/* Phone full-screen drawers */}
      <ProjectDrawer
        open={phoneDrawer === "steps"}
        side="left"
        title={t("panels.stepsHeading")}
        component="ProjectStepsDrawer"
        onClose={() => onPhoneDrawerChange(null)}
        headerExtra={
          <ProjectLeftTabs
            active={leftTab}
            onSelect={onSelectLeftTab}
            meta={leftMeta}
            idPrefix="project-drawer"
          />
        }
      >
        {renderLeft({ maximized: false })}
      </ProjectDrawer>

      <ProjectDrawer
        open={phoneDrawer === "runs"}
        side="right"
        title={t("panels.runsHeading")}
        component="ProjectRunsDrawer"
        onClose={() => onPhoneDrawerChange(null)}
      >
        {renderRight({ maximized: true })}
      </ProjectDrawer>
    </div>
  );
}
