"use client";

/**
 * The persistent record widget — one instance mounted in the root layout, so
 * the capture UI floats over every page and keeps running across navigations.
 * Three visual states (Canva DAHfeLNmOxA):
 *
 *   idle      → red mic FAB, bottom-right above the lead-chat FAB
 *   recording → pill: ● elapsed · VU bars · latest transcript line · ⏸ ■
 *   expanded  → half-sheet: live transcript, lang-hint chips, controls
 *
 * `saved`/`error` reuse the pill briefly (auto-dismiss / ✕ dismiss).
 */
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { useRecording } from "@/components/recordings/RecordingProvider";
import { useT } from "@/i18n";
import { emotionEmoji, formatElapsed, langLabel, segmentTimestamp } from "@/lib/recordings/display";
import { LANGUAGE_HINTS, type RecordingSegment } from "@/lib/recordings/types";

/** Signed-out / public surfaces never show a capture affordance. */
const HIDDEN_PREFIXES = [
  "/login",
  "/activate",
  "/setup",
  "/go",
  "/fb",
  "/secret",
  "/survey",
  "/link-project",
  "/not-available",
  "/default-profile-only",
];

const PILL_BOTTOM = "calc(var(--safe-bottom) + 5.25rem)";

function VuBars({ levels }: { levels: number[] }) {
  const bars = levels.slice(-12);
  return (
    <span aria-hidden className="flex h-5 items-end gap-[3px]">
      {bars.map((level, i) => (
        <span
          key={i}
          className="w-[3px] rounded-full bg-[var(--color-danger)]"
          style={{ height: `${Math.max(3, Math.round(4 + level * 14))}px`, opacity: 0.45 + (i / Math.max(1, bars.length)) * 0.55 }}
        />
      ))}
    </span>
  );
}

function TranscriptRow({ segment }: { segment: RecordingSegment }) {
  const emoji = emotionEmoji(segment.emotion);
  return (
    <li className="flex items-baseline gap-2">
      <span className="shrink-0 font-mono text-[11px] tabular-nums text-[var(--color-muted)]">
        {segmentTimestamp(segment.t0_s)}
      </span>
      <span className="min-w-0 flex-1 text-sm leading-5 text-[var(--color-fg)]">
        {segment.text}
      </span>
      {langLabel(segment.lang) ? (
        <span className="shrink-0 rounded-full border border-[var(--color-border)] px-1.5 py-0.5 text-[10px] font-semibold uppercase text-[var(--color-muted)]">
          {langLabel(segment.lang)}
        </span>
      ) : null}
      {emoji ? (
        <span aria-hidden className="shrink-0 text-sm">
          {emoji}
        </span>
      ) : null}
    </li>
  );
}

