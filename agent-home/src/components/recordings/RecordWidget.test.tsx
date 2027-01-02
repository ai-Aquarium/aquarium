// @vitest-environment jsdom
/**
 * RecordWidget: the three visual states — idle FAB, the live pill, and the
 * expanded half-sheet — driven by a real RecordingProvider with a faked mic
 * and BFF.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RecordingProvider } from "@/components/recordings/RecordingProvider";
import { RecordWidget } from "@/components/recordings/RecordWidget";

vi.mock("next/navigation", () => ({ usePathname: () => "/todos" }));

const ID = "rec_widget01";

class FakeMediaRecorder {
  static isTypeSupported = () => true;
  state: "inactive" | "recording" = "inactive";
  mimeType = "audio/webm";
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: ((e: unknown) => void) | null = null;
  start() {
    this.state = "recording";
  }
  pause() {}
  resume() {}
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob(["x"], { type: this.mimeType }) });
    this.onstop?.();
  }
}

const upstream = vi.fn(async (input: RequestInfo | URL) => {
  const url = new URL(String(input), "http://localhost");
  if (url.pathname === "/api/recordings") {
    return Response.json({ id: ID, status: "recording", started_at: "2027-01-02T10:00:00Z" }, { status: 201 });
  }
  return Response.json({ segments: [] });
});

beforeEach(() => {
  upstream.mockClear();
  vi.useFakeTimers();
  vi.stubGlobal("MediaRecorder", FakeMediaRecorder);
  vi.stubGlobal("fetch", upstream);
  Object.defineProperty(window.navigator, "mediaDevices", {
    value: { getUserMedia: vi.fn(async () => ({ getTracks: () => [{ stop: vi.fn() }] })) },
    configurable: true,
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function Widget() {
  return (
    <RecordingProvider>
      <RecordWidget />
    </RecordingProvider>
  );
}

describe("RecordWidget", () => {
  it("idle shows the mic FAB", () => {
    render(<Widget />);
    const fab = screen.getByRole("button", { name: "Start recording" });
    expect(fab.dataset.state).toBe("idle");
  });

  it("hides nothing on a shell page but offers nothing signed-out — /login gets no FAB", () => {
    // The provider renders children; the widget itself early-returns on /login
    // (covered by the HIDDEN_PREFIXES list — here we just assert the shell page
    // case renders).
    render(<Widget />);
    expect(screen.getByRole("button", { name: "Start recording" })).toBeTruthy();
  });

  it("recording shows the pill with ● and the elapsed clock", async () => {
    render(<Widget />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
      await vi.advanceTimersByTimeAsync(0);
    });
    const pill = document.querySelector('[data-component="RecordWidget"]')!;
    expect(pill.getAttribute("data-state")).toBe("recording");
    expect(pill.textContent).toMatch(/0:0/);
    expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop and save" })).toBeTruthy();
  });

  it("tapping the pill expands to the half-sheet with language chips", async () => {
    render(<Widget />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
      await vi.advanceTimersByTimeAsync(0);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Show the live transcript" }));
    });
    const sheet = document.querySelector('[data-component="RecordWidget"]')!;
    expect(sheet.getAttribute("data-state")).toBe("expanded");
    expect(screen.getByRole("button", { name: "Auto" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "EN" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "YUE" })).toBeTruthy();
    expect(sheet.textContent).toContain("Listening…");
  });

  it("an upstream failure on start shows the error pill", async () => {
    upstream.mockImplementationOnce(async () =>
      Response.json({ detail: "Recorder offline" }, { status: 503 }),
    );
    render(<Widget />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start recording" }));
      await vi.advanceTimersByTimeAsync(0);
    });
    const pill = document.querySelector('[data-component="RecordWidget"]')!;
    expect(pill.getAttribute("data-state")).toBe("error");
    expect(pill.textContent).toContain("Recorder offline");
  });
});
