"use client";

import { useCallback } from "react";

import { useThreePanels, type PanelSize } from "@/components/ui/useThreePanels";

export type { PanelSize };

export const CHATS_SIZE_KEY = "aquarium.landing.chatsSize";
export const TASKS_SIZE_KEY = "aquarium.landing.tasksSize";
export const LEGACY_CHATS_KEY = "aquarium.landing.chatsCollapsed";
export const LEGACY_TASKS_KEY = "aquarium.landing.tasksCollapsed";

/**
 * Desktop size state of the landing side panels (`minimized | normal | maximized`).
 * `minimized` and `normal` persist per browser (migrating the legacy boolean
 * `chatsCollapsed` / `tasksCollapsed` keys on read); `maximized` is ephemeral
 * so reloading always lands on a usable composer/chat view rather than a
 * full-width sidebar. Only one panel can be maximized at a time.
 */
export function useLandingPanels() {
  const {
    leftSize: chatsSize,
    setLeftSize: setChatsSize,
    rightSize: tasksSize,
    setRightSize: setTasksSize,
    maximized: rawMaximized,
    unmaximize,
    restoreNormal,
  } = useThreePanels({
    leftKey: CHATS_SIZE_KEY,
    rightKey: TASKS_SIZE_KEY,
    legacyLeftKey: LEGACY_CHATS_KEY,
    legacyRightKey: LEGACY_TASKS_KEY,
  });

  const maximized: "chats" | "tasks" | null =
    rawMaximized === "left" ? "chats" : rawMaximized === "right" ? "tasks" : null;

  // Backwards-compatible two-state aliases (used by ChatPane).
  const chatsCollapsed = chatsSize === "minimized";
  const tasksCollapsed = tasksSize === "minimized";
  const setChatsCollapsed = useCallback(
    (collapsed: boolean) => setChatsSize(collapsed ? "minimized" : "normal"),
    [setChatsSize],
  );
  const setTasksCollapsed = useCallback(
    (collapsed: boolean) => setTasksSize(collapsed ? "minimized" : "normal"),
    [setTasksSize],
  );

  return {
    chatsSize,
    setChatsSize,
    tasksSize,
    setTasksSize,
    maximized,
    unmaximize,
    restoreNormal,
    chatsCollapsed,
    setChatsCollapsed,
    tasksCollapsed,
    setTasksCollapsed,
  };
}