export function RecordWidget() {
  const rec = useRecording();
  const t = useT("recordings");
  const pathname = usePathname();
  const [expanded, setExpanded] = useState(false);
  const scrollRef = useRef<HTMLUListElement>(null);
  const latest = rec.segments.at(-1)?.text?.trim() ?? "";

  // Keep the transcript pinned to the newest line.
  useEffect(() => {
    const list = scrollRef.current;
    if (expanded && list && typeof list.scrollTo === "function") {
      list.scrollTo({ top: list.scrollHeight });
    }
  }, [expanded, rec.segments]);

  // `saved` flashes a confirmation, then the widget returns to the FAB.
  useEffect(() => {
    if (rec.state !== "saved") return;
    const timer = window.setTimeout(() => rec.reset(), 2500);
    return () => window.clearTimeout(timer);
  }, [rec]);

  if (HIDDEN_PREFIXES.some((p) => pathname === p || pathname.startsWith(`${p}/`))) {
    return null;
  }

  const pauseButton = (
    <button
      type="button"
      onClick={rec.state === "paused" ? rec.resume : rec.pause}
      aria-label={rec.state === "paused" ? t("resume") : t("pause")}
      data-appmcp-hint="Pause or resume the recording"
      className="flex h-9 w-9 items-center justify-center rounded-full text-[var(--color-fg)] transition-colors hover:bg-[var(--color-surface-2)]"
    >
      <span aria-hidden>{rec.state === "paused" ? "▶" : "⏸"}</span>
    </button>
  );
  const stopButton = (
    <button
      type="button"
      onClick={() => {
        setExpanded(false);
        rec.stopAndSave();
      }}
      aria-label={t("stopSave")}
      data-appmcp-hint="Stop recording and save it"
      className="flex h-9 w-9 items-center justify-center rounded-full text-[var(--color-danger)] transition-colors hover:bg-[var(--color-surface-2)]"
    >
      <span aria-hidden>■</span>
    </button>
  );

  if (rec.state === "idle") {
    return (
      <button
        type="button"
        data-component="RecordWidget"
        data-state="idle"
        onClick={rec.start}
        aria-label={t("startRecording")}
        data-appmcp-hint="Start a new audio recording"
        className="fixed z-40 flex h-14 w-14 items-center justify-center rounded-full text-xl text-white shadow-lg"
        style={{
          right: "1rem",
          bottom: PILL_BOTTOM,
          background: "linear-gradient(135deg, var(--color-danger), #b91c1c)",
        }}
      >
        <span aria-hidden>🎙</span>
      </button>
    );
  }

  // The expanded half-sheet over the current page.
  if (expanded && (rec.state === "recording" || rec.state === "paused")) {
    return (
      <div data-component="RecordWidget" data-state="expanded">
        <div
          className="fixed inset-0 z-[65] bg-black/50"
          onClick={() => setExpanded(false)}
          aria-hidden
        />
        <section
          aria-label={t("recordingSheet")}
          className="fixed inset-x-0 bottom-0 z-[70] flex max-h-[70dvh] flex-col rounded-t-3xl border border-b-0 border-[var(--color-border)] bg-[var(--color-surface)] shadow-2xl"
        >
          <header className="flex items-center gap-3 border-b border-[var(--color-border)] px-4 py-3">
            <span
              aria-hidden
              className={`h-2.5 w-2.5 rounded-full bg-[var(--color-danger)]${
                rec.state === "recording" ? " animate-pulse" : ""
              }`}
            />
            <span className="font-mono text-sm font-semibold tabular-nums text-[var(--color-fg)]">
              {formatElapsed(rec.elapsedS)}
            </span>
            <span className="text-sm font-medium text-[var(--color-muted)]">
              {rec.state === "paused" ? t("pausedLabel") : t("recordingLabel")}
            </span>
            <div className="flex-1" />
            <div className="flex items-center gap-1" role="group" aria-label={t("languageHint")}>
              {LANGUAGE_HINTS.map((hint) => (
                <button
                  key={hint}
                  type="button"
                  onClick={() => rec.setLanguageHint(hint)}
                  data-appmcp-hint={`Language hint: ${hint}`}
                  aria-pressed={rec.languageHint === hint}
                  className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold uppercase transition-colors${
                    rec.languageHint === hint
                      ? " border-[var(--color-accent)] bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                      : " border-[var(--color-border)] text-[var(--color-muted)] hover:text-[var(--color-fg)]"
                  }`}
                >
                  {t(`hint.${hint}`)}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => setExpanded(false)}
              aria-label={t("collapse")}
              data-appmcp-hint="Collapse to the recording pill"
              className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--color-muted)] transition-colors hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)]"
            >
              <span aria-hidden>✕</span>
            </button>
          </header>
          <ul
            ref={scrollRef}
            className="min-h-0 flex-1 space-y-2.5 overflow-y-auto px-4 py-3"
            aria-live="polite"
          >
            {rec.segments.length === 0 ? (
              <li className="text-sm text-[var(--color-muted)]">{t("listening")}</li>
            ) : (
              rec.segments.map((segment) => <TranscriptRow key={segment.id} segment={segment} />)
            )}
          </ul>
          <p className="px-4 pb-1 text-[11px] text-[var(--color-muted)]">{t("consentNote")}</p>
          <footer className="flex items-center justify-between border-t border-[var(--color-border)] px-4 py-3">
            <Link
              href="/recordings"
              data-appmcp-hint="Open the recordings library"
              className="text-xs font-medium text-[var(--color-accent)] hover:underline"
            >
              {t("viewLibrary")}
            </Link>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={rec.discard}
                data-appmcp-hint="Discard this recording"
                className="text-xs font-medium text-[var(--color-muted)] hover:text-[var(--color-fg)]"
              >
                {t("discard")}
              </button>
              {pauseButton}
              {stopButton}
            </div>
          </footer>
        </section>
      </div>
    );
  }

  // The pill — recording / paused / saving / saved / error.
  const live = rec.state === "recording" || rec.state === "paused";
  return (
    <div
      data-component="RecordWidget"
      data-state={expanded ? "expanded" : rec.state}
      className="fixed left-1/2 z-[60] w-[min(26rem,calc(100vw-2rem))] -translate-x-1/2"
      style={{ bottom: PILL_BOTTOM }}
    >
      <div className="flex items-center gap-3 rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] py-2 pl-4 pr-2 shadow-xl">
        {rec.state === "error" ? (
          <>
            <span aria-hidden className="text-[var(--color-danger)]">
              ⚠
            </span>
            <span className="min-w-0 flex-1 truncate text-sm text-[var(--color-fg)]" role="alert">
              {rec.error ?? t("saveFailed")}
            </span>
            <button
              type="button"
              onClick={rec.reset}
              aria-label={t("dismiss")}
              data-appmcp-hint="Dismiss the recording error"
              className="flex h-9 w-9 items-center justify-center rounded-full text-[var(--color-muted)] transition-colors hover:bg-[var(--color-surface-2)]"
            >
              <span aria-hidden>✕</span>
            </button>
          </>
        ) : rec.state === "saving" ? (
          <>
            <span aria-hidden className="h-2.5 w-2.5 animate-pulse rounded-full bg-[var(--color-danger)]" />
            <span className="flex-1 text-sm text-[var(--color-fg)]">{t("saving")}</span>
          </>
        ) : rec.state === "saved" ? (
          <>
            <span aria-hidden className="text-[var(--color-success,#4ade80)]">✓</span>
            <Link
              href="/recordings"
              data-appmcp-hint="Open the recordings library"
              className="min-w-0 flex-1 truncate text-sm text-[var(--color-fg)]"
            >
              {t("savedNotice")}
            </Link>
          </>
        ) : (
          <>
            <button
              type="button"
              onClick={() => setExpanded(true)}
              aria-label={t("expandRecording")}
              data-appmcp-hint="Expand the live transcript"
              className="flex min-w-0 flex-1 items-center gap-3 text-left"
            >
              <span
                aria-hidden
                className={`h-2.5 w-2.5 shrink-0 rounded-full bg-[var(--color-danger)]${
                  rec.state === "recording" ? " animate-pulse" : ""
                }`}
              />
              <span className="shrink-0 font-mono text-sm font-semibold tabular-nums text-[var(--color-fg)]">
                {formatElapsed(rec.elapsedS)}
              </span>
              <VuBars levels={rec.levels} />
              <span className="min-w-0 flex-1 truncate text-sm text-[var(--color-muted)]">
                {latest || t("listening")}
              </span>
            </button>
            {live ? pauseButton : null}
            {live ? stopButton : null}
          </>
        )}
      </div>
    </div>
  );
}
