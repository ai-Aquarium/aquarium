# Audio Archive Pipeline — live streaming + batch ingest (SenseVoice)

**Status:** PLAN · **Author:** Devin · **Date:** 2027-01-02
**Ask:** "record everything — conversations, meetings, phone calls — so the agent can recall it without fetching from other sources." English + Cantonese, offline (no cloud STT).

## Goal / non-goal

- **Goal 1 (streaming):** a **persistent record widget** that floats above every agent-home page — start/stop/view from anywhere; recording continues while navigating between pages (mini-player pattern). A `/recordings` page hosts the library.
- **Goal 2 (batch):** audio files dropped into a watched folder (Voice Memos, OpenWhispr meeting output, etc.) are transcribed and ingested into the searchable documents store.
- **Non-goal:** in-browser WASM STT (agent-home is useless without the box anyway); true token-level streaming (SenseVoice is a batch encoder — see below).

## Key constraint — SenseVoice is not a streaming model

SenseVoice-Small (Alibaba FunASR, MIT, ~234M params, en/zh/**yue**/ja/ko + emotion/event tags) is an **offline (batch) encoder** — no streaming variant. "Streaming" is achieved the way OpenWhispr and most products do it: **VAD-segmented pseudo-streaming**:

1. browser sends small audio chunks over a WebSocket;
2. server buffers + runs VAD (silero-vad);
3. on each utterance boundary (~1–10 s of speech), the segment is handed to SenseVoice;
4. partial transcript segments stream back and append on screen.

At ~0.3× real-time on the CX43's 8 vCPU this yields captions every few seconds — perceptually "live." True sub-second streaming would need a different model family (paraformer-streaming, zipformer) which lacks first-class Cantonese — rejected.

## Architecture

```
agent-home (Next.js)                 web_server :9119            hermes-stt :8792 (new sidecar)
─────────────────                    ────────────────            ─────────────────────────────
/recordings page ──WS──→  /api/audio/stream (auth-gated) ──WS──→ WS /stream
  live transcript                       proxy + session cookie      silero-vad → segmenter
                                                                    → SenseVoice (sherpa-onnx,
                                                                      int8, warm in RAM)
Folder drop:                                   │                    POST /transcribe (batch file)
/opt/data/recordings/incoming/                 │                    GET /health
(Voice Memos/OpenWhispr/Syncthing)             ▼
        │                          recordings_api (new module)
        └──► systemd timer / cron job ──► transcribe each file ──► transcript + metadata
                                                                        │
                                                                        ▼
                                              /opt/data/recordings/processed/<date>/
                                              transcripts/*.txt,*.json ──► documents/RAG ingest
                                                                        (same path as uploads)
```

- **`hermes-stt` sidecar** (mirrors `hermes-embed` on :8791): a small FastAPI service holding SenseVoice int8 + silero-vad warm in RAM. Isolated failure domain; the main API's event loop never blocks on audio. `ProtectSystem=strict`, loopback only.
- **web_server** gains a WebSocket proxy `/api/audio/stream` (WS infra exists: `/api/ws`, `/api/pty`) + a thin `recordings_api` (list/get/delete recordings, save live session, stats). Both auth-gated by `gated_auth_middleware` via the `hermes_session_at` cookie.
- **agent-home** adds BFF routes + the `/recordings` page (live view + library) + optional composer mic reusing the same WS.
- **Batch job** — `hermes_cli/recordings_worker.py` run by systemd timer (or `cronjob` skill): scans `incoming/`, POSTs each file to `hermes-stt /transcribe`, writes transcript + JSON sidecar, moves audio to `processed/YYYY-MM-DD/`, calls the documents ingest path.

## Storage layout (box)

```
/opt/data/recordings/
  incoming/                     # drop zone (syncthing/smb/manual)
  processed/YYYY-MM-DD/         # original audio, kept (or ttl-cleaned)
  transcripts/YYYY-MM-DD/*.txt  # plain text
  transcripts/YYYY-MM-DD/*.json # segments, lang, emotion tags, duration, source
recordings.db                   # id, source, started_at, duration, lang, path, status
```

