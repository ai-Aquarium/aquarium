"use client";

import { useEffect, useRef } from "react";

import { markFinishedSeen, type FinishedKind } from "./finished";

/**
 * Marks `(kind, id)` as seen whenever the item is open and visible, when a
 * live turn/run finishes (`busy` transitions `true -> false`) while visible,
 * or when the tab becomes visible again while already open on that item.
 */
export function useMarkFinishedSeen(
  kind: FinishedKind,
  id: string | null | undefined,
  active: boolean,
  busy = false,
): void {
  const prevBusyRef = useRef(busy);

  useEffect(() => {
    if (!active || !id) return;
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    void markFinishedSeen(kind, id);
  }, [kind, id, active]);

  useEffect(() => {
    const wasBusy = prevBusyRef.current;
    prevBusyRef.current = busy;
    if (wasBusy && !busy && active && id) {
      if (typeof document === "undefined" || document.visibilityState === "visible") {
        void markFinishedSeen(kind, id);
      }
    }
  }, [kind, id, active, busy]);

  useEffect(() => {
    if (!active || !id || typeof document === "undefined") return;
    const onVisible = () => {
      if (document.visibilityState === "visible" && !busy) {
        void markFinishedSeen(kind, id);
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [kind, id, active, busy]);
}
