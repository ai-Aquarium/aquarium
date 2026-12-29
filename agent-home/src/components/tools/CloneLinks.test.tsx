// @vitest-environment jsdom
import { cleanup, fireEvent, render as rtlRender, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NeedsYouItem } from "@/components/landing/work/NeedsYouItem";
import { AppCard, itemFromLinkedApp } from "@/components/tools/AppCard";
import { CloneReviewPanel } from "@/components/tools/CloneReviewPanel";
import { I18nProvider } from "@/i18n/client";
import { loadMessages } from "@/i18n/load";
import type { CloneReviewData, ProjectLinkedApp } from "@/types";
import type { NeedsYouEntry } from "@/types/landing";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));

const IANA = "https://iana.org/help/example-domains";
const DOCS = "https://docs.example.com/start";

const ENTRY = {
  id: "clone_link_decision:clone_1234567890ab",
  source: "clone_link_decision",
  severity: "approval",
  title: "Choose what links do in the copy of example.com",
  detail: null,
  created_at: "2026-12-28T00:00:00Z",
  href: "/projects/clone-example",
  actions: [],
  reversible: false,
  context: {
    clone_id: "clone_1234567890ab",
    site_host: "example.com",
    project_slug: "clone-example",
    clone_links: [
      { target: DOCS, labels: ["Docs"], screens: ["/"], owner_site: true, redacted: false },
      { target: IANA, labels: ["Learn more"], screens: ["/"], owner_site: false, redacted: false },
    ],
    clone_sections: ["#about"],
    viewer_can_approve: true,
  },
} as unknown as NeedsYouEntry;

