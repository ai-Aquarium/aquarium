/**
 * Display helpers for the recordings surface — pure, client- and server-safe.
 */

/** `3725` → `"1:02:05"`; `75` → `"1:15"` — the pill/sheet elapsed clock. */
export function formatElapsed(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(sec).padStart(2, "0");
  return h > 0 ? `${h}:${mm}:${ss}` : `${m}:${ss}`;
}

/** `1530` → `"26m"`; `62` → `"1m"` — the list row's compact duration. */
export function formatDuration(durationS: number | null | undefined): string {
  if (durationS == null || !Number.isFinite(durationS)) return "–";
  const minutes = Math.max(0, Math.round(durationS / 60));
  if (minutes < 60) return `${minutes}m`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? `${h}h ${m}m` : `${h}h`;
}

/** `12:19` — the transcript row's capture timestamp (seconds → mm:ss). */
export function segmentTimestamp(t0S: number): string {
  return formatElapsed(t0S);
}

/** SenseVoice emotion tag → emoji (uppercase tags; unknown tags get none). */
export function emotionEmoji(emotion: string | null | undefined): string {
  switch ((emotion ?? "").toUpperCase()) {
    case "HAPPY":
      return "😊";
    case "SAD":
      return "😢";
    case "ANGRY":
      return "😠";
    case "FEARFUL":
      return "😨";
    case "DISGUSTED":
      return "🤢";
    case "SURPRISED":
      return "😮";
    case "NEUTRAL":
      return "";
    default:
      return "";
  }
}

/** The short uppercase chip label for a lang tag (`"yue"` → `"YUE"`). */
export function langLabel(lang: string | null | undefined): string {
  return (lang ?? "").trim().toUpperCase();
}

/** Source badge glyph for the library list rows. */
export function sourceGlyph(source: string): string {
  switch (source) {
    case "widget":
      return "🎙";
    case "upload":
      return "⬆";
    case "folder":
      return "📁";
    case "gateway":
      return "⇄";
    default:
      return "🎙";
  }
}

/** Title fallback when a recording has none: "Recording · 14:20". */
export function recordingTitle(title: string | null, startedAt: string): string {
  const trimmed = title?.trim();
  if (trimmed) return trimmed;
  const time = new Date(startedAt).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  return `Recording · ${time}`;
}
