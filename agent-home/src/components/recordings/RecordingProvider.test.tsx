// @vitest-environment jsdom
/**
 * RecordingProvider: the idle → recording → paused → saving → saved|error
 * state machine, the ~5 s rolling-MediaRecorder segment loop, and that each
 * POST hits the contract's endpoints with the contract's shapes.
 */
import { act, cleanup, render } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  RecordingProvider,
  useRecording,
  type RecordingContextValue,
} from "@/components/recordings/RecordingProvider";

const ID = "rec_test01";

/** A MediaRecorder that emits one complete blob on stop(). */
class FakeMediaRecorder {
  static isTypeSupported = (type: string) => type.startsWith("audio/");
  static instances: FakeMediaRecorder[] = [];
  state: "inactive" | "recording" | "paused" = "inactive";
  mimeType = "audio/webm";
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: ((e: unknown) => void) | null = null;

  constructor(
    public stream: unknown,
    opts?: { mimeType?: string },
  ) {
    if (opts?.mimeType) this.mimeType = opts.mimeType;
    FakeMediaRecorder.instances.push(this);
  }
  start() {
    this.state = "recording";
  }
  pause() {
    this.state = "paused";
  }
  resume() {
    this.state = "recording";
  }
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob(["audio-bytes"], { type: this.mimeType }) });
    this.onstop?.();
  }
}

const trackStop = vi.fn();
const fakeStream = { getTracks: () => [{ stop: trackStop }] } as unknown as MediaStream;

/** The client calls relative same-origin paths — give them a base to parse. */
function sentRequest(input: RequestInfo | URL, init?: RequestInit): Request {
  const url =
    typeof input === "string" || input instanceof URL
      ? new URL(String(input), "http://localhost")
      : new URL(input.url, "http://localhost");
  return new Request(url, init);
}

/** The upstream BFF: records every call, answers the contract's shapes. */
const upstream = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
  const req = sentRequest(input, init);
  const url = new URL(req.url);
  if (req.method === "POST" && url.pathname === "/api/recordings") {
    return Response.json(
      { id: ID, status: "recording", started_at: "2027-01-02T10:00:00Z" },
      { status: 201 },
    );
  }
  if (req.method === "POST" && url.pathname.endsWith("/segments")) {
    const form = await req.formData();
    const audio = form.get("audio");
    return Response.json({
      segments: [
        {
          id: `seg_${upstream.mock.calls.length}`,
          seq: upstream.mock.calls.length,
          t0_s: 0,
          t1_s: 5,
          text: "hello world",
          lang: "en",
          emotion: "HAPPY",
          event: null,
        },
      ],
      _audioIsFile: audio instanceof File,
      _t0: form.get("client_t0_s"),
    });
  }
  if (req.method === "POST" && url.pathname.endsWith("/finalize")) {
    return Response.json({ id: ID, status: "ready", duration_s: 11, segment_count: 2 });
  }
  if (req.method === "POST" && url.pathname.endsWith("/abort")) {
    return new Response(null, { status: 204 });
  }
  return Response.json({ error: "unmatched" }, { status: 500 });
});

let ctx: RecordingContextValue | null = null;

function Probe() {
  const value = useRecording();
  useEffect(() => {
    ctx = value;
  });
  return <div data-component="Probe" data-state={value.state} />;
}

