"use client";

import { useEffect, useState } from "react";

import { useT } from "@/i18n/client";

import { CloneWebAppForm } from "./CloneWebAppForm";

function CloneIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
    </svg>
  );
}

/**
 * Secondary "Clone a web app" button placed beside "+ Build an app" on Tools
 * (Figma 273-193 desktop / 273-388 mobile).
 * Hidden completely when `apps.clone.enabled` is false.
 */
export function CloneWebAppButton({
  enabled,
  projectSlug,
  fetchImpl,
}: {
  enabled: boolean;
  projectSlug?: string;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("tools");
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  if (!enabled) return null;

  return (
    <>
      <button
        type="button"
        data-action="clone-web-app"
        data-appmcp-hint="Open Clone a web app form"
        onClick={() => setOpen(true)}
        className="inline-flex min-h-11 items-center gap-1.5 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] lg:min-h-9"
      >
        <CloneIcon />
        <span className="hidden sm:inline">{t("clone.button")}</span>
        <span className="sm:hidden">{t("clone.buttonShort")}</span>
      </button>

      {open ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={t("clone.form.title")}
          className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-0 sm:items-center sm:p-4"
          onClick={(e) => {
            if (e.target === e.currentTarget) setOpen(false);
          }}
        >
          <div className="max-h-[92vh] w-full max-w-xl overflow-y-auto rounded-t-2xl sm:rounded-2xl">
            <CloneWebAppForm
              projectSlug={projectSlug}
              fetchImpl={fetchImpl}
              onCancel={() => setOpen(false)}
            />
          </div>
        </div>
      ) : null}
    </>
  );
}