## APIs

**`hermes-stt` (:8792)**
- `WS /stream` — binary frames = opus/pcm chunks; JSON control `{type:"lang_hint","lang":"yue"|"en"|null}`; emits `{type:"segment", id, t0, t1, lang, emotion, text}` and `{type:"final", duration}`
- `POST /transcribe` — multipart file → `{text, segments[], lang, emotion_events[]}`
- `GET /health`

**web_server**
- `WS /api/audio/stream` — auth check, then frames proxied to `hermes-stt`; replies relayed to browser
- `GET /api/recordings` — list w/ filters (date, lang, source, q)
- `GET /api/recordings/{id}` — transcript + segments + audio URL
- `POST /api/recordings` — finalize a live session (audio ref + segments → transcript docs → RAG ingest)
- `DELETE /api/recordings/{id}`; `POST /api/recordings/import` (manual upload, same as folder drop)

**agent-home BFF**
- `app/api/audio/stream/route.ts` — Next.js can't hold a true WS through route handlers; use either (a) direct WS from browser to `agent-home` Node server route (custom server), or (b) simpler: short-POST chunked mode — client POSTs a segment (~every VAD pause or 5 s) to `POST /api/audio/segment`, server forwards to `hermes-stt`, returns text. **Recommend (b) for v1** — no WS plumbing through Next/Caddy, still ~real-time UX; keep WS as phase-2 upgrade on the Python side only.

## Frontend: persistent RecordWidget + `/recordings` library (mobile-first)

**Widget-first capture.** The recorder is NOT page-scoped — it lives in the app shell so it survives navigation:

