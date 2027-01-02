"use client";

/**
 * The recorder's brain — mounted once in the root layout so a capture keeps
 * running while the user navigates between agent-home pages (App Router
 * layouts never remount). Owns:
 *
 *   idle → recording → paused → saving → saved | error
 *
 * the `getUserMedia` stream + rolling `MediaRecorder`, the elapsed clock, the
 * accumulated transcript, the ~5 s segment-POST loop, the screen wake lock,
 * and the beforeunload warning.
 *
 * Why a *rolling* MediaRecorder: `ondataavailable` chunks from one long-lived
 * recorder are continuation fragments — only the first carries the container
 * header, so a backend can't decode chunk N alone. Stopping and respawning a
 * recorder on the same stream every SEGMENT_MS yields a complete, decodable
 * container per POST (the stop→start gap is milliseconds).
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { useT } from "@/i18n";
import {
  abortRecording,
  finalizeRecording,
  postRecordingSegment,
  RecordingsApiError,
  startRecording,
} from "@/lib/recordings/client";
import type { LanguageHint, RecordingSegment } from "@/lib/recordings/types";

/** One uploaded chunk per this many ms of capture. */
export const SEGMENT_MS = 5000;
/** Samples kept for the VU display (one per meter tick). */
export const LEVEL_WINDOW = 24;
const METER_MS = 100;
const CLOCK_MS = 250;

export type RecordingState = "idle" | "recording" | "paused" | "saving" | "saved" | "error";

export interface RecordingContextValue {
  state: RecordingState;
  /** Upstream id of the live (or just-saved) session. */
  recordingId: string | null;
  elapsedS: number;
  /** Rolling RMS samples, 0..1, newest last — the VU display's data. */
  levels: number[];
  segments: RecordingSegment[];
  languageHint: LanguageHint;
  error: string | null;
  start(): void;
  pause(): void;
  resume(): void;
  /** Flush the tail chunk, then `finalize` — the "stop + save" action. */
  stopAndSave(): void;
  /** `abort` — drop the session and its buffered audio. */
  discard(): void;
  setLanguageHint(hint: LanguageHint): void;
  /** `saved`/`error` → `idle` (clears the transcript). */
  reset(): void;
}

const RecordingContext = createContext<RecordingContextValue | null>(null);

export function useRecording(): RecordingContextValue {
  const value = useContext(RecordingContext);
  if (!value) throw new Error("useRecording outside <RecordingProvider>");
  return value;
}

const MIME_CANDIDATES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/mp4",
  "audio/ogg;codecs=opus",
  "audio/ogg",
];

function pickMimeType(): string {
  if (typeof MediaRecorder === "undefined" || !MediaRecorder.isTypeSupported) return "";
  return MIME_CANDIDATES.find((type) => MediaRecorder.isTypeSupported(type)) ?? "";
}

interface WakeLockLike {
  release(): Promise<void>;
}

