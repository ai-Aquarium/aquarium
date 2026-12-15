"use client";

import { useState } from "react";

import { useProjectPins } from "@/components/projects/useProjectPins";
import { useT } from "@/i18n";
import { setProjectPinned } from "@/lib/projects/pins";

/**
 * Pin / unpin one project to the Home "Projects" bar. Hidden until the pins
 * are known, and on a server without project pins.
 */
export function ProjectPinButton({
  projectId,
  name,
  className = "",
}: {
  projectId: string;
  name: string;
  className?: string;
}) {
  const t = useT("projects");
  const { pins, available, loaded } = useProjectPins();
  const [busy, setBusy] = useState(false);
  if (!loaded || !available) return null;
  const pinned = pins.includes(projectId);
  const label = pinned ? t("pin.unpin", { name }) : t("pin.pin", { name });
  return (
    <button
      type="button"
      data-action="toggle-project-pin"
      data-pinned={pinned ? "true" : "false"}
      aria-pressed={pinned}
      aria-label={label}
      title={label}
      data-appmcp-hint={pinned ? "Unpin project from Home" : "Pin project to Home"}
      disabled={busy}
      onClick={(event) => {
        // The button sits inside draggable cards and next to links.
        event.preventDefault();
        event.stopPropagation();
        setBusy(true);
        void setProjectPinned(projectId, !pinned).finally(() => setBusy(false));
      }}
      className={`inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs transition-opacity disabled:opacity-50 lg:!min-h-0 ${
        pinned
          ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
          : "text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)]"
      } ${className}`}
    >
      <svg width="12" height="12" viewBox="0 0 16 16" fill={pinned ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
        <path d="M5.5 2.5h5l-.75 4 2 2v1.25h-3.25V14l-.5.75-.5-.75V9.75H4.25V8.5l2-2-.75-4Z" strokeLinejoin="round" />
      </svg>
    </button>
  );
}
