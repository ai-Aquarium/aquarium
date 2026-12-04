// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/data/s1" }));

import { DataList, improveHref } from "@/components/data/DataList";
import { ImproveRunCard, ImproveSheet, TestQuestionsSheet } from "@/components/data/Improve";
import type { DataSource, ImproveRun, ImproveState } from "@/types/data";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Object.values(router).forEach((f) => f.mockReset());
});

function source(over: Partial<DataSource> = {}): DataSource {
  return { id: "s1", kind: "connection", name: "WMSDB", owner_user_id: "leo", site_id: null, access: "manage", status: "approved", approved_version: 1, tables_described: 3, can_improve: true, ...over };
}

const STATE: ImproveState = {
  run: null,
  tools: { joins: { available: true }, mine: { available: false, queries: 0 }, eval: { available: true, questions: 2 } },
};

function run(over: Partial<ImproveRun> = {}): ImproveRun {
  return { id: "r1", source_id: "s1", tools: ["joins"], schemas: [], started_by: "leo", status: "running", step: "joins", progress: { done: 3, total: 10 }, results: {}, started_at: 1_796_000_000, finished_at: null, ...over };
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

describe("Improve button on the data list", () => {
  it("links each source the person may improve, and greys out the rest with who can", () => {
    render(
      <DataList
        sources={[source(), source({ id: "s2", name: "Shop", can_improve: false, access: "read" }), source({ id: "s3", name: "Busy", improving: true })]}
        people={{}}
        me="leo"
      />,
    );
    const mine = screen.getByRole("link", { name: "Improve the dictionary of WMSDB" });
    expect(mine.getAttribute("href")).toBe(improveHref("s1"));
    const off = screen.getAllByRole("button", { name: /Improve the dictionary of Shop/ })[0];
    expect((off as HTMLButtonElement).disabled).toBe(true);
    expect(off.getAttribute("title")).toMatch(/owner, an admin or the box owner/);
    expect(screen.getByRole("link", { name: /Improving the dictionary of Busy/ }).textContent).toBe("Improving…");
  });
});

describe("ImproveSheet", () => {
  it("ticks Find joins by default, keeps unavailable tools off with the reason", () => {
    render(<ImproveSheet source={source()} state={STATE} schemas={["dbo", "wms"]} onClose={() => {}} onStarted={() => {}} onTestQuestions={() => {}} />);
    const joins = screen.getByRole("checkbox", { name: /Find joins between tables/ }) as HTMLInputElement;
    const mine = screen.getByRole("checkbox", { name: /Learn from past questions/ }) as HTMLInputElement;
    expect(joins.checked).toBe(true);
    expect(mine.disabled).toBe(true);
    expect(screen.getByText(/Nobody has asked about this source yet/)).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "wms" })).toBeTruthy();
    fireEvent.click(joins);
    expect((screen.getByRole("button", { name: "Start" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("starts one run however many times Start is pressed", async () => {
    let release: (r: Response) => void = () => {};
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(() => new Promise<Response>((r) => (release = r)));
    const onStarted = vi.fn();
    render(<ImproveSheet source={source()} state={STATE} schemas={[]} onClose={() => {}} onStarted={onStarted} onTestQuestions={() => {}} />);
    fireEvent.click(screen.getByRole("checkbox", { name: /Measure answer accuracy/ }));
    const start = screen.getByRole("button", { name: "Start" });
    fireEvent.click(start);
    fireEvent.click(start);
    fireEvent.click(start);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/data/sources/s1/improve");
    expect(JSON.parse(String(init.body))).toEqual({ tools: ["joins", "eval"], schemas: [] });
    release(json({ ...STATE, run: run() }, 202));
    await waitFor(() => expect(onStarted).toHaveBeenCalledTimes(1));
  });

  it("says why Hermes refused to start", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ detail: "An Improve dictionary run is already going on this source." }, 409));
    render(<ImproveSheet source={source()} state={STATE} schemas={[]} onClose={() => {}} onStarted={() => {}} onTestQuestions={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(await screen.findByText(/already going on this source/)).toBeTruthy();
  });
});

describe("ImproveRunCard", () => {
  it("shows progress and stops the run once", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ run: run({ status: "stopped" }) }));
    const onStopped = vi.fn();
    render(<ImproveRunCard source={source()} run={run()} people={{ leo: "Leo" }} onStopped={onStopped} />);
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("3");
    expect(screen.getByText("3 of 10 columns checked")).toBeTruthy();
    const stop = screen.getByRole("button", { name: "Stop" });
    fireEvent.click(stop);
    fireEvent.click(stop);
    await waitFor(() => expect(onStopped).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe("DELETE");
  });

  it("sends finished results to Review draft and lists what was left out", () => {
    const done = run({
      status: "done",
      step: null,
      progress: null,
      results: {
        joins: { confirmed: 2, likely: 1, left_out: [{ from: "dbo.a.b_id", to: "dbo.b.id", containment: 0.25 }], left_out_count: 1, draft_version: 4 },
        eval: { questions: 2, with: 1, without: 0.5, lift: 0.5, broken: 1 },
      },
    });
    render(<ImproveRunCard source={source()} run={done} people={{}} onStopped={() => {}} />);
    expect(screen.getByText(/2 confirmed and 1 likely joins are waiting for review/)).toBeTruthy();
    expect(screen.getByText("dbo.a.b_id → dbo.b.id: 25% of values matched")).toBeTruthy();
    expect(screen.getByText(/100% right with the dictionary, 50% without/)).toBeTruthy();
    expect(screen.getByText(/1 test questions have an expected query that failed/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Review draft" }).getAttribute("href")).toBe("/data/s1/review");
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });
});

describe("TestQuestionsSheet", () => {
  it("adds, edits and deletes test questions", async () => {
    const q1 = { id: "q1", question: "How many devices?", expected: "42", created_at: null };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) => {
      const method = (init as RequestInit | undefined)?.method ?? "GET";
      if (method === "GET") return json({ questions: [q1] });
      if (method === "POST") return json({ question: { id: "q2", question: "Paid total?", expected: "SELECT 1", created_at: null } }, 201);
      if (method === "PUT") return json({ question: { ...q1, expected: "43" } });
      return json({ deleted: true });
    });
    const onChanged = vi.fn();
    render(<TestQuestionsSheet source={source()} onClose={() => {}} onChanged={onChanged} />);
    expect(await screen.findByText("How many devices?")).toBeTruthy();

    const add = screen.getByRole("button", { name: "Add question" }) as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    const questions = screen.getAllByLabelText("Question");
    fireEvent.change(questions[questions.length - 1], { target: { value: "Paid total?" } });
    const answers = screen.getAllByLabelText(/Expected answer/);
    fireEvent.change(answers[answers.length - 1], { target: { value: "SELECT 1" } });
    fireEvent.click(add);
    expect(await screen.findByText("Paid total?")).toBeTruthy();
    expect(onChanged).toHaveBeenLastCalledWith(2);

    fireEvent.click(screen.getByRole("button", { name: "Edit question: How many devices?" }));
    const editAnswer = screen.getAllByLabelText(/Expected answer/)[0];
    fireEvent.change(editAnswer, { target: { value: "43" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("43")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Delete question: How many devices?" }));
    await waitFor(() => expect(screen.queryByText("How many devices?")).toBeNull());
    expect(onChanged).toHaveBeenLastCalledWith(1);
    expect(fetchMock.mock.calls.map((c) => (c[1] as RequestInit | undefined)?.method ?? "GET")).toEqual(["GET", "POST", "PUT", "DELETE"]);
  });
});
