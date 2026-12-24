"use client";

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { ActionButton } from "@/components/projects/ActionButton";
import { useT } from "@/i18n/client";
import { lockBodyScroll } from "@/lib/body-scroll-lock";
import { useHydrated } from "@/lib/use-hydrated";

import { appIconColor, appIconHex } from "./appIconColor";

export type LiveVisibility = "private" | "shared";

export interface MakeItLiveTarget {
  name: string;
  displayName: string;
  previewPath: string;
  livePath: string;
  icon?: string | null;
  iconColor?: string | null;
  iconSource?: string | null;
  iconAssetId?: string | null;
  initialVisibility?: LiveVisibility;
}

function monogramOf(name: string): string {
  const words = name.split(/[\s_-]+/).filter(Boolean);
  const letters = words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? "?").slice(0, 2);
  return letters.toUpperCase();
}

/**
 * Confirmation modal (desktop) / bottom sheet (mobile) for promoting a preview
 * app to its live address. Esc, backdrop click, and Cancel dismiss it cleanly.
 */
export function MakeItLiveDialog({
  target,
  busy = false,
  onConfirm,
  onClose,
}: {
  target: MakeItLiveTarget;
  busy?: boolean;
  onConfirm: (visibility: LiveVisibility) => void;
  onClose: () => void;
}) {
  const t = useT("tools");
  const hydrated = useHydrated();
  const [visibility, setVisibility] = useState<LiveVisibility>(target.initialVisibility ?? "private");

  useEffect(() => lockBodyScroll(), []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  const color = appIconHex(appIconColor(target.name, target.iconColor));
  const image =
    (target.iconSource === "uploaded" || target.iconSource === "favicon") && target.iconAssetId
      ? `/api/files/${encodeURIComponent(target.iconAssetId)}/content`
      : null;
  const glyph = target.icon?.trim() || monogramOf(target.displayName);

  const dialog = (
    <div
      data-component="MakeItLiveDialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby="make-it-live-title"
      className="fixed inset-0 z-[70] flex items-end justify-center bg-black/60 p-0 sm:items-center sm:p-4"
      onClick={() => {
        if (!busy) onClose();
      }}
    >
      <div
        className="max-h-[92vh] w-full max-w-lg overflow-y-auto rounded-t-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5 pb-[calc(1.25rem+var(--safe-bottom))] sm:rounded-2xl sm:p-6 sm:pb-6"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--color-border)] sm:hidden" aria-hidden="true" />
        <div className="flex items-start justify-between gap-3">
          <h2 id="make-it-live-title" className="text-lg font-semibold text-[var(--color-fg)]">
            {t("makeLive.title", { name: target.displayName })}
          </h2>
          <button
            type="button"
            disabled={busy}
            aria-label={t("sheet.close")}
            data-appmcp-hint="Close the make it live dialog"
            onClick={onClose}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl text-sm text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] disabled:opacity-50"
          >
            ✕
          </button>
        </div>

        <div className="mt-3 flex items-center gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] p-3">
          <span className="relative inline-flex h-10 w-10 shrink-0" aria-hidden="true">
            <span
              className="flex h-10 w-10 items-center justify-center overflow-hidden rounded-[22%] text-sm font-semibold text-white"
              style={{ background: color }}
            >
              {image ? (
                // eslint-disable-next-line @next/next/no-img-element -- user asset, already sized
                <img src={image} alt="" className="h-full w-full object-cover" />
              ) : (
                glyph
              )}
            </span>
            <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full border-2 border-[var(--color-surface-2)] bg-[var(--color-accent)]" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold text-[var(--color-fg)]">{target.displayName}</p>
            <p className="break-all text-xs text-[var(--color-muted)]">
              {target.previewPath} → {target.livePath}
            </p>
          </div>
        </div>

        <div className="mt-5">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--color-muted)]">
            {t("makeLive.whatHappens")}
          </p>
          <ul className="mt-2.5 flex flex-col gap-3">
            <li className="flex items-start gap-3">
              <span
                aria-hidden="true"
                className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-accent)]"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <circle cx="12" cy="12" r="10" />
                  <path d="M2 12h20M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
                </svg>
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium text-[var(--color-fg)]">{t("makeLive.stepAddressTitle")}</p>
                <p className="text-xs text-[var(--color-muted)]">
                  {t("makeLive.stepAddressBody", { livePath: target.livePath })}
                </p>
              </div>
            </li>
            <li className="flex items-start gap-3">
              <span
                aria-hidden="true"
                className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-accent)]"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <ellipse cx="12" cy="5" rx="9" ry="3" />
                  <path d="M3 5v14c0 1.66 4.03 3 9 3s9-1.34 9-3V5" />
                  <path d="M3 12c0 1.66 4.03 3 9 3s9-1.34 9-3" />
                </svg>
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium text-[var(--color-fg)]">{t("makeLive.stepDbTitle")}</p>
                <p className="text-xs text-[var(--color-muted)]">{t("makeLive.stepDbBody")}</p>
              </div>
            </li>
            <li className="flex items-start gap-3">
              <span
                aria-hidden="true"
                className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-accent)]"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <polygon points="12 2 2 7 12 12 22 7 12 2" />
                  <polyline points="2 17 12 22 22 17" />
                  <polyline points="2 12 12 17 22 12" />
                </svg>
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium text-[var(--color-fg)]">{t("makeLive.stepPreviewTitle")}</p>
                <p className="text-xs text-[var(--color-muted)]">{t("makeLive.stepPreviewBody")}</p>
              </div>
            </li>
          </ul>
        </div>

        <fieldset className="mt-5">
          <legend className="text-[11px] font-semibold uppercase tracking-wider text-[var(--color-muted)]">
            {t("makeLive.whoCanSee")}
          </legend>
          <div className="mt-2.5 flex flex-col gap-2" role="radiogroup" aria-label={t("makeLive.whoCanSee")}>
            {(["private", "shared"] as const).map((opt) => {
              const selected = visibility === opt;
              return (
                <button
                  key={opt}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  disabled={busy}
                  data-visibility-option={opt}
                  data-appmcp-hint={
                    opt === "private"
                      ? "Keep the live app visible only to you"
                      : "Share the live app with everyone on this box"
                  }
                  onClick={() => setVisibility(opt)}
                  className={`flex min-h-[44px] w-full items-start gap-3 rounded-xl border p-3 text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] disabled:opacity-60 ${
                    selected
                      ? "border-[var(--color-accent)] bg-[var(--color-accent)]/10"
                      : "border-[var(--color-border)] bg-[var(--color-surface-2)]/60 hover:bg-[var(--color-surface-2)]"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className={`mt-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full border-2 ${
                      selected ? "border-[var(--color-accent)]" : "border-[var(--color-muted)]"
                    }`}
                  >
                    {selected ? <span className="h-2 w-2 rounded-full bg-[var(--color-accent)]" /> : null}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-[var(--color-fg)]">
                      {opt === "private" ? t("makeLive.privateTitle") : t("makeLive.sharedTitle")}
                    </p>
                    <p className="text-xs text-[var(--color-muted)]">
                      {opt === "private" ? t("makeLive.privateBody") : t("makeLive.sharedBody")}
                    </p>
                  </div>
                </button>
              );
            })}
          </div>
        </fieldset>

        <div className="mt-5 flex items-center justify-end gap-2">
          <button
            type="button"
            disabled={busy}
            data-action="cancel-make-live"
            data-appmcp-hint="Cancel making this app live"
            onClick={onClose}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] disabled:opacity-50"
          >
            {t("confirm.cancel")}
          </button>
          <ActionButton
            busy={busy}
            pendingLabel={t("appCard.makingLive")}
            data-action="confirm-make-live"
            data-appmcp-deny="consent"
            data-appmcp-hint="Confirm and make this app live"
            onClick={() => onConfirm(visibility)}
            className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] disabled:opacity-60"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path d="M12 19V5M5 12l7-7 7 7" />
              <path d="M5 19h14" />
            </svg>
            {t("actions.promote")}
          </ActionButton>
        </div>
      </div>
    </div>
  );

  return hydrated ? createPortal(dialog, document.body) : dialog;
}
