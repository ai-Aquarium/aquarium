// @vitest-environment jsdom
/**
 * Oversized-file upload confirmation: files over the advisory 100 MB
 * threshold pause at an "Upload anyway" prompt rather than being refused.
 */
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Composer } from "@/components/chat/Composer";
import { __resetUploadLimit } from "@/lib/chat/upload-limit-client";

/** A File whose declared size is faked — no 100 MB allocation needed. */
function fakeFile(name: string, size: number): File {
  const f = new File(["x"], name);
  Object.defineProperty(f, "size", { value: size });
  return f;
}

afterEach(() => {
  cleanup();
  __resetUploadLimit();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function pick(file: File) {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [file] } });
}

/** fetch stub: the limit lookup answers `limit`, uploads answer `attachment`. */
function routedFetch(attachment: object, limit = 1024 ** 3) {
  return vi.fn(async (url: string) =>
    url === "/api/settings/uploads"
      ? new Response(JSON.stringify({ max_bytes: limit, legacy_override_bytes: null }))
      : new Response(JSON.stringify(attachment), { status: 200 }),
  );
}

describe("Composer handed-over draft", () => {
  it("fills the field once per seq and leaves the user's edits alone otherwise", () => {
    const props = { sending: false, storageEnabled: false, sessionId: "s1", onSend: () => undefined };
    const { getByPlaceholderText, rerender } = render(
      <Composer {...props} draft={{ text: "compare runs 7, 8", seq: 1 }} />,
    );
    const box = getByPlaceholderText(/Message your agent/) as HTMLTextAreaElement;
    expect(box.value).toBe("compare runs 7, 8");
    fireEvent.change(box, { target: { value: "my own words" } });
    rerender(<Composer {...props} draft={{ text: "compare runs 7, 8", seq: 1 }} />);
    expect(box.value).toBe("my own words");
    rerender(<Composer {...props} draft={{ text: "compare runs 8, 9", seq: 2 }} />);
    expect(box.value).toBe("compare runs 8, 9");
  });

  it("adds an append draft (a quote, a picked option) below the unsent text", () => {
    const props = { sending: false, storageEnabled: false, sessionId: "s1", onSend: () => undefined };
    const { getByPlaceholderText, rerender } = render(<Composer {...props} />);
    const box = getByPlaceholderText(/Message your agent/) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "How late can it be?" } });
    rerender(<Composer {...props} draft={{ text: "> **Step 1**\n> Wait", seq: 1, append: true }} />);
    expect(box.value).toBe("How late can it be?\n\n> **Step 1**\n> Wait");
  });

  it("an empty append draft only focuses the field", () => {
    const props = { sending: false, storageEnabled: false, sessionId: "s1", onSend: () => undefined };
    const { getByPlaceholderText, rerender } = render(<Composer {...props} />);
    const box = getByPlaceholderText(/Message your agent/) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "half typed" } });
    box.blur();
    rerender(<Composer {...props} draft={{ text: "", seq: 1, append: true }} />);
    expect(box.value).toBe("half typed");
    expect(document.activeElement).toBe(box);
  });
});

describe("Composer draft restore", () => {
  it("puts the text back when onSend reports a transport failure", async () => {
    const { getByRole, getByPlaceholderText } = render(
      <Composer
        sending={false}
        storageEnabled={false}
        sessionId="s1"
        onSend={() => Promise.resolve(false)}
      />,
    );
    const box = getByPlaceholderText(/Message your agent/);
    fireEvent.change(box, { target: { value: "lost on the wire" } });
    fireEvent.click(getByRole("button", { name: "Send" }));
    await waitFor(() =>
      expect((box as HTMLTextAreaElement).value).toBe("lost on the wire"),
    );
  });

  it("clears the text for good when onSend resolves true", async () => {
    const { getByRole, getByPlaceholderText } = render(
      <Composer
        sending={false}
        storageEnabled={false}
        sessionId="s1"
        onSend={() => Promise.resolve(true)}
      />,
    );
    const box = getByPlaceholderText(/Message your agent/);
    fireEvent.change(box, { target: { value: "delivered" } });
    fireEvent.click(getByRole("button", { name: "Send" }));
    await waitFor(() =>
      expect((box as HTMLTextAreaElement).value).toBe(""),
    );
  });
});