export function RecordingProvider({ children }: { children: ReactNode }) {
  const t = useT("recordings");
  const [state, setState] = useState<RecordingState>("idle");
  const [recordingId, setRecordingId] = useState<string | null>(null);
  const [elapsedS, setElapsedS] = useState(0);
  const [levels, setLevels] = useState<number[]>([]);
  const [segments, setSegments] = useState<RecordingSegment[]>([]);
  const [languageHint, setLanguageHint] = useState<LanguageHint>("auto");
  const [error, setError] = useState<string | null>(null);

  const streamRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const mimeRef = useRef("");
  const sendQueueRef = useRef<Promise<void>>(Promise.resolve());
  const clockTimerRef = useRef<number | null>(null);
  const rotateTimerRef = useRef<number | null>(null);
  const meterTimerRef = useRef<number | null>(null);
  /** Wall-clock start of the current unpaused stretch. */
  const clockStartRef = useRef(0);
  /** ms accumulated in earlier stretches (survives pause/resume). */
  const elapsedBaseRef = useRef(0);
  /** Capture offset (s) where the chunk currently being recorded began. */
  const chunkT0Ref = useRef(0);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const wakeLockRef = useRef<WakeLockLike | null>(null);
  /** Mirror of `state` for interval/promise callbacks. */
  const stateRef = useRef<RecordingState>("idle");
  const idRef = useRef<string | null>(null);
  /** Set during teardown so in-flight enqueues don't resurrect state. */
  const liveRef = useRef(false);

  const setLiveState = useCallback((next: RecordingState, err: string | null = null) => {
    stateRef.current = next;
    setState(next);
    setError(err);
  }, []);

  const elapsedNowMs = useCallback(() => {
    if (stateRef.current !== "recording") return elapsedBaseRef.current;
    return elapsedBaseRef.current + (Date.now() - clockStartRef.current);
  }, []);

  const micErrorMessage = useCallback(
    (err: unknown): string => {
      const name = err instanceof DOMException ? err.name : "";
      if (name === "NotAllowedError" || name === "SecurityError") {
        return t("micPermissionDenied");
      }
      if (name === "NotFoundError" || name === "DevicesNotFoundError") {
        return t("micNone");
      }
      if (name === "NotReadableError" || name === "TrackStartError") {
        return t("micInUse");
      }
      return err instanceof Error && err.message ? err.message : t("micStartFailed");
    },
    [t],
  );

  /** Stop `rec` and resolve with the complete container it produced. */
  const captureRecorder = useCallback((rec: MediaRecorder): Promise<Blob | null> => {
    return new Promise((resolve) => {
      const chunks: Blob[] = [];
      rec.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) chunks.push(e.data);
      };
      rec.onerror = () => resolve(null);
      rec.onstop = () =>
        resolve(
          chunks.length ? new Blob(chunks, { type: rec.mimeType || mimeRef.current }) : null,
        );
      try {
        rec.stop();
      } catch {
        resolve(null);
      }
    });
  }, []);

  /** Serialize segment POSTs so utterances land in capture order. */
  const enqueueSegment = useCallback(
    (blobPromise: Promise<Blob | null>, t0S: number) => {
      sendQueueRef.current = sendQueueRef.current.then(async () => {
        const blob = await blobPromise;
        const id = idRef.current;
        if (!blob || !id || !liveRef.current) return;
        try {
          const res = await postRecordingSegment(id, blob, t0S);
          if (res.segments?.length) {
            setSegments((prev) => {
              const seen = new Set(prev.map((s) => s.id));
              const fresh = res.segments.filter((s) => !seen.has(s.id));
              return fresh.length ? [...prev, ...fresh].sort((a, b) => a.seq - b.seq) : prev;
            });
          }
        } catch (err) {
          // The session vanished upstream (404): nothing left to append to.
          if (err instanceof RecordingsApiError && err.status === 404 && liveRef.current) {
            liveRef.current = false;
            setLiveState("error", t("sessionLost"));
          }
          // A dropped chunk must not kill the capture — recording continues.
        }
      });
    },
    [setLiveState, t],
  );

  const spawnRecorder = useCallback(() => {
    const stream = streamRef.current;
    if (!stream) return;
    try {
      const rec = new MediaRecorder(stream, mimeRef.current ? { mimeType: mimeRef.current } : undefined);
      recorderRef.current = rec;
      rec.start();
    } catch {
      recorderRef.current = null;
    }
  }, []);

  /**
   * Rotate: stop the current recorder (its blob becomes one POST) and — while
   * still recording — immediately spawn the next on the same stream.
   */
  const rotateSegment = useCallback(() => {
    const rec = recorderRef.current;
    if (!rec || rec.state === "inactive") return;
    const t0 = chunkT0Ref.current;
    chunkT0Ref.current = elapsedNowMs() / 1000;
    const blob = captureRecorder(rec);
    recorderRef.current = null;
    if (stateRef.current === "recording") spawnRecorder();
    enqueueSegment(blob, t0);
  }, [captureRecorder, elapsedNowMs, enqueueSegment, spawnRecorder]);

  const stopMeters = useCallback(() => {
    if (meterTimerRef.current) {
      window.clearInterval(meterTimerRef.current);
      meterTimerRef.current = null;
    }
    void audioCtxRef.current?.close().catch(() => undefined);
    audioCtxRef.current = null;
    analyserRef.current = null;
  }, []);

  /** Release stream, timers, meter, wake lock — the hardware half of teardown. */
  const releaseCapture = useCallback(() => {
    if (clockTimerRef.current) {
      window.clearInterval(clockTimerRef.current);
      clockTimerRef.current = null;
    }
    if (rotateTimerRef.current) {
      window.clearInterval(rotateTimerRef.current);
      rotateTimerRef.current = null;
    }
    stopMeters();
    recorderRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    void wakeLockRef.current?.release().catch(() => undefined);
    wakeLockRef.current = null;
    setLevels([]);
  }, [stopMeters]);

  const start = useCallback(() => {
    if (stateRef.current !== "idle") return;
    void (async () => {
      if (
        typeof navigator === "undefined" ||
        !navigator.mediaDevices?.getUserMedia ||
        typeof MediaRecorder === "undefined"
      ) {
        setLiveState("error", t("micUnsupported"));
        return;
      }
      // The session row first, so every chunk has somewhere to land.
      let id: string;
      try {
        const started = await startRecording({
          source: "widget",
          ...(languageHint !== "auto" ? { language_hint: languageHint } : {}),
        });
        id = started.id;
      } catch (err) {
        setLiveState(
          "error",
          err instanceof Error ? err.message : t("micStartFailed"),
        );
        return;
      }
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true },
        });
      } catch (err) {
        // No mic → no capture; don't leave a ghost "recording" row behind.
        void abortRecording(id).catch(() => undefined);
        setLiveState("error", micErrorMessage(err));
        return;
      }
      mimeRef.current = pickMimeType();
      streamRef.current = stream;
      idRef.current = id;
      setRecordingId(id);
      setSegments([]);
      setElapsedS(0);
      setLevels([]);
      elapsedBaseRef.current = 0;
      chunkT0Ref.current = 0;
      clockStartRef.current = Date.now();
      liveRef.current = true;
      sendQueueRef.current = Promise.resolve();

      spawnRecorder();

      clockTimerRef.current = window.setInterval(
        () => setElapsedS(elapsedNowMs() / 1000),
        CLOCK_MS,
      );
      rotateTimerRef.current = window.setInterval(rotateSegment, SEGMENT_MS);

      // VU metering — a 100 ms RMS sample feeding the pill's bars.
      try {
        const Ctor =
          window.AudioContext ??
          (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
        if (Ctor) {
          const ctx = new Ctor();
          const analyser = ctx.createAnalyser();
          analyser.fftSize = 256;
          ctx.createMediaStreamSource(stream).connect(analyser);
          audioCtxRef.current = ctx;
          analyserRef.current = analyser;
          const data = new Uint8Array(analyser.fftSize);
          meterTimerRef.current = window.setInterval(() => {
            analyser.getByteTimeDomainData(data);
            let sum = 0;
            for (const v of data) sum += (v - 128) * (v - 128);
            const rms = Math.sqrt(sum / data.length);
            const level = Math.min(1, rms / 42);
            setLevels((prev) => [...prev.slice(-(LEVEL_WINDOW - 1)), level]);
          }, METER_MS);
        }
      } catch {
        // No analyser → flat bars; the recording itself doesn't depend on it.
      }

      setLiveState("recording");
    })();
  }, [elapsedNowMs, languageHint, micErrorMessage, rotateSegment, setLiveState, spawnRecorder, t]);

  const pause = useCallback(() => {
    if (stateRef.current !== "recording") return;
    elapsedBaseRef.current = elapsedNowMs();
    try {
      recorderRef.current?.pause();
    } catch {
      // A recorder that refuses pause keeps running; rotation still bounds chunks.
    }
    if (rotateTimerRef.current) {
      window.clearInterval(rotateTimerRef.current);
      rotateTimerRef.current = null;
    }
    setLiveState("paused");
    setElapsedS(elapsedBaseRef.current / 1000);
  }, [elapsedNowMs, setLiveState]);

  const resume = useCallback(() => {
    if (stateRef.current !== "paused") return;
    clockStartRef.current = Date.now();
    try {
      recorderRef.current?.resume();
    } catch {
      // Same story as pause — worst case is a longer tail chunk.
    }
    rotateTimerRef.current = window.setInterval(rotateSegment, SEGMENT_MS);
    setLiveState("recording");
  }, [rotateSegment, setLiveState]);

  const stopAndSave = useCallback(() => {
    if (stateRef.current !== "recording" && stateRef.current !== "paused") return;
    const id = idRef.current;
    const durationS = elapsedNowMs() / 1000;
    setLiveState("saving");
    liveRef.current = true; // the tail chunk still belongs to the session
    // Flush the in-flight chunk, then drain the queue before finalize.
    const rec = recorderRef.current;
    const tail = rec && rec.state !== "inactive" ? captureRecorder(rec) : Promise.resolve(null);
    recorderRef.current = null;
    enqueueSegment(tail, chunkT0Ref.current);
    releaseCapture();
    void (async () => {
      try {
        await sendQueueRef.current;
        if (!id) throw new RecordingsApiError(0, t("sessionLost"));
        await finalizeRecording(id, { duration_s: Math.round(durationS * 100) / 100 });
        setLiveState("saved");
      } catch (err) {
        setLiveState(
          "error",
          err instanceof Error ? err.message : t("saveFailed"),
        );
      } finally {
        liveRef.current = false;
      }
    })();
  }, [captureRecorder, elapsedNowMs, enqueueSegment, releaseCapture, setLiveState, t]);

  const discard = useCallback(() => {
    const id = idRef.current;
    liveRef.current = false;
    const rec = recorderRef.current;
    if (rec && rec.state !== "inactive") {
      rec.ondataavailable = null;
      rec.onerror = null;
      rec.onstop = null;
      try {
        rec.stop();
      } catch {
        // Already stopping — nothing to cancel.
      }
    }
    releaseCapture();
    idRef.current = null;
    setRecordingId(null);
    setSegments([]);
    setElapsedS(0);
    setLiveState("idle");
    if (id) void abortRecording(id).catch(() => undefined);
  }, [releaseCapture, setLiveState]);

  const reset = useCallback(() => {
    if (stateRef.current !== "saved" && stateRef.current !== "error") return;
    idRef.current = null;
    setRecordingId(null);
    setSegments([]);
    setElapsedS(0);
    setLiveState("idle");
  }, [setLiveState]);

  // "Recording is on" must survive an accidental refresh with a warning, and
  // the wake lock must follow the screen lock while capture is live.
  useEffect(() => {
    if (state !== "recording" && state !== "paused" && state !== "saving") return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [state]);

  // Screen wake lock while actively capturing; re-requested when the tab
  // returns to the foreground (the OS drops it on screen lock).
  useEffect(() => {
    if (state !== "recording") return;
    let cancelled = false;
    const acquire = () => {
      const nav = navigator as Navigator & {
        wakeLock?: { request(kind: "screen"): Promise<WakeLockLike> };
      };
      if (!nav.wakeLock?.request) return;
      nav.wakeLock
        .request("screen")
        .then((lock) => {
          if (cancelled) void lock.release().catch(() => undefined);
          else wakeLockRef.current = lock;
        })
        .catch(() => undefined);
    };
    acquire();
    const onVisible = () => {
      if (document.visibilityState === "visible") acquire();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVisible);
      void wakeLockRef.current?.release().catch(() => undefined);
      wakeLockRef.current = null;
    };
  }, [state]);

  // Last-ditch teardown if the provider ever unmounts mid-capture.
  useEffect(
    () => () => {
      liveRef.current = false;
      releaseCapture();
    },
    [releaseCapture],
  );

  const value: RecordingContextValue = {
    state,
    recordingId,
    elapsedS,
    levels,
    segments,
    languageHint,
    error,
    start,
    pause,
    resume,
    stopAndSave,
    discard,
    setLanguageHint,
    reset,
  };

  return <RecordingContext.Provider value={value}>{children}</RecordingContext.Provider>;
}