function render(ui: ReactElement, locale: "en" | "zh-Hant" = "en") {
  return rtlRender(
    <I18nProvider locale={locale} messages={loadMessages(locale)}>
      {ui}
    </I18nProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Needs you link choices", () => {
  it("preselects nothing, requires a section and reason, and saves once", async () => {
    let resolve: (r: Response) => void = () => {};
    const fetchMock = vi.fn(() => new Promise<Response>((r) => (resolve = r)));
    vi.stubGlobal("fetch", fetchMock);
    const onActed = vi.fn();
    render(<NeedsYouItem entry={ENTRY} now={Date.now()} onActed={onActed} />);

    expect(screen.getByRole("heading", { name: "Choose what links do in the copy of example.com" })).toBeTruthy();
    expect(screen.getAllByText("Goes to the original owner's own site.")).toHaveLength(1);
    const learnMore = screen.getByRole("radiogroup", { name: "Learn more" });
    expect((within(learnMore).getByLabelText("Keep original target") as HTMLInputElement).checked).toBe(false);
    const save = screen.getByRole("button", { name: "Save choices" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.click(within(screen.getByRole("radiogroup", { name: "Docs" })).getByLabelText("Keep original target"));

    fireEvent.click(within(learnMore).getByLabelText("Jump to a section"));
    expect(save.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Section to jump to"), { target: { value: "about" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Stay on the page" } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    fireEvent.click(save);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/clones/clone_1234567890ab/link-decisions");
    expect(JSON.parse(String(init.body))).toEqual({
      decisions: [
        { target: DOCS, action: "keep" },
        { target: IANA, action: "replace", replacement: "#about", reason: "Stay on the page" },
      ],
    });
    resolve(new Response("{}", { status: 200, headers: { "content-type": "application/json" } }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Saved — the build can continue"));
    expect(onActed).toHaveBeenCalledTimes(1);
  });

  it("has no default for a link whose address was redacted", () => {
    const link = { target: "https://example.com/join?token=[REDACTED]", labels: ["Join"], screens: ["/"], owner_site: false, redacted: true };
    render(<NeedsYouItem entry={{ ...ENTRY, context: { ...ENTRY.context, clone_links: [link] } } as NeedsYouEntry} now={Date.now()} />);
    const save = screen.getByRole("button", { name: "Save choices" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("Keep without the private code"));
    expect(save.disabled).toBe(false);
  });

  it("shows members no save button", () => {
    const entry = { ...ENTRY, context: { ...ENTRY.context, viewer_can_approve: false } };
    render(<NeedsYouItem entry={entry} now={Date.now()} />);
    expect(screen.queryByRole("button", { name: "Save choices" })).toBeNull();
    expect(screen.getByText("Only an owner or admin can choose what these links do.")).toBeTruthy();
  });

  it("shows the server's refusal and keeps the answers", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "No link in the spec goes there." }), { status: 400 })));
    render(<NeedsYouItem entry={ENTRY} now={Date.now()} />);
    for (const keep of screen.getAllByLabelText("Keep original target")) fireEvent.click(keep);
    fireEvent.click(screen.getByRole("button", { name: "Save choices" }));
    await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
    expect((screen.getByRole("button", { name: "Save choices" }) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("Original → Clone links table", () => {
  const link = (label: string, status: string, extra: object = {}) => ({
    label,
    screen: "/",
    original_target: IANA,
    clone_target: "#about",
    status,
    ...extra,
  });
  const review = {
    source_site: "example.com",
    screens: [],
    routes_implemented: 1,
    routes_total: 1,
    endpoints_implemented: 0,
    endpoints_total: 0,
    copy_warnings: [],
    copy_checked: false,
    links_clicked: true,
    links: [
      link("Kept", "matched", { clone_target: IANA }),
      link("Learn more", "replaced", {
        approval: { action: "replace", approved_by: "Yan", reason: "Stay on the page" },
      }),
      link("Gone", "missing", { clone_target: null, detail: "no working link or route in the clone" }),
      link("Hash", "dead"),
      link("Still", "no_effect"),
    ],
  } as CloneReviewData;
  const app = {
    name: "example-clone",
    display_name: "Example",
    app_kind: "internal",
    state: "preview",
    can_promote: true,
    preview_path: "/apps-dev/example-clone/",
    live_path: null,
    clone_review: review,
  } as unknown as ProjectLinkedApp;

  it("renders on the project's app card beside the parity report, failures first", () => {
    render(<AppCard item={itemFromLinkedApp(app)} variant="full" />);
    expect(screen.getByText("Parity report")).toBeTruthy();
    expect(screen.queryByText("Original vs Clone screenshots")).toBeNull();
    expect(screen.queryByText(/Copy-check/)).toBeNull();
    const table = screen.getByTestId("clone-links");
    expect(within(table).getByRole("heading").textContent).toBe("Original → Clone links");
    expect(within(table).getAllByRole("columnheader", { hidden: true }).map((h) => h.textContent)).toEqual([
      "Label",
      "Original target",
      "Clone target",
      "Status",
    ]);
    const rows = [...table.querySelectorAll("tbody tr")].map((r) => r.lastElementChild?.textContent);
    expect(rows).toEqual([
      "Status:Missingno working link or route in the clone",
      "Status:Dead",
      "Status:No visible effect",
      "Status:Matched",
      "Status:Approved replacementYan: Stay on the page",
    ]);
    expect(screen.getByRole("button", { name: /Make it live/i })).toBeTruthy();
  });

  it("has Traditional Chinese labels", () => {
    render(<AppCard item={itemFromLinkedApp(app)} variant="full" />, "zh-Hant");
    expect(screen.getByText("原版 → 複製版連結")).toBeTruthy();
    expect(screen.getByText("無可見效果")).toBeTruthy();
  });
});

describe("Change action on the links table", () => {
  const row = (label: string, target: string, extra: object = {}) => ({
    label,
    screen: "/",
    original_target: target,
    clone_target: target,
    status: "matched",
    kept_by_default: true,
    ...extra,
  });
  const review = {
    clone_id: "clone_1234567890ab",
    source_site: "example.com",
    screens: [],
    routes_implemented: 1,
    routes_total: 1,
    endpoints_implemented: 0,
    endpoints_total: 0,
    copy_warnings: [],
    links_clicked: true,
    can_change_links: true,
    links: [row("Learn more", IANA), row("Docs", DOCS)],
  } as CloneReviewData;
  const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
  const openAndFill = () => {
    fireEvent.click(screen.getAllByRole("button", { name: "Change" })[0]);
    expect((screen.getByLabelText("Keep original target") as HTMLInputElement).checked).toBe(true);
    expect(button("Save change").disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("Jump to a section"));
    fireEvent.change(screen.getByLabelText("Section to jump to"), { target: { value: "#about" } });
    expect(button("Save change").disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Stay here" } });
  };

  it("is hidden from members", () => {
    render(<CloneReviewPanel review={{ ...review, can_change_links: false }} />);
    expect(screen.getAllByText("Kept original target by default")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
  });

  it("saves once, locks while saving, then shows who, why and that the clone rebuilds", async () => {
    let resolve: (r: Response) => void = () => {};
    const fetchMock = vi.fn(() => new Promise<Response>((r) => (resolve = r)));
    vi.stubGlobal("fetch", fetchMock);
    render(<CloneReviewPanel review={review} />);
    openAndFill();
    const save = button("Save change");
    fireEvent.click(save);
    fireEvent.click(save);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/clones/clone_1234567890ab/link-decisions");
    expect(JSON.parse(String(init.body))).toEqual({
      decisions: [{ target: IANA, action: "replace", replacement: "#about", reason: "Stay here" }],
    });
    expect(button("Saving…").disabled).toBe(true);
    expect(button("Cancel").disabled).toBe(true);
    expect((screen.getByLabelText("Reason") as HTMLInputElement).disabled).toBe(true);

    const at = "2026-12-29T06:00:00+00:00";
    const saved = {
      target: IANA, action: "replace", replacement: "#about", reason: "Stay here", approved_by: "Leo", approved_at: at, changed_at: at,
    };
    resolve(Response.json({ link_overrides: [saved], rebuilding: true }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("being rebuilt"));
    const table = screen.getByTestId("clone-links");
    expect(within(table).getByText("Rebuilding")).toBeTruthy();
    expect(within(table).getByText("Will change to: Jump to #about")).toBeTruthy();
    expect(within(table).getByText(/Decided by Leo/)).toBeTruthy();
    expect(within(table).getByText("Reason: Stay here")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save change" })).toBeNull();
  });

  it("shows the server's reason and keeps the answer when saving fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ detail: "No link in the spec goes to 'x'." }, { status: 400 })));
    render(<CloneReviewPanel review={review} />);
    openAndFill();
    fireEvent.click(button("Save change"));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("Not saved. No link in the spec goes to 'x'."));
    expect((screen.getByLabelText("Reason") as HTMLTextAreaElement).value).toBe("Stay here");
    expect(button("Save change").disabled).toBe(false);
  });

  it("starts from the earlier choice", () => {
    const decision = { action: "replace", replacement: "#faq", reason: "Earlier", approved_by: "Leo", approved_at: "2026-12-28T00:00:00Z" };
    render(<CloneReviewPanel review={{ ...review, links: [row("Learn more", IANA, { decision, kept_by_default: false })] } as CloneReviewData} />);
    fireEvent.click(button("Change"));
    expect((screen.getByLabelText("Section to jump to") as HTMLInputElement).value).toBe("#faq");
    expect((screen.getByLabelText("Reason") as HTMLInputElement).value).toBe("Earlier");
  });
});
