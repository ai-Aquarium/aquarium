"use client";

import { useCallback } from "react";

import { usePersistentState } from "@/lib/use-persistent-state";

const parse = (raw: string): boolean => raw === "1";
const serialize = (open: boolean): string => (open ? "1" : "0");

/**
 * Whether the Running, Finished and pinned bars under the top bar are shown.
 * Home starts expanded and every other page collapsed; each remembers its own
 * last choice in this browser.
 */
export function useTopBarsOpen(scope: "home" | "inner"): { open: boolean; onToggle: () => void } {
  const [open, setOpen] = usePersistentState(
    `agent-home.top-bars.${scope}`,
    scope === "home",
    parse,
    serialize,
  );
  const onToggle = useCallback(() => setOpen(!open), [open, setOpen]);
  return { open, onToggle };
}