/** XMLHttpRequest stub: every upload answers `status`/`body` (or fails) at once. */
function stubXhr(answer: { status: number; body: string } | "offline" = { status: 200, body: '{"path":"p"}' }) {
  const sent: FormData[] = [];
  class Xhr {
    upload = { onprogress: null, onload: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    status = 0;
    responseText = "";
    open() {}
    abort() {}
    send(form: FormData) {
      sent.push(form);
      queueMicrotask(() => {
        if (answer === "offline") return this.onerror?.();
        this.status = answer.status;
        this.responseText = answer.body;
        this.onload?.();
      });
    }
  }
  vi.stubGlobal("XMLHttpRequest", Xhr);
  return sent;
}

describe("Composer oversized uploads", () => {
  it("uploads a small file without confirmation", async () => {
    vi.stubGlobal("fetch", routedFetch({}));
    const sent = stubXhr();
    render(<Composer sending={false} storageEnabled sessionId="s1" onSend={() => {}} />);
    pick(fakeFile("a.txt", 8));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(document.querySelector('[data-component="OversizeConfirm"]')).toBeNull();
  });

  it("asks before uploading a file over 100 MB, then proceeds", async () => {
    vi.stubGlobal("fetch", routedFetch({}));
    const sent = stubXhr();
    const { getByText, findByText } = render(
      <Composer sending={false} storageEnabled sessionId="s1" onSend={() => {}} />,
    );
    pick(fakeFile("big.zip", 101 * 1024 * 1024));
    // Pauses for confirmation — no upload yet.
    await findByText("Upload anyway");
    expect(sent).toHaveLength(0);
    fireEvent.click(getByText("Upload anyway"));
    await waitFor(() => expect(sent).toHaveLength(1));
  });

  it("cancel leaves the file unuploaded", async () => {
    vi.stubGlobal("fetch", routedFetch({}));
    const sent = stubXhr();
    const { findByText, getByText, queryByText } = render(
      <Composer sending={false} storageEnabled sessionId="s1" onSend={() => {}} />,
    );
    pick(fakeFile("big.zip", 101 * 1024 * 1024));
    await findByText("Cancel");
    fireEvent.click(getByText("Cancel"));
    expect(queryByText("Upload anyway")).toBeNull();
    expect(sent).toHaveLength(0);
  });

  it("refuses a file over the configured limit before uploading it", async () => {
    vi.stubGlobal("fetch", routedFetch({}, 50 * 1024 * 1024));
    const sent = stubXhr();
    const { findByText } = render(
      <Composer sending={false} storageEnabled sessionId="s1" onSend={() => {}} />,
    );
    pick(fakeFile("video.mov", 60 * 1024 * 1024));
    await findByText("Over the 50 MB upload limit");
    expect(sent).toHaveLength(0);
  });
});

describe("Composer upload errors", () => {
  async function failWith(answer: { status: number; body: string } | "offline"): Promise<string> {
    vi.stubGlobal("fetch", routedFetch({}));
    stubXhr(answer);
    render(<Composer sending={false} storageEnabled sessionId="s1" onSend={() => {}} />);
    pick(fakeFile("shot.png", 8));
    let text = "";
    await waitFor(() => {
      const chip = document.querySelector('[data-status="failed"]');
      text = chip?.querySelector('[class*="--color-danger"]')?.textContent ?? "";
      expect(text).not.toBe("");
    });
    return text;
  }

  it("shows the server detail with the HTTP status and error code", async () => {
    const body = JSON.stringify({ error: "invalid_form", detail: "The upload arrived incomplete." });
    expect(await failWith({ status: 400, body })).toBe(
      "Upload failed: The upload arrived incomplete. (HTTP 400, invalid_form)",
    );
  });

  it("handles a non-JSON error page (a proxy 502)", async () => {
    expect(await failWith({ status: 502, body: "<html><body>Bad Gateway</body></html>" })).toBe(
      "Upload failed: the server sent an unexpected response. (HTTP 502)",
    );
  });

  it("handles an empty error body", async () => {
    expect(await failWith({ status: 500, body: "" })).toBe("Upload failed: the server sent no details. (HTTP 500)");
  });

  it("shows the error code when there is no detail", async () => {
    expect(await failWith({ status: 400, body: JSON.stringify({ error: "invalid_form" }) })).toBe(
      "Upload failed. (HTTP 400, invalid_form)",
    );
  });

  it("treats a 200 with a non-JSON body as a failure, not an attachment", async () => {
    expect(await failWith({ status: 200, body: "OK" })).toBe(
      "Upload failed: the server sent an unexpected response. (HTTP 200)",
    );
  });

  it("says when the server could not be reached", async () => {
    expect(await failWith("offline")).toBe("Upload failed: no connection");
  });
});

describe("Composer Stop button", () => {
  it("is ready to press while the turn started by a Send click is still running", async () => {
    const onStop = vi.fn();
    const props = {
      storageEnabled: false,
      sessionId: "s1",
      onStop,
      onSend: () => new Promise<boolean>(() => {}),
    };
    const { getByRole, getByPlaceholderText, rerender } = render(
      <Composer sending={false} {...props} />,
    );
    fireEvent.change(getByPlaceholderText(/Message your agent/), {
      target: { value: "hello" },
    });
    fireEvent.click(getByRole("button", { name: "Send" }));
    rerender(<Composer sending {...props} />);
    const stop = getByRole("button", { name: "Stop the agent" });
    expect((stop as HTMLButtonElement).disabled).toBe(false);
    expect(stop.getAttribute("data-busy")).toBe("false");
    fireEvent.click(stop);
    expect(onStop).toHaveBeenCalledTimes(1);
  });
});

describe("Composer attach button", () => {
  const props = { sending: false, sessionId: "s1", onSend: () => undefined };

  it("stays visible but greyed out without file storage, and says why on tap", () => {
    const { getByRole, getByText } = render(<Composer {...props} storageEnabled={false} />);
    const button = getByRole("button", { name: "Attach file (file uploads are off)" });
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(document.querySelector('input[type="file"]')).toBeNull();
    fireEvent.click(button);
    expect(getByText("File uploads are off").closest('[role="tooltip"]')?.getAttribute("data-open")).toBe("true");
  });

  it("has no attach button in a text-only chat", () => {
    const { queryByRole } = render(<Composer {...props} storageEnabled={false} textOnly />);
    expect(queryByRole("button", { name: /Attach file/ })).toBeNull();
  });
});
