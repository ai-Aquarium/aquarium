// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/lib/chat/session-list-fetch", () => ({ fetchSessionList: async () => null }));

import { __resetUploadLimit } from "@/lib/chat/upload-limit-client";
import { takeHandOffAttachments } from "@/lib/chat/pending-attachments";

import { LandingComposer } from "@/components/landing/LandingComposer";
import { chatHandOffUrl } from "@/components/landing/startChat";

import { Composer } from "./Composer";
import { fileBadge, formatSize, progressText } from "./UploadChips";

/** A controllable XMLHttpRequest: tests push progress and answers by hand. */
class FakeXhr {
  static all: FakeXhr[] = [];
  upload: { onprogress: ((e: ProgressEvent) => void) | null; onload: (() => void) | null } = {
    onprogress: null,
    onload: null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  status = 0;
  responseText = "";
  method = "";
  url = "";
  body: FormData | null = null;
  aborted = false;
  constructor() {
    FakeXhr.all.push(this);
  }
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  send(body: FormData) {
    this.body = body;
  }
  abort() {
    this.aborted = true;
    this.onabort?.();
  }
  progress(loaded: number, total: number) {
    this.upload.onprogress?.({ lengthComputable: true, loaded, total } as ProgressEvent);
  }
  respond(status: number, body: unknown) {
    this.status = status;
    this.responseText = JSON.stringify(body);
    this.onload?.();
  }
  fail() {
    this.onerror?.();
  }
}

const MB = 1024 * 1024;
function file(name: string, size: number): File {
  const f = new File(["x"], name, { type: "application/pdf" });
  Object.defineProperty(f, "size", { value: size });
  return f;
}
const profiles = [{ name: "default", is_default: true }] as never;
const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async (url) =>
  url === "/api/settings/uploads"
    ? new Response(JSON.stringify({ max_bytes: 100 * MB }), { status: 200 })
    : new Response("{}", { status: 200 }),
);

function pick(...files: File[]) {
  fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files } });
}
function chip(name: string) {
  return screen.getByText(name).closest("li") as HTMLElement;
}
function sendButton() {
  return screen.getByRole("button", { name: /^(Send|Start chat|Starting chat)/ }) as HTMLButtonElement;
}
function hint() {
  return document.querySelector('[data-component="ComposerHint"]')?.textContent;
}
const onSend = vi.fn();
function chatBox() {
  return render(<Composer sending={false} storageEnabled sessionId="s1" onSend={onSend} />);
}
async function settle(fn: () => void) {
  await act(async () => {
    fn();
    await Promise.resolve();
  });
}
function done(x: FakeXhr, name: string, size: number) {
  return settle(() => x.respond(200, { path: `u/p/${name}`, name, content_type: "application/pdf", size }));
}

