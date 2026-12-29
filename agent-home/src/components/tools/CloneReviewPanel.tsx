"use client";

import { useState } from "react";

import { CloneLinksTable } from "@/components/tools/CloneLinksTable";
import { useT } from "@/i18n/client";
import type { CloneReviewData } from "@/types";

function pct(done: number, total: number): number {
  if (total <= 0) return 100;
  return Math.round((done / total) * 100);
}

/**
 * App review → Original vs Clone side-by-side comparison, Parity report, and
 * Copy-check warnings (Figma 274-278 desktop / 274-421 mobile).
 * Positioned directly above the existing "Open preview" / "Make it live" actions.
 */
export function CloneReviewPanel({ review }: { review: CloneReviewData }) {
  const t = useT("tools");
  const [activeIndex, setActiveIndex] = useState(0);
  const screens = review.screens;
  const activeScreen = screens[activeIndex] ?? screens[0] ?? null;

  const routesPct = pct(review.routes_implemented, review.routes_total);
  const endpointsPct = pct(review.endpoints_implemented, review.endpoints_total);
  const warnings = review.copy_warnings;

  return (
    <div
      data-component="CloneReviewPanel"
      className="flex flex-col gap-3.5 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/40 p-3.5"
    >
      {/* Original vs Clone screenshots */}
      {screens.length > 0 ? (
        <section aria-label={t("clone.review.heading")} className="flex flex-col gap-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--color-muted)]">
              {t("clone.review.heading")}
            </h3>
            {screens.length > 0 ? (
              <div role="tablist" aria-label={t("clone.review.heading")} className="flex flex-wrap gap-1.5">
                {screens.map((screen, idx) => {
                  const selected = idx === activeIndex;
                  return (
                    <button
                      key={screen.id}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      data-action={`clone-review-tab-${screen.id}`}
                      data-appmcp-hint={`Compare ${screen.title} screen`}
                      onClick={() => setActiveIndex(idx)}
                      className={`inline-flex min-h-[32px] items-center gap-1 rounded-lg border px-2.5 text-xs font-medium transition-colors ${
                        selected
                          ? "border-[var(--color-accent)] bg-[var(--color-accent)]/15 text-[var(--color-accent)]"
                          : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)] hover:text-[var(--color-fg)]"
                      }`}
                    >
                      <span>{screen.title}</span>
                      <span className="font-mono text-[11px]">{screen.parity_pct}%</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {activeScreen ? (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {/* Original */}
              <figure
                data-testid="clone-review-original"
                className="flex flex-col overflow-hidden rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)]"
              >
                <figcaption className="flex items-center justify-between gap-2 border-b border-[var(--color-border)] px-3 py-2 text-xs">
                  <span className="font-semibold text-[var(--color-fg)]">
                    {t("clone.review.original")}
                  </span>
                  <span className="truncate font-mono text-[11px] text-[var(--color-muted)]">
                    {activeScreen.original_label || `${review.source_site}${activeScreen.route}`}
                  </span>
                </figcaption>
                <div className="flex min-h-[160px] items-center justify-center bg-[var(--color-surface-2)]/70 p-2">
                  {activeScreen.original_screenshot ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={activeScreen.original_screenshot}
                      alt={`${t("clone.review.original")} — ${activeScreen.title}`}
                      className="max-h-64 w-full rounded-lg object-contain"
                    />
                  ) : (
                    <p className="text-xs text-[var(--color-muted)]">
                      {t("clone.review.noScreenshot")}
                    </p>
                  )}
                </div>
              </figure>

              {/* Clone (clean-room) */}
              <figure
                data-testid="clone-review-clone"
                className="flex flex-col overflow-hidden rounded-xl border border-[var(--color-accent)]/40 bg-[var(--color-surface)]"
              >
                <figcaption className="flex items-center justify-between gap-2 border-b border-[var(--color-border)] px-3 py-2 text-xs">
                  <span className="font-semibold text-[var(--color-accent)]">
                    {t("clone.review.clone")}
                  </span>
                  <span className="truncate font-mono text-[11px] text-[var(--color-muted)]">
                    {activeScreen.clone_label || activeScreen.route}
                  </span>
                </figcaption>
                <div className="flex min-h-[160px] items-center justify-center bg-[var(--color-surface-2)]/70 p-2">
                  {activeScreen.clone_screenshot ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={activeScreen.clone_screenshot}
                      alt={`${t("clone.review.clone")} — ${activeScreen.title}`}
                      className="max-h-64 w-full rounded-lg object-contain"
                    />
                  ) : (
                    <p className="text-xs text-[var(--color-muted)]">
                      {t("clone.review.noScreenshot")}
                    </p>
                  )}
                </div>
              </figure>
            </div>
          ) : null}
        </section>
      ) : null}

      {/* Parity report */}
      <section
        data-testid="clone-parity-report"
        aria-label={t("clone.review.parityHeading")}
        className="flex flex-col gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3"
      >
        <h4 className="text-xs font-semibold uppercase tracking-wider text-[var(--color-muted)]">
          {t("clone.review.parityHeading")}
        </h4>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)]/50 px-3 py-2">
            <p className="text-xs font-semibold text-[var(--color-fg)]">
              {t("clone.review.routesSummary", {
                implemented: review.routes_implemented,
                total: review.routes_total,
                pct: routesPct,
              })}
            </p>
            {review.routes_note ? (
              <p className="mt-0.5 text-[11px] text-[var(--color-muted)]">
                {review.routes_note}
              </p>
            ) : null}
          </div>
          <div className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)]/50 px-3 py-2">
            <p className="text-xs font-semibold text-[var(--color-fg)]">
              {t("clone.review.endpointsSummary", {
                implemented: review.endpoints_implemented,
                total: review.endpoints_total,
                pct: endpointsPct,
              })}
            </p>
            {review.endpoints_note ? (
              <p className="mt-0.5 text-[11px] text-[var(--color-muted)]">
                {review.endpoints_note}
              </p>
            ) : null}
          </div>
        </div>

        {screens.length > 0 ? (
          <ul className="flex flex-col gap-1 pt-1">
            {screens.map((screen) => (
              <li
                key={screen.id}
                className="flex flex-wrap items-center justify-between gap-2 text-xs"
              >
                <span className="font-medium text-[var(--color-fg)]">
                  {screen.title}{" "}
                  <span className="font-mono text-[11px] text-[var(--color-muted)]">
                    ({screen.route})
                  </span>
                </span>
                <span className="text-[var(--color-muted)]">
                  {screen.note
                    ? t("clone.review.screenParityWithNote", {
                        pct: screen.parity_pct,
                        note: screen.note,
                      })
                    : t("clone.review.screenParity", { pct: screen.parity_pct })}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      {review.links?.length ? (
        <CloneLinksTable
          links={review.links}
          clicked={review.links_clicked}
          cloneId={review.can_change_links ? review.clone_id : null}
        />
      ) : null}

      {/* Copy-check warnings */}
      {review.copy_checked === false ? null : (
        <section
          data-testid="clone-copy-check"
          aria-label={
            warnings.length > 0
              ? t("clone.review.copyWarningsHeading", { count: warnings.length })
              : t("clone.review.copyWarningsClean")
          }
          className={`flex flex-col gap-2 rounded-xl border p-3 ${
            warnings.length > 0
              ? "border-[var(--color-warn)]/45 bg-[var(--color-attention-bg)]"
              : "border-[var(--color-success)]/40 bg-[var(--color-success)]/10"
          }`}
        >
          <h4
            className={`text-xs font-semibold ${
              warnings.length > 0
                ? "text-[var(--color-warn-text)]"
                : "text-[var(--color-success)]"
            }`}
          >
            {warnings.length > 0
              ? t("clone.review.copyWarningsHeading", { count: warnings.length })
              : t("clone.review.copyWarningsClean")}
          </h4>

          {warnings.length > 0 ? (
            <ul className="flex flex-col gap-1.5">
              {warnings.map((w, idx) => (
                <li
                  key={w.id ?? `${w.title}-${idx}`}
                  className="rounded-lg border border-[var(--color-warn)]/35 bg-[var(--color-surface)]/80 px-3 py-2 text-xs"
                >
                  <p className="font-semibold text-[var(--color-fg)]">{w.title}</p>
                  <p className="mt-0.5 text-[var(--color-muted)]">
                    {w.detail}
                    {w.file ? (
                      <code className="ml-1.5 rounded bg-[var(--color-surface-2)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--color-fg)]">
                        {w.line ? `${w.file}:${w.line}` : w.file}
                      </code>
                    ) : null}
                  </p>
                </li>
              ))}
            </ul>
          ) : null}

          <div className="flex flex-wrap gap-1.5 text-[11px]">
            <span className="rounded-full border border-[var(--color-success)]/35 bg-[var(--color-surface)]/80 px-2.5 py-0.5 font-medium text-[var(--color-success)]">
              {t("clone.review.copiedChunks", { count: review.copied_js_css_chunks ?? 0 })}
            </span>
            <span className="rounded-full border border-[var(--color-success)]/35 bg-[var(--color-surface)]/80 px-2.5 py-0.5 font-medium text-[var(--color-success)]">
              {t("clone.review.copiedAssets", { count: review.copied_images_fonts ?? 0 })}
            </span>
            {review.secrets_in_spec != null ? (
              <span className="rounded-full border border-[var(--color-success)]/35 bg-[var(--color-surface)]/80 px-2.5 py-0.5 font-medium text-[var(--color-success)]">
                {t("clone.review.secretsInSpec", { count: review.secrets_in_spec })}
              </span>
            ) : null}
          </div>
        </section>
      )}
    </div>
  );
}
