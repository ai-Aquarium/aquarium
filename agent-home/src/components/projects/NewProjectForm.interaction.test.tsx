// @vitest-environment jsdom
/**
 * Handler-level tests for the one-screen New project form:
 * - Goal text live-infers editable name, cadence ("picked from your text"),
 *   and output; manual edits stop auto-updating that field.
 * - Optional inputs stay collapsed until toggled.
 * - Create runs once with Idempotency-Key, uploads files and attaches links,
 *   asks scope questions by default (no plan-mode choice), and lands on `?tab=scope`.
 * - Failed uploads retry with the same key without re-creating or re-uploading.
 * - 422 `missing` maps onto the blank field while preserving typed state.
 */
import { act, cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/monday-digest",
  useRouter: () => router,
}));

import { NewProjectForm } from "@/components/projects/NewProjectForm";
import type { UploadFn, UploadRequest } from "@/components/projects/inputs/uploadProjectFile";
import type { MemoryRow } from "@/types";

type Utils = ReturnType<typeof render>;

const MOCKUP_GOAL =
  "Every Monday, check the prices of our 5 main competitors' flagship products and email a one-page comparison to the sales team.";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function memory(id: string, text: string): MemoryRow {
  return {
    id,
    owner_user_id: "leo",
    visibility: "private",
    kind: "fact",
    topic: null,
    text,
    truncated: false,
    created_at: null,
    uses: 0,
    last_used: null,
    elevated: false,
    provenance: "user",
    score: 0.9,
  };
}

/** A fetch that answers by URL; records every call. */
function routedFetch(
  opts: {
    create?: () => Response;
    memories?: MemoryRow[];
    link?: () => Response;
  } = {},
) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/projects") {
      return opts.create?.() ?? jsonResponse(200, { slug: "monday-digest" });
    }
    if (url.startsWith("/api/memory/rows")) {
      return jsonResponse(200, { rows: opts.memories ?? [], total: 0, limit: 6, offset: 0 });
    }
    if (url.endsWith("/links")) {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      return opts.link?.() ?? jsonResponse(200, { ...body, profile: "default" });
    }
    return jsonResponse(200, {});
  });
}

function calls(fetchMock: ReturnType<typeof routedFetch>, match: (url: string) => boolean) {
  return fetchMock.mock.calls.filter(([url]) => match(String(url)));
}

function okUpload(): ReturnType<typeof vi.fn<UploadFn>> {
  return vi.fn<UploadFn>(async (req: UploadRequest) => ({
    ok: true,
    status: 200,
    data: {
      kind: req.kind,
      ref: `leo/monday-digest/${req.file.name}`,
      profile: "default",
      label: req.file.name,
    },
    error: null,
  }));
}

function fillGoal(utils: Utils, text = MOCKUP_GOAL) {
  fireEvent.change(utils.getByLabelText("What should get done?"), {
    target: { value: text },
  });
}

function file(name: string, size = 10): File {
  return new File(["x".repeat(size)], name, { type: "application/pdf", lastModified: 1 });
}

function pickFiles(utils: Utils, files: File[]) {
  fireEvent.change(utils.getByTestId("file-input"), { target: { files } });
}