- `RecordingProvider` (React context in the root layout — layouts persist across App Router navigations, so the `MediaRecorder`/`getUserMedia` stream keeps running while the user moves between pages). Owns the state machine `idle → recording → paused → saving → saved|error`, the audio stream, the segment-POST loop, elapsed timer, and the accumulated transcript segments.
- `RecordWidget.tsx` — rendered once at shell level, reads the provider. Three visual states:
  - **Idle FAB** — mic button floating bottom-right (above bottom nav).
  - **Recording pill** — expanded bubble: red dot + elapsed time + VU bars + the latest transcript line; tap expands; ⏸ / ■ controls. A persistent red indicator makes "recording is on" unmissable (privacy + can't-forget).
  - **Expanded sheet** — half-sheet bottom panel over the current page: full live transcript scrolling, lang/emotion tags per segment, language-hint toggle, pause/resume/stop+save. Collapses back to the pill.
- `RecordingsList.tsx` / `RecordingDetail.tsx` on `/recordings` — library: date-grouped list, search, source badges (mic/sync/upload), per-segment seek, export/share. Tapping the widget while a recording is active jumps to the same transcript via shared state — no separate "live page" needed.
- Composer mic button — optional later; inserts the widget's transcript into the chat draft instead of starting a library recording.

### Mobile mockups (ASCII)

Widget states (overlay on any page):

```
idle            recording (pill)         expanded (half-sheet)
┌───────────┐   ┌───────────────────┐   ┌───────────────────┐
│           │   │ (page content)    │   │ (page content)    │
│           │   │                   │   │  ░ transcript ░   │
│           │   │                   │   │  ░ scrolling  ░   │
│           │   │                   │   │  ░            ░   │
│       ┌───┴─┐ │ ┌───────────────┐ │   ├───────────────────┤
│       │ ⏺ │ │ │● 00:12 ▁▃▅▃ ⏸ ■│ │   │● 12:34 YUE ⏸ ■ ✕ │
│       └───┴─┘ │ └───────────────┘ │   │ 12:19 下個月… 😊  │
└───────────┘   └───────────────────┘   │ 12:11 So the ti…  │
                                        └───────────────────┘
```

Library (`/recordings`):
```
┌───────────────────────────────┐
│ ← Recordings              [⌕] │
│ [All] [Today] [Meetings] [★]  │
│───────────────────────────────│
│ 🎙 Vicky call — pricing  YUE │
│    Today 14:20 · 18m · 😊    │
│ 🎙 Team standup          EN  │
│    Today 09:41 · 42m         │
│ 🎙 OpenWhispr · Zoom     EN  │
│    Yesterday · 55m           │
│───────────────────────────────│
│              ┌─────┐          │
│              │ ⏺   │ ← FAB   │
│              └─────┘          │
└───────────────────────────────┘
```

Live view:
```
┌───────────────────────────────┐
│ ● REC 00:12:34        YUE ▾   │
│ ▁▃▅▇▅▃▁▂▅▇▅▃▁  (VU)          │
│───────────────────────────────│
│ 12:03 多谢晒，咁我哋就照咁做 │
│ 12:11 So the timeline is…    │
│ 12:19 下個月前交份報告  😊    │
│ ░░ typing indicator… ░░      │
│───────────────────────────────│
│   ⏸ pause        ■ stop+save │
└───────────────────────────────┘
```

Detail view = same layout minus REC chrome, plus `<audio>` scrubber + share/export.

## Cantonese specifics

- `lang_hint` toggle per recording: Auto / EN / YUE (auto-detect default; hint fixes short-clip misfires).
- SenseVoice emits `<|yue|><|HAPPY|>`-style tags — strip tags into `lang`/`emotion` fields, keep text clean; store tags for search/filter.
- Mixed code-switch clips are segmented by VAD pauses — each segment can carry a different lang tag (mockup line 2 vs 3).

## Diarization (speaker labels) — phase 2

SenseVoice has no diarization. Options: pyannote-audio on CPU (heavy, HF-gated weights) or a lightweight speaker-change heuristic. Ship v1 without labels; add a `diarize` job later that rewrites stored segments with `speaker` fields.

## Config additions (config.yaml — not env)

```yaml
stt:
  provider: local            # existing path (dictation endpoint) — faster-whisper
recordings:
  enabled: true
  dir: /opt/data/recordings
  engine_url: http://127.0.0.1:8792
  segment_seconds: 30        # max segment length for batch+live
  keep_audio: true
  languages: [en, yue]       # autodetect allowed set
```

## Phasing & effort

1. **P1 — engine sidecar** (`hermes-stt`): sherpa-onnx + SenseVoice int8 + silero-vad; `/transcribe` + `/health`. ~1 day.
2. **P2 — batch pipeline**: folder + `recordings_worker.py` + systemd timer + RAG ingest. ~1 day.
3. **P3 — live page**: BFF segment route + `/recordings` UI + composer button. ~1–2 days.
4. **P4 — polish**: WS true-streaming (Python side only), diarization, retention GC, recordings search UI.

## Risks

- **CPU contention** — batch job runs nice/ionice + serialized (1 file at a time), and live sessions take priority.
- **iOS Safari** — MediaRecorder emits `audio/mp4`; segment POSTs must carry codec info; server decodes via ffmpeg.
- **Caddy/HTTPS** — WS upgrade must pass through; POST-segment mode avoids it entirely for v1.
- **Foreground-only capture (PWA limit)** — the widget keeps recording while the user navigates *inside* agent-home (provider lives in the persistent layout), but iOS/Android suspend JS when the app is backgrounded or the screen locks: **no web app can record in the background.** Long captures (meetings, calls) still go through the native-app → folder-sync batch path. Mitigations inside the PWA: `beforeunload` warning on refresh, battery-saver note on the record sheet, and a "keep screen on" wake-lock (`navigator.wakeLock`) while recording.
- **Auth** — recordings contain sensitive audio: endpoints stay behind `gated_auth_middleware`; files under `root:hermes` 0700 like `/opt/data/email-messages`.
- **Consent** — HK is one-party-consent but flag per-call for overseas parties in the UI (small notice on the record screen).