async function tick(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function start() {
  await act(async () => {
    ctx!.start();
  });
  await tick();
}

beforeEach(() => {
  ctx = null;
  upstream.mockClear();
  trackStop.mockClear();
  FakeMediaRecorder.instances = [];
  vi.useFakeTimers();
  vi.stubGlobal("MediaRecorder", FakeMediaRecorder);
  vi.stubGlobal("fetch", upstream);
  Object.defineProperty(window.navigator, "mediaDevices", {
    value: { getUserMedia: vi.fn(async () => fakeStream) },
    configurable: true,
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("RecordingProvider", () => {
  it("starts: POST /api/recordings, then the capture turns on", async () => {
    render(<RecordingProvider><Probe /></RecordingProvider>);
    expect(ctx!.state).toBe("idle");
    await start();
    expect(ctx!.state).toBe("recording");
    expect(ctx!.recordingId).toBe(ID);
    const sent = sentRequest(...(upstream.mock.calls[0] as [RequestInfo | URL, RequestInit?]));
    expect(sent.url).toBe("http://localhost/api/recordings");
    expect(await sent.json()).toMatchObject({ source: "widget" });
  });

  it("sends a complete audio chunk to …/segments every ~5s", async () => {
    render(<RecordingProvider><Probe /></RecordingProvider>);
    await start();
    await tick(5100);
    const calls = upstream.mock.calls.map(([i, o]) => sentRequest(i, o));
    const seg = calls.find((r) => r.url.endsWith("/segments"));
    expect(seg).toBeDefined();
    expect(seg!.url).toBe(`http://localhost/api/recordings/${ID}/segments`);
    expect(seg!.headers.get("content-type")).toMatch(/^multipart\/form-data/);
    // A rolling recorder: the rotation spawned a second instance.
    expect(FakeMediaRecorder.instances.length).toBe(2);
  });

  it("appends returned transcript segments", async () => {
    render(<RecordingProvider><Probe /></RecordingProvider>);
    await start();
    await tick(5100);
    await tick();
    expect(ctx!.segments.length).toBeGreaterThan(0);
    expect(ctx!.segments[0].text).toBe("hello world");
  });

  it("pauses and resumes both the state and the recorder", async () => {
    render(<RecordingProvider><Probe /></RecordingProvider>);
    await start();
    act(() => ctx!.pause());
    expect(ctx!.state).toBe("paused");
    expect(FakeMediaRecorder.instances.at(-1)!.state).toBe("paused");
    act(() => ctx!.resume());
    expect(ctx!.state).toBe("recording");
    expect(FakeMediaRecorder.instances.at(-1)!.state).toBe("recording");
  });

  it("stop+save flushes the tail chunk then POSTs finalize", async () => {
    render(<RecordingProvider><Probe /></RecordingProvider>);
    await start();
    await act(async () => {
      ctx!.stopAndSave();
    });
    await tick();
    const calls = upstream.mock.calls.map(([i, o]) => sentRequest(i, o));
    expect(calls.some((r) => r.url.endsWith("/segments"))).toBe(true);
    const fin = calls.find((r) => r.url.endsWith("/finalize"));
    expect(fin).toBeDefined();
    expect(JSON.parse(await fin!.clone().text())).toMatchObject({ duration_s: expect.any(Number) });
    expect(ctx!.state).toBe("saved");
    expect(trackStop).toHaveBeenCalled();
  });

  it("discard aborts the session upstream and returns to idle", async () => {
    render(<RecordingProvider><Probe /></RecordingProvider>);
    await start();
    act(() => ctx!.discard());
    expect(ctx!.state).toBe("idle");
    const calls = upstream.mock.calls.map(([i, o]) => sentRequest(i, o));
    expect(calls.some((r) => r.url.endsWith("/abort") && r.method === "POST")).toBe(true);
    expect(trackStop).toHaveBeenCalled();
  });

  it("lands in error when the session cannot start", async () => {
    upstream.mockImplementationOnce(async () =>
      Response.json({ detail: "nope" }, { status: 500 }),
    );
    render(<RecordingProvider><Probe /></RecordingProvider>);
    await start();
    expect(ctx!.state).toBe("error");
    expect(ctx!.error).toBeTruthy();
  });

  it("abort the upstream session when the mic is refused", async () => {
    (navigator.mediaDevices.getUserMedia as ReturnType<typeof vi.fn>).mockRejectedValueOnce(
      new DOMException("denied", "NotAllowedError"),
    );
    render(<RecordingProvider><Probe /></RecordingProvider>);
    await start();
    expect(ctx!.state).toBe("error");
    expect(ctx!.error).toBe("Microphone permission denied.");
    const calls = upstream.mock.calls.map(([i, o]) => sentRequest(i, o));
    expect(calls.some((r) => r.url.endsWith("/abort"))).toBe(true);
  });

  it("reset clears a saved session back to idle", async () => {
    render(<RecordingProvider><Probe /></RecordingProvider>);
    await start();
    await act(async () => {
      ctx!.stopAndSave();
    });
    await tick();
    expect(ctx!.state).toBe("saved");
    act(() => ctx!.reset());
    expect(ctx!.state).toBe("idle");
    expect(ctx!.recordingId).toBeNull();
    expect(ctx!.segments).toEqual([]);
  });
});
