"use client";

/**
 * `/recordings/[id]` — one capture in full: editable title + star, the stored
 * audio with tap-to-seek transcript rows, lang/emotion chips per segment,
 * client-side `.txt` export, and delete with confirm. While the upstream
 * worker is still transcribing (`processing`) or a live session is open
 * (`recording`), the detail polls until the row settles.
 */
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { useT } from "@/i18n";
import { deleteRecording, getRecording, patchRecording } from "@/lib/recordings/client";
import {
  emotionEmoji,
  formatDuration,
  langLabel,
  recordingTitle,
  segmentTimestamp,
  sourceGlyph,
} from "@/lib/recordings/display";
import type { RecordingDetail as RecordingDetailData, RecordingSegment } from "@/lib/recordings/types";

const POLL_MS = 5000;

function exportText(rec: RecordingDetailData): string {
  const lines = rec.segments.map(
    (s) => `[${segmentTimestamp(s.t0_s)}]${s.lang ? ` (${langLabel(s.lang)})` : ""} ${s.text}`,
  );
  return `${recordingTitle(rec.title, rec.started_at)}\n${rec.started_at}\n\n${lines.join("\n")}\n`;
}

function TranscriptRow({
  segment,
  onSeek,
}: {
  segment: RecordingSegment;
  onSeek(t0S: number): void;
}) {
  const emoji = emotionEmoji(segment.emotion);
  return (
    <li className="flex items-baseline gap-2">
      <button
        type="button"
        onClick={() => onSeek(segment.t0_s)}
        data-appmcp-hint="Seek the audio to this transcript segment"
        className="shrink-0 rounded font-mono text-[11px] tabular-nums text-[var(--color-accent)] hover:underline"
      >
        {segmentTimestamp(segment.t0_s)}
      </button>
      <span className="min-w-0 flex-1 text-sm leading-5 text-[var(--color-fg)]">{segment.text}</span>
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

export function RecordingDetail({ initial }: { initial: RecordingDetailData }) {
  const t = useT("recordings");
  const router = useRouter();
  const [rec, setRec] = useState(initial);
  const [title, setTitle] = useState(initial.title ?? "");
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement>(null);

  // `recording`/`processing` settle into `ready`/`failed` upstream — poll.
  useEffect(() => {
    if (rec.status !== "recording" && rec.status !== "processing") return;
    const timer = window.setInterval(async () => {
      try {
        const next = await getRecording(rec.id);
        setRec(next);
      } catch {
        // A failed poll just means the next tick retries.
      }
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [rec.id, rec.status]);

  const saveTitle = async () => {
    const next = title.trim();
    if (next === (rec.title ?? "")) return;
    try {
      const updated = await patchRecording(rec.id, { title: next });
      setRec((prev) => ({ ...prev, title: updated.title ?? next }));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("saveFailed"));
    }
  };

  const toggleStar = async () => {
    const starred = !rec.starred;
    setRec((prev) => ({ ...prev, starred }));
    try {
      await patchRecording(rec.id, { starred });
    } catch (err) {
      setRec((prev) => ({ ...prev, starred: !starred }));
      setError(err instanceof Error ? err.message : t("saveFailed"));
    }
  };

  const onSeek = (t0S: number) => {
    const audio = audioRef.current;
    if (!audio) return;
    audio.currentTime = t0S;
    void audio.play().catch(() => undefined);
  };

  const onExport = () => {
    const blob = new Blob([exportText(rec)], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${rec.id}.txt`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const onDelete = async () => {
    try {
      await deleteRecording(rec.id);
      router.replace("/recordings");
    } catch (err) {
      setConfirming(false);
      setError(err instanceof Error ? err.message : t("deleteFailed"));
    }
  };

  const started = new Date(rec.started_at);

  return (
    <div data-component="RecordingDetail" className="space-y-4">
      <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
        <div className="flex items-start gap-2">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={() => void saveTitle()}
            onKeyDown={(e) => {
              if (e.key === "Enter") (e.target as HTMLInputElement).blur();
            }}
            placeholder={recordingTitle(null, rec.started_at)}
            aria-label={t("titleLabel")}
            data-appmcp-hint="Edit the recording title"
            className="min-w-0 flex-1 rounded-lg border border-transparent bg-transparent px-2 py-1 text-base font-semibold text-[var(--color-fg)] placeholder:text-[var(--color-muted)] hover:border-[var(--color-border)] focus:border-[var(--color-accent)] focus:outline-none"
          />
          <button
            type="button"
            onClick={() => void toggleStar()}
            data-appmcp-hint="Star or unstar the recording"
            aria-label={rec.starred ? t("unstar") : t("star")}
            aria-pressed={rec.starred}
            className="shrink-0 rounded-lg px-2 py-1 text-lg transition-colors hover:bg-[var(--color-surface-2)]"
          >
            <span aria-hidden>{rec.starred ? "★" : "☆"}</span>
          </button>
        </div>
        <p className="mt-1 px-2 text-xs text-[var(--color-muted)]">
          <span aria-hidden>{sourceGlyph(rec.source)} </span>
          {t(`source.${rec.source}`)}
          {" · "}
          {started.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
          {" · "}
          {formatDuration(rec.duration_s)}
          {rec.lang ? ` · ${langLabel(rec.lang)}` : ""}
        </p>
        {rec.status !== "ready" ? (
          <p className="mt-2 px-2 text-xs text-[var(--color-muted)]">
            {t(`statusNote.${rec.status}`)}
          </p>
        ) : null}
        {rec.audio_url ? (
          <audio ref={audioRef} controls preload="metadata" src={rec.audio_url} className="mt-3 w-full" />
        ) : null}
      </div>

      {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}

      <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
        <h2 className="mb-3 text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
          {t("transcript")}
        </h2>
        {rec.segments.length === 0 ? (
          <p className="text-sm text-[var(--color-muted)]">{t("noTranscript")}</p>
        ) : (
          <ul className="space-y-2.5">
            {rec.segments.map((segment) => (
              <TranscriptRow key={segment.id} segment={segment} onSeek={onSeek} />
            ))}
          </ul>
        )}
      </div>

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={onExport}
          data-appmcp-hint="Export the transcript as a text file"
          disabled={rec.segments.length === 0}
          className="flex-1 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] py-2.5 text-sm font-medium text-[var(--color-fg)] transition-colors hover:border-[var(--color-accent)] disabled:opacity-50"
        >
          {t("exportTxt")}
        </button>
        <button
          type="button"
          onClick={() => setConfirming(true)}
          data-appmcp-hint="Delete this recording"
          className="flex-1 rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-surface)] py-2.5 text-sm font-medium text-[var(--color-danger)] transition-colors hover:bg-[var(--color-surface-2)]"
        >
          {t("delete")}
        </button>
      </div>

      {confirming ? (
        <ConfirmDialog
          title={t("deleteTitle")}
          body={t("deleteBody")}
          confirmLabel={t("delete")}
          onConfirm={onDelete}
          onCancel={() => setConfirming(false)}
        />
      ) : null}
    </div>
  );
}