describe("Composer uploads (every chat window)", () => {
  beforeEach(() => {
    FakeXhr.all = [];
    push.mockReset();
    onSend.mockReset();
    fetchMock.mockClear();
    __resetUploadLimit();
    sessionStorage.clear();
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows each file's progress, uploads one after another and locks Send meanwhile", async () => {
    chatBox();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "compare" } });
    pick(file("a.pdf", 5 * MB), file("b.docx", 2 * MB), file("c.xlsx", MB));
    await waitFor(() => expect(FakeXhr.all).toHaveLength(1));
    expect(FakeXhr.all[0].url).toBe("/api/chat/upload");
    expect(FakeXhr.all[0].body?.get("sessionId")).toBe("s1");
    expect(within(chip("b.docx")).getByText("Queued")).toBeTruthy();
    expect(within(chip("c.xlsx")).getByText("Waiting to upload…")).toBeTruthy();

    act(() => FakeXhr.all[0].progress(3.1 * MB, 5 * MB));
    expect(within(chip("a.pdf")).getByText("62%")).toBeTruthy();
    expect(within(chip("a.pdf")).getByText("3.1 of 5 MB")).toBeTruthy();
    expect(sendButton().disabled).toBe(true);
    expect(hint()).toBe("Send unlocks when uploads finish");
    fireEvent.keyDown(screen.getByLabelText("Message"), { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();

    await done(FakeXhr.all[0], "a.pdf", 5 * MB);
    await done(FakeXhr.all[1], "b.docx", 2 * MB);
    await done(FakeXhr.all[2], "c.xlsx", MB);
    expect(sendButton().disabled).toBe(false);
    expect(hint()).toBe("Enter to send · 3 files attached");
    expect(within(chip("a.pdf")).getByText("5 MB")).toBeTruthy();

    fireEvent.click(sendButton());
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][1].map((a: { name: string }) => a.name)).toEqual(["a.pdf", "b.docx", "c.xlsx"]);
    expect(screen.queryByText("a.pdf")).toBeNull();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false);
  });

  it("puts the files back when the message never reached the agent", async () => {
    onSend.mockResolvedValue(false);
    chatBox();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "hi" } });
    pick(file("a.pdf", MB));
    await waitFor(() => expect(FakeXhr.all).toHaveLength(1));
    await done(FakeXhr.all[0], "a.pdf", MB);
    fireEvent.click(sendButton());
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole("button", { name: "Remove a.pdf" })).toBeTruthy();
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("hi");
  });

  it("cancel aborts the running upload, deletes nothing-kept copies and starts the next", async () => {
    chatBox();
    pick(file("a.pdf", 5 * MB), file("b.pdf", 5 * MB));
    await waitFor(() => expect(FakeXhr.all).toHaveLength(1));
    act(() => FakeXhr.all[0].progress(MB, 5 * MB));
    fireEvent.click(screen.getByRole("button", { name: "Cancel upload of a.pdf" }));
    expect(FakeXhr.all[0].aborted).toBe(true);
    expect(screen.queryByText("a.pdf")).toBeNull();
    expect(screen.getByRole("status").textContent).toContain("Upload of a.pdf cancelled. Nothing was kept.");
    expect(FakeXhr.all).toHaveLength(2);

    // Every byte sent, answer pending: Cancel waits for it and deletes the copy.
    act(() => FakeXhr.all[1].progress(5 * MB, 5 * MB));
    fireEvent.click(screen.getByRole("button", { name: "Cancel upload of b.pdf" }));
    expect(FakeXhr.all[1].aborted).toBe(false);
    await done(FakeXhr.all[1], "b.pdf", 5 * MB);
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/chat/upload",
        expect.objectContaining({ method: "DELETE", body: JSON.stringify({ path: "u/p/b.pdf" }) }),
      ),
    );
    expect(screen.queryByText("b.pdf")).toBeNull();
  });

  it("cancels a queued file without uploading it, and removing a finished one deletes it", async () => {
    chatBox();
    pick(file("a.pdf", 5 * MB));
    await waitFor(() => expect(FakeXhr.all).toHaveLength(1));
    // The attach button stays usable while an upload runs: the new file queues.
    pick(file("q.pdf", 5 * MB));
    await screen.findByText("q.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Cancel upload of q.pdf" }));
    await done(FakeXhr.all[0], "a.pdf", 5 * MB);
    expect(FakeXhr.all).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Remove a.pdf" }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/api/chat/upload", expect.objectContaining({ method: "DELETE" })),
    );
  });

  it("refuses files over the limit, offers Retry on failure and never sends failed files", async () => {
    chatBox();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "go" } });
    pick(file("big.mov", 200 * MB), file("a.pdf", 5 * MB), file("b.pdf", 5 * MB));
    // Over the advisory size: confirm first, then the configured limit applies.
    fireEvent.click(await screen.findByRole("button", { name: "Upload anyway" }));
    expect(await screen.findByText("Over the 100 MB upload limit")).toBeTruthy();
    expect(within(chip("big.mov")).queryByRole("button", { name: /Retry/ })).toBeNull();
    await waitFor(() => expect(FakeXhr.all).toHaveLength(1));
    await settle(() => FakeXhr.all[0].fail());
    expect(within(chip("a.pdf")).getByText("Upload failed: no connection")).toBeTruthy();
    await settle(() => FakeXhr.all[1].respond(413, { error: "too_large", detail: "Too big for the box." }));
    expect(within(chip("b.pdf")).getByText("Upload failed: Too big for the box. (HTTP 413, too_large)")).toBeTruthy();
    expect(hint()).toBe("Failed files won't be sent");

    fireEvent.click(within(chip("a.pdf")).getByRole("button", { name: "Retry a.pdf" }));
    expect(FakeXhr.all).toHaveLength(3);
    await done(FakeXhr.all[2], "a.pdf", 5 * MB);
    fireEvent.click(sendButton());
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][1].map((a: { name: string }) => a.name)).toEqual(["a.pdf"]);
  });

  it("formats sizes, progress and badges", () => {
    expect(formatSize(48 * 1024)).toBe("48 KB");
    expect(formatSize(5 * MB)).toBe("5 MB");
    expect(progressText(3.1 * MB, 5 * MB)).toBe("3.1 of 5 MB");
    expect(fileBadge("Q3 budget.xlsx")).toBe("XLS");
    expect(fileBadge("Contract notes.docx")).toBe("DOC");
    expect(fileBadge("Vendor contract.pdf")).toBe("PDF");
    expect(fileBadge("README")).toBe("FILE");
  });
});

