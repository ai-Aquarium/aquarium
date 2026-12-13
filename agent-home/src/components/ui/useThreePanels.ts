"use client";

import { useCallback, useState, useSyncExternalStore } from "react";

export type PanelSize = "minimized" | "normal" | "maximized";
type PersistedPanelSize = "minimized" | "normal";

/** Fallback map when `localStorage` writes fail, so the tab still updates until reload. */
const unsaved = new Map<string, PersistedPanelSize>();

function readPersistedSize(key: string, legacyKey?: string): PersistedPanelSize {
  const mem = unsaved.get(key);
  if (mem) return mem;
  try {
    const raw = window.localStorage.getItem(key);
    if (raw !== null) return raw === "minimized" ? "minimized" : "normal";
    if (legacyKey) {
      // Migrate legacy boolean collapse keys (`"1"` → minimized, else normal).
      return window.localStorage.getItem(legacyKey) === "1" ? "minimized" : "normal";
    }
    return "normal";
  } catch {
    return "normal";
  }
}

function usePanelPersistedSize(
  key: string,
  legacyKey?: string,
): [PersistedPanelSize, (next: PersistedPanelSize) => void] {
  const eventName = `persistent-state:${key}`;

  const subscribe = useCallback(
    (onChange: () => void) => {
      const onStorage = (e: StorageEvent) => {
        if (e.key === key || (legacyKey && e.key === legacyKey) || e.key === null) onChange();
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
        if (legacyKey) window.localStorage.removeItem(legacyKey);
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
 * Shared three-state desktop sizing for a left/centre/right panel layout
 * (`minimized | normal | maximized`). `minimized` and `normal` persist per
 * browser; `maximized` is ephemeral so reloading always lands on a usable
 * centre view rather than a full-width side panel. Only one panel (left,
 * centre or right) can be maximized at a time; the other two become rails.
 */
export function useThreePanels({
  leftKey,
  rightKey,
  legacyLeftKey,
  legacyRightKey,
  initialMaximized = null,
}: {
  leftKey: string;
  rightKey: string;
  legacyLeftKey?: string;
  legacyRightKey?: string;
  initialMaximized?: "left" | "right" | "center" | null;
}) {
  const [leftBase, setLeftBase] = usePanelPersistedSize(leftKey, legacyLeftKey);
  const [rightBase, setRightBase] = usePanelPersistedSize(rightKey, legacyRightKey);
  const [maximized, setMaximized] = useState<"left" | "right" | "center" | null>(initialMaximized);

  const leftSize: PanelSize =
    maximized === "left" ? "maximized" : maximized !== null ? "minimized" : leftBase;
  const rightSize: PanelSize =
    maximized === "right" ? "maximized" : maximized !== null ? "minimized" : rightBase;

  const setLeftSize = useCallback(
    (next: PanelSize) => {
      if (next === "maximized") {
        setLeftBase("normal");
        setMaximized("left");
      } else {
        setLeftBase(next);
        setMaximized(null);
      }
    },
    [setLeftBase],
  );

  const setRightSize = useCallback(
    (next: PanelSize) => {
      if (next === "maximized") {
        setRightBase("normal");
        setMaximized("right");
      } else {
        setRightBase(next);
        setMaximized(null);
      }
    },
    [setRightBase],
  );

  const setCenterMaximized = useCallback((on: boolean) => {
    setMaximized(on ? "center" : null);
  }, []);

  const unmaximize = useCallback(() => {
    setMaximized(null);
  }, []);

  const restoreNormal = useCallback(() => {
    setMaximized(null);
    setLeftBase("normal");
    setRightBase("normal");
  }, [setLeftBase, setRightBase]);

  return {
    leftSize,
    setLeftSize,
    rightSize,
    setRightSize,
    maximized,
    centerMaximized: maximized === "center",
    setCenterMaximized,
    unmaximize,
    restoreNormal,
  };
}
