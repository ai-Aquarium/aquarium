"use client";

import type { ReactNode } from "react";

import {
  CenterRail,
  PanelCollapseButton,
  PanelRail,
  PanelSizeControl,
  resolveThreePanelGrid,
  type PanelSize,
  type PanelState,
} from "@/components/ui/ThreePanelLayout";
import { useT } from "@/i18n";

export {
  CenterRail,
  PanelCollapseButton,
  PanelRail,
  PanelSizeControl,
  type PanelState,
};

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
  const {
    leftMaximized: chatsMaximized,
    rightMaximized: tasksMaximized,
    anyMaximized,
    leftMinimized: chatsMinimized,
    rightMinimized: tasksMinimized,
    leftSize: chatsSize,
    rightSize: tasksSize,
    columns,
  } = resolveThreePanelGrid({
    hasLeft: Boolean(sidebar),
    hasRight: Boolean(aside),
    leftRawSize: chatsRawSize,
    rightRawSize: tasksRawSize,
  });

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