describe("Home's first message uses the shared Composer", () => {
  beforeEach(() => {
    FakeXhr.all = [];
    push.mockReset();
    fetchMock.mockClear();
    __resetUploadLimit();
    sessionStorage.clear();
    vi.stubGlobal("XMLHttpRequest", FakeXhr);
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("renders the shared Composer with Home's labels and no Minimize", () => {
    render(<LandingComposer profiles={profiles} currentProfile="default" storageEnabled />);
    expect(document.querySelector('[data-component="LandingComposer"] [data-component="Composer"]')).toBeTruthy();
    expect(screen.getByPlaceholderText("Ask anything, or describe a task…")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Minimize/ })).toBeNull();
  });

  it("needs text to start: files alone don't start a chat", async () => {
    render(<LandingComposer profiles={profiles} currentProfile="default" storageEnabled />);
    pick(file("a.pdf", 1000));
    await waitFor(() => expect(FakeXhr.all).toHaveLength(1));
    // Uploads go to no session: the chat doesn't exist yet.
    expect(FakeXhr.all[0].body?.get("sessionId")).toBeNull();
    await done(FakeXhr.all[0], "a.pdf", 1000);
    expect(sendButton().disabled).toBe(true);
  });

  it("starts the chat once, locks everything and hands the files over after a profile switch", async () => {
    const twoProfiles = [
      { name: "default", is_default: true },
      { name: "work", is_default: false },
    ] as never;
    let release: () => void = () => {};
    fetchMock.mockImplementation(async (url: string) => {
      if (url === "/api/session/profile") {
        await new Promise<void>((r) => (release = r));
      }
      return new Response("{}", { status: 200 });
    });
    render(<LandingComposer profiles={twoProfiles} currentProfile="default" storageEnabled />);
    fireEvent.change(screen.getByLabelText("Profile for the new chat"), { target: { value: "work" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "hi" } });
    pick(file("a.pdf", 1000));
    await waitFor(() => expect(FakeXhr.all).toHaveLength(1));
    await done(FakeXhr.all[0], "a.pdf", 1000);

    fireEvent.click(sendButton());
    fireEvent.click(sendButton());
    fireEvent.keyDown(screen.getByLabelText("Message"), { key: "Enter" });
    await screen.findByRole("button", { name: /Starting chat/ });
    expect(fetchMock.mock.calls.filter(([u]) => u === "/api/session/profile")).toHaveLength(1);
    expect(hint()).toBe("Starting chat…");
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("hi");
    expect((screen.getByRole("button", { name: "Remove a.pdf" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Attach file" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByLabelText("Profile for the new chat") as HTMLSelectElement).disabled).toBe(true);

    await act(async () => release());
    await waitFor(() => expect(push).toHaveBeenCalledWith(chatHandOffUrl("hi")));
    expect(push).toHaveBeenCalledTimes(1);
    expect(takeHandOffAttachments("hi")).toEqual([
      { path: "u/p/a.pdf", name: "a.pdf", content_type: "application/pdf", size: 1000 },
    ]);
  });

  it("greys out the attach button when the box has no file storage", () => {
    render(<LandingComposer profiles={profiles} currentProfile="default" />);
    expect(screen.getByRole("button", { name: "Attach file (file uploads are off)" }).getAttribute("aria-disabled")).toBe("true");
    expect(document.querySelector('input[type="file"]')).toBeNull();
  });
});
