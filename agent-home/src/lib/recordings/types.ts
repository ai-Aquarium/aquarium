/**
 * The frozen recordings contract (plans/2027-01-02-audio-archive-pipeline.md):
 * the exact shapes every `/api/recordings*` BFF route forwards between the
 * browser and the Python recordings API. `t0_s` / `t1_s` / `duration_s` are
 * float seconds; `emotion` / `event` are SenseVoice tag strings or `null`.
 *
 * Shared between the BFF routes, the shell-level `RecordingProvider`, and the
 * `/recordings` pages — one place to change when the contract moves.
 */

/** Languages SenseVoice reports per segment (auto-detected). */
export type RecordingLang = "en" | "zh" | "yue" | "ja" | "ko";

/** The capture-time language hint; `auto` leaves detection to the engine. */
export type LanguageHint = "auto" | RecordingLang;

export const LANGUAGE_HINTS: readonly LanguageHint[] = ["auto", "en", "yue"];

export type RecordingSource = "widget" | "upload" | "folder" | "gateway";

export const RECORDING_SOURCES: readonly RecordingSource[] = [
  "widget",
  "upload",
  "folder",
  "gateway",
];

export type RecordingStatus = "recording" | "processing" | "ready" | "failed";

/** One transcribed utterance (a VAD pause or the ~10 s cap splits it). */
export interface RecordingSegment {
  id: string;
  seq: number;
  t0_s: number;
  t1_s: number;
  text: string;
  lang: RecordingLang | string;
  emotion: string | null;
  event: string | null;
}

/** A row in `GET /api/recordings` — the library list. */
export interface RecordingSummary {
  id: string;
  title: string | null;
  source: RecordingSource;
  status: RecordingStatus;
  started_at: string;
  duration_s: number | null;
  lang: string | null;
  segment_count: number;
  emotions: string[];
  starred: boolean;
}

export interface RecordingsListResponse {
  recordings: RecordingSummary[];
  total: number;
}

/** `POST /api/recordings` → 201. */
export interface RecordingStartResponse {
  id: string;
  status: "recording";
  started_at: string;
}

/** `POST /api/recordings/{id}/segments` — usually one new segment. */
export interface RecordingSegmentsResponse {
  segments: RecordingSegment[];
}

/** `POST /api/recordings/{id}/finalize`. */
export interface RecordingFinalizeResponse {
  id: string;
  status: "ready";
  duration_s: number;
  segment_count: number;
}

/** `GET /api/recordings/{id}` — the detail page's payload. */
export interface RecordingDetail {
  id: string;
  title: string | null;
  source: RecordingSource;
  status: RecordingStatus;
  started_at: string;
  duration_s: number | null;
  lang: string | null;
  starred: boolean;
  /** Same-origin `/api/recordings/{id}/audio` path — usable as `<audio src>`. */
  audio_url: string;
  segments: RecordingSegment[];
}

/** `POST /api/recordings/import` → transcription happens asynchronously. */
export interface RecordingImportResponse {
  id: string;
  status: "processing";
}

/** Filters of `GET /api/recordings` (all optional, all verbatim). */
export interface RecordingsQuery {
  from?: string;
  to?: string;
  lang?: string;
  source?: RecordingSource;
  q?: string;
  starred?: boolean;
  limit?: number;
  offset?: number;
}

/** `PATCH /api/recordings/{id}` — the only editable fields. */
export interface RecordingPatch {
  title?: string;
  starred?: boolean;
}

/** `POST /api/recordings` body. */
export interface RecordingStartInput {
  source: RecordingSource;
  language_hint?: LanguageHint | string;
  title?: string;
}

/** `POST /api/recordings/{id}/finalize` body. */
export interface RecordingFinalizeInput {
  duration_s?: number;
  title?: string;
}