beforeEach(() => {
  router.push.mockClear();
  router.refresh.mockClear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("NewProjectForm — live inference on one screen", () => {
  it("infers cadence, name, and output from the goal text and lets each be edited", () => {
    vi.stubGlobal("fetch", routedFetch());
    const utils = render(<NewProjectForm servingProfile="default" />);

    expect(utils.queryByText(/picked from your text/)).toBeNull();
    fillGoal(utils, MOCKUP_GOAL);

    expect(utils.getByText(/picked from your text/)).toBeTruthy();
    const howOften = utils.getByLabelText(/How often/) as HTMLSelectElement;
    expect(howOften.value).toBe("weekly_mon");
    expect(howOften.selectedOptions[0]?.textContent).toBe("Weekly · Mondays 9:00");

    const nameInput = utils.getByLabelText("Name") as HTMLInputElement;
    expect(nameInput.value).toContain("Check the prices");
    expect(nameInput.value).not.toMatch(/^every monday/i);

    const outputInput = utils.getByLabelText("Output") as HTMLInputElement;
    expect(outputInput.value).toBe("One-page comparison to the sales team");

    // Manual edits stick even if the goal text changes afterwards.
    fireEvent.change(nameInput, { target: { value: "Weekly Competitor Watch" } });
    fireEvent.change(outputInput, { target: { value: "Competitor pricing brief" } });
    fireEvent.change(howOften, { target: { value: "daily" } });
    expect(utils.queryByText(/picked from your text/)).toBeNull();

    fillGoal(utils, "Every Friday, compile a sales summary.");
    expect(nameInput.value).toBe("Weekly Competitor Watch");
    expect(outputInput.value).toBe("Competitor pricing brief");
    expect(howOften.value).toBe("daily");
  });

  it("refuses to submit with a blank goal and shows inline alerts", () => {
    const fetchMock = routedFetch();
    vi.stubGlobal("fetch", fetchMock);
    const utils = render(<NewProjectForm servingProfile="default" />);

    fireEvent.click(utils.getByText("Create — the agent asks a few questions next"));
    expect(utils.getByText("Tell the agent what should get done.")).toBeTruthy();
    expect(utils.getByText("Add at least one output.")).toBeTruthy();
    expect(calls(fetchMock, (u) => u === "/api/projects")).toHaveLength(0);
  });
});

describe("NewProjectForm — create sequence", () => {
  it("submits inferred fields, asks clarifying questions by default, and lands on ?tab=scope", async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal("fetch", fetchMock);
    const utils = render(<NewProjectForm servingProfile="default" />);

    fillGoal(utils, MOCKUP_GOAL);
    fireEvent.change(utils.getByLabelText("Who checks the work"), {
      target: { value: "manual" },
    });
    fireEvent.click(utils.getByText("Create — the agent asks a few questions next"));

    await waitFor(() =>
      expect(router.push).toHaveBeenCalledWith("/projects/monday-digest?tab=scope"),
    );
    const creates = calls(fetchMock, (u) => u === "/api/projects");
    expect(creates).toHaveLength(1);
    const init = creates[0][1] as RequestInit;
    expect((init.headers as Record<string, string>)["Idempotency-Key"]).toBeTruthy();
    const body = JSON.parse(init.body as string) as {
      goal: string;
      description: string;
      name?: string;
      host_profile: string;
      cadence: string;
      autonomy: string;
      outputs: { title: string }[];
    };
    expect(body.goal).toBe(MOCKUP_GOAL);
    expect(body.description).toBe(MOCKUP_GOAL);
    expect(body.host_profile).toBe("default");
    expect(body.cadence).toBe("repeatable");
    expect(body.autonomy).toBe("manual");
    expect(body.outputs).toEqual([{ title: "One-page comparison to the sales team" }]);
    expect(calls(fetchMock, (u) => u === "/api/projects/monday-digest/clarify/questions")).toHaveLength(1);
    expect(calls(fetchMock, (u) => u.endsWith("/playbook/draft"))).toHaveLength(0);
  });

  it("expands optional inputs, uploads files once with roles, attaches memories & notes, then asks questions", async () => {
    const fetchMock = routedFetch({ memories: [memory("mem_1", "ConnectAR Ltd company details")] });
    vi.stubGlobal("fetch", fetchMock);
    const upload = okUpload();
    const utils = render(<NewProjectForm servingProfile="default" upload={upload} />);

    fillGoal(utils, MOCKUP_GOAL);
    expect(utils.container.querySelector('[data-component="OptionalInputsPanel"]')).toBeNull();
    fireEvent.click(utils.getByText(/\+ Add files, memories or links/));
    expect(utils.container.querySelector('[data-component="OptionalInputsPanel"]')).toBeTruthy();

    const template = file("MOU_template.docx", 20);
    const terms = file("Licensing_terms.pdf", 30);
    pickFiles(utils, [template, terms]);
    fireEvent.drop(utils.container.querySelector('[data-component="FileDropZone"]')!, {
      dataTransfer: { files: [template, terms] },
    });
    expect(utils.container.querySelectorAll('[data-component="FileQueueList"] li')).toHaveLength(2);
    fireEvent.change(utils.getByLabelText("Use MOU_template.docx as"), {
      target: { value: "template" },
    });

    const box = await utils.findByLabelText("ConnectAR Ltd company details");
    fireEvent.click(box);

    fireEvent.change(utils.getByLabelText("Link or note"), {
      target: { value: "Keep it under one page" },
    });
    fireEvent.click(utils.getByText("Add"));

    const createBtn = utils
      .getByText("Create — the agent asks a few questions next")
      .closest("button")!;
    fireEvent.click(createBtn);
    fireEvent.click(createBtn);
    await waitFor(() => expect(router.push).toHaveBeenCalledTimes(1));

    expect(calls(fetchMock, (u) => u === "/api/projects")).toHaveLength(1);
    expect(upload).toHaveBeenCalledTimes(2);
    const byName = Object.fromEntries(upload.mock.calls.map(([req]) => [req.file.name, req]));
    expect(byName["MOU_template.docx"].kind).toBe("sample");
    expect(byName["Licensing_terms.pdf"].kind).toBe("reference");
    expect(byName["MOU_template.docx"].slug).toBe("monday-digest");

    const linkBodies = calls(fetchMock, (u) => u === "/api/projects/monday-digest/links").map(
      ([, init]) => JSON.parse(String((init as RequestInit).body)),
    );
    expect(linkBodies).toEqual(
      expect.arrayContaining([
        { kind: "memory", ref: "mem_1", label: "ConnectAR Ltd company details" },
        { kind: "reference", ref: "note:Keep it under one page", label: "Keep it under one page" },
      ]),
    );
    expect(linkBodies).toHaveLength(2);

    const order = fetchMock.mock.calls.map(([u]) => String(u));
    expect(order.indexOf("/api/projects/monday-digest/clarify/questions")).toBeGreaterThan(
      order.lastIndexOf("/api/projects/monday-digest/links"),
    );
    expect(router.push).toHaveBeenCalledWith("/projects/monday-digest?tab=scope");
  });

  it("retries a failed upload with the same key without re-creating or re-uploading finished files", async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal("fetch", fetchMock);
    let failNext = true;
    const upload = vi.fn<UploadFn>(async (req) => {
      if (req.file.name === "broken.pdf" && failNext) {
        failNext = false;
        return { ok: false, status: 502, data: null, error: "Storage is down." };
      }
      return {
        ok: true,
        status: 200,
        data: {
          kind: req.kind,
          ref: `p/${req.file.name}`,
          profile: "default",
          label: req.file.name,
        },
        error: null,
      };
    });
    const utils = render(<NewProjectForm servingProfile="default" upload={upload} />);
    fillGoal(utils, MOCKUP_GOAL);
    fireEvent.click(utils.getByText(/\+ Add files, memories or links/));
    pickFiles(utils, [file("good.pdf"), file("broken.pdf")]);
    fireEvent.click(utils.getByText("Create — the agent asks a few questions next"));

    await utils.findByText(/some inputs didn't attach/);
    expect(utils.getByText("✗ Storage is down.")).toBeTruthy();
    expect(utils.getByText("✓ Attached")).toBeTruthy();
    expect(router.push).not.toHaveBeenCalled();
    expect(calls(fetchMock, (u) => u.endsWith("/clarify/questions"))).toHaveLength(0);
    expect(utils.queryByText("Cancel")).toBeNull();

    const firstKey = upload.mock.calls.find(([r]) => r.file.name === "broken.pdf")![0].idempotencyKey;
    fireEvent.click(utils.getByText("Retry failed inputs"));
    await waitFor(() =>
      expect(router.push).toHaveBeenCalledWith("/projects/monday-digest?tab=scope"),
    );
    expect(calls(fetchMock, (u) => u === "/api/projects/monday-digest/clarify/questions")).toHaveLength(1);
    expect(calls(fetchMock, (u) => u === "/api/projects")).toHaveLength(1);
    expect(upload.mock.calls.filter(([r]) => r.file.name === "good.pdf")).toHaveLength(1);
    const brokenCalls = upload.mock.calls.filter(([r]) => r.file.name === "broken.pdf");
    expect(brokenCalls).toHaveLength(2);
    expect(brokenCalls[1][0].idempotencyKey).toBe(firstKey);
  });

  it("lets the user continue to the project without failed inputs", async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal("fetch", fetchMock);
    const upload = vi.fn<UploadFn>(async () => ({
      ok: false,
      status: 502,
      data: null,
      error: "Storage is down.",
    }));
    const utils = render(<NewProjectForm servingProfile="default" upload={upload} />);
    fillGoal(utils, MOCKUP_GOAL);
    fireEvent.click(utils.getByText(/\+ Add files, memories or links/));
    pickFiles(utils, [file("broken.pdf")]);
    fireEvent.click(utils.getByText("Create — the agent asks a few questions next"));
    await utils.findByText(/some inputs didn't attach/);

    fireEvent.click(utils.getByText("Go to the project without them"));
    await waitFor(() =>
      expect(router.push).toHaveBeenCalledWith("/projects/monday-digest?tab=scope"),
    );
  });

  it("maps a 422 missing list onto the blank field and keeps what was typed", async () => {
    const fetchMock = routedFetch({
      create: () =>
        jsonResponse(422, {
          error: "invalid_request",
          detail: "A project needs its mandatory fields before it can start.",
          missing: ["goal"],
        }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const upload = okUpload();
    const utils = render(<NewProjectForm servingProfile="default" upload={upload} />);
    fillGoal(utils, MOCKUP_GOAL);
    fireEvent.click(utils.getByText("Create — the agent asks a few questions next"));

    await utils.findByText("This field is mandatory.");
    expect(
      utils.getByText("A project needs its mandatory fields before it can start."),
    ).toBeTruthy();
    expect((utils.getByLabelText("What should get done?") as HTMLTextAreaElement).value).toBe(
      MOCKUP_GOAL,
    );
    expect(upload).not.toHaveBeenCalled();
    expect(calls(fetchMock, (u) => u.endsWith("/clarify/questions"))).toHaveLength(0);
  });

  it("reports an unreachable server and keeps the form", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/projects") throw new TypeError("offline");
      return jsonResponse(200, { rows: [] });
    });
    vi.stubGlobal("fetch", fetchMock);
    const utils = render(<NewProjectForm servingProfile="default" />);
    fillGoal(utils, MOCKUP_GOAL);
    await act(async () => {
      fireEvent.click(utils.getByText("Create — the agent asks a few questions next"));
    });
    expect(await utils.findByText("Could not reach the server.")).toBeTruthy();
    expect(router.push).not.toHaveBeenCalled();
  });

  it("keeps a manually added second output when the inferred first output is removed", () => {
    const utils = render(<NewProjectForm servingProfile="default" />);
    fillGoal(utils, MOCKUP_GOAL);
    fireEvent.click(utils.getByText("+ Add output"));
    const second = utils.getByLabelText("Output 2") as HTMLInputElement;
    fireEvent.change(second, { target: { value: "Board deck PDF" } });
    fireEvent.click(utils.getByLabelText("Remove output 1"));

    fillGoal(utils, "Every Tuesday, audit vendor invoices and write a memo");
    expect((utils.getByLabelText("Output") as HTMLInputElement).value).toBe("Board deck PDF");
  });

  it("preserves unfinished note drafts when hiding and reopening optional inputs", () => {
    const utils = render(<NewProjectForm servingProfile="default" />);
    const toggle = utils.getByText(/\+ Add files, memories or links/);
    fireEvent.click(toggle);
    const noteBox = utils.getByLabelText("Link or note") as HTMLInputElement;
    fireEvent.change(noteBox, { target: { value: "Work-in-progress note" } });

    fireEvent.click(toggle);
    fireEvent.click(toggle);
    expect((utils.getByLabelText("Link or note") as HTMLInputElement).value).toBe(
      "Work-in-progress note",
    );
  });

  it("does not submit the form when pressing Enter inside the form", () => {
    const fetchMock = routedFetch();
    vi.stubGlobal("fetch", fetchMock);
    const utils = render(<NewProjectForm servingProfile="default" />);
    fillGoal(utils, MOCKUP_GOAL);
    const form = utils.container.querySelector("form")!;
    fireEvent.submit(form);
    expect(calls(fetchMock, (u) => u === "/api/projects")).toHaveLength(0);
  });

  it("sends the inferred or edited cron schedule on POST /api/projects and omits it for one-off", async () => {
    const fetchMock = routedFetch();
    vi.stubGlobal("fetch", fetchMock);
    const utils = render(<NewProjectForm servingProfile="default" />);
    fillGoal(utils, MOCKUP_GOAL);
    fireEvent.click(utils.getByText("Create — the agent asks a few questions next"));
    await waitFor(() =>
      expect(router.push).toHaveBeenCalledWith("/projects/monday-digest?tab=scope"),
    );
    const [, init] = calls(fetchMock, (u) => u === "/api/projects")[0];
    const body = JSON.parse(String(init?.body));
    expect(body.cadence).toBe("repeatable");
    expect(body.schedule).toBe("0 9 * * 1");

    // Edited preset sends the edited cron schedule.
    cleanup();
    fetchMock.mockClear();
    router.push.mockClear();
    const edited = render(<NewProjectForm servingProfile="default" />);
    fillGoal(edited, "Draft a quarterly report");
    fireEvent.change(edited.getByLabelText(/How often/), {
      target: { value: "weekly_fri" },
    });
    fireEvent.click(edited.getByText("Create — the agent asks a few questions next"));
    await waitFor(() =>
      expect(router.push).toHaveBeenCalledWith("/projects/monday-digest?tab=scope"),
    );
    const editedBody = JSON.parse(
      String(calls(fetchMock, (u) => u === "/api/projects")[0][1]?.body),
    );
    expect(editedBody.cadence).toBe("repeatable");
    expect(editedBody.schedule).toBe("0 9 * * 5");

    // One-off omits schedule.
    cleanup();
    fetchMock.mockClear();
    router.push.mockClear();
    const oneOff = render(<NewProjectForm servingProfile="default" />);
    fillGoal(oneOff, "Draft a partnership MOU");
    fireEvent.click(oneOff.getByText("Create — the agent asks a few questions next"));
    await waitFor(() =>
      expect(router.push).toHaveBeenCalledWith("/projects/monday-digest?tab=scope"),
    );
    const oneOffBody = JSON.parse(
      String(calls(fetchMock, (u) => u === "/api/projects")[0][1]?.body),
    );
    expect(oneOffBody.cadence).toBe("one_off");
    expect(oneOffBody.schedule).toBeUndefined();
  });
});
