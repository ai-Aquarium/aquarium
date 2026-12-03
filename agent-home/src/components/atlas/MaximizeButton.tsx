"use client";

import { useT } from "@/i18n/client";

/** Maximize/restore toggle for an atlas panel column — expand corners out
 * to fill the grid row, compress back to the three-column layout. */
export function MaximizeButton({
  maximized,
  onToggle,
  hint,
}: {
  maximized: boolean;
  onToggle: () => void;
  /** Panel name for the accessible label + appmcp hint (e.g. "goal hierarchy"). */
  hint: string;
}) {
  const t = useT("goalAtlas");
  const label = maximized ? t("restore") : t("maximize");
  return (
    <button
      type="button"
      aria-label={`${label} — ${hint}`}
      title={`${label} — ${hint}`}
      data-appmcp-hint={`${label} the ${hint} panel`}
      onClick={onToggle}
      className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--radius-md)] border border-[var(--color-border)] text-[var(--color-muted)] transition-colors hover:border-[var(--color-accent)] hover:text-[var(--color-fg)]"
    >
      <svg
        width="13"
        height="13"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden
      >
        {maximized ? (
          <>
            <polyline points="4 14 10 14 10 20" />
            <polyline points="20 10 14 10 14 4" />
            <line x1="14" y1="10" x2="21" y2="3" />
            <line x1="3" y1="21" x2="10" y2="14" />
          </>
        ) : (
          <>
            <polyline points="15 3 21 3 21 9" />
            <polyline points="9 21 3 21 3 15" />
            <line x1="21" y1="3" x2="14" y2="10" />
            <line x1="3" y1="21" x2="10" y2="14" />
          </>
        )}
      </svg>
    </button>
  );
}
