"use client";

import { useCallback, useState, useSyncExternalStore } from "react";

export type PanelSize = "minimized" | "normal" | "maximized";
type PersistedPanelSize = "minimized" | "normal";

export const CHATS_SIZE_KEY = "aquarium.landing.chatsSize";
export const TASKS_SIZE_KEY = "aquarium.landing.tasksSize";
export const LEGACY_CHATS_KEY = "aquarium.landing.chatsCollapsed";
export const LEGACY_TASKS_KEY = "aquarium.landing.tasksCollapsed";

/** Fallback map when `localStorage` writes fail, so the tab still updates until reload. */
const unsaved = new Map<string, PersistedPanelSize>();

function readPersistedSize(key: string, legacyKey: string): PersistedPanelSize {
  const mem = unsaved.get(key);
  if (mem) return mem;
  try {
    const raw = window.localStorage.getItem(key);
    if (raw !== null) return raw === "minimized" ? "minimized" : "normal";
    // Migrate legacy boolean collapse keys (`"1"` → minimized, else normal).
    return window.localStorage.getItem(legacyKey) === "1" ? "minimized" : "normal";
  } catch {
    return "normal";
  }
}

function usePanelPersistedSize(
  key: string,
  legacyKey: string,
): [PersistedPanelSize, (next: PersistedPanelSize) => void] {
  const eventName = `persistent-state:${key}`;

  const subscribe = useCallback(
    (onChange: () => void) => {
      const onStorage = (e: StorageEvent) => {
        if (e.key === key || e.key === legacyKey || e.key === null) onChange();
      };
      window.addEventListener("storage", onStorage);
      window.addEventListener(eventName, onChange);
      return () => {
        window.removeEventListener("storage", onStorage);
        window.removeEventListener(eventName, onChange);
      };
    },
    [key, legacyKey, eventName],
  );

  const getSnapshot = useCallback(
    (): PersistedPanelSize => readPersistedSize(key, legacyKey),
    [key, legacyKey],
  );

  const value = useSyncExternalStore<PersistedPanelSize>(subscribe, getSnapshot, () => "normal");

  const setValue = useCallback(
    (next: PersistedPanelSize) => {
      try {
        window.localStorage.setItem(key, next);
        window.localStorage.removeItem(legacyKey);
        unsaved.delete(key);
      } catch {
        unsaved.set(key, next);
      }
      window.dispatchEvent(new Event(eventName));
    },
    [key, legacyKey, eventName],
  );

  return [value, setValue];
}

/**
 * Desktop size state of the landing side panels (`minimized | normal | maximized`).
 * `minimized` and `normal` persist per browser (migrating the legacy boolean
 * `chatsCollapsed` / `tasksCollapsed` keys on read); `maximized` is ephemeral
 * so reloading always lands on a usable composer/chat view rather than a
 * full-width sidebar. Only one panel can be maximized at a time.
 */
export function useLandingPanels() {
  const [chatsBase, setChatsBase] = usePanelPersistedSize(CHATS_SIZE_KEY, LEGACY_CHATS_KEY);
  const [tasksBase, setTasksBase] = usePanelPersistedSize(TASKS_SIZE_KEY, LEGACY_TASKS_KEY);
  const [maximized, setMaximized] = useState<"chats" | "tasks" | null>(null);

  const chatsSize: PanelSize =
    maximized === "chats" ? "maximized" : maximized === "tasks" ? "minimized" : chatsBase;
  const tasksSize: PanelSize =
    maximized === "tasks" ? "maximized" : maximized === "chats" ? "minimized" : tasksBase;

  const setChatsSize = useCallback(
    (next: PanelSize) => {
      if (next === "maximized") {
        setChatsBase("normal");
        setMaximized("chats");
      } else {
        setChatsBase(next);
        setMaximized(null);
      }
    },
    [setChatsBase],
  );

  const setTasksSize = useCallback(
    (next: PanelSize) => {
      if (next === "maximized") {
        setTasksBase("normal");
        setMaximized("tasks");
      } else {
        setTasksBase(next);
        setMaximized(null);
      }
    },
    [setTasksBase],
  );

  const unmaximize = useCallback(() => {
    setMaximized(null);
  }, []);

  const restoreNormal = useCallback(() => {
    setMaximized(null);
    setChatsBase("normal");
    setTasksBase("normal");
  }, [setChatsBase, setTasksBase]);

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
