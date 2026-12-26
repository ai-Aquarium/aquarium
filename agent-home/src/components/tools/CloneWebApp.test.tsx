// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CloneApprovalCard } from "@/components/landing/work/CloneApprovalCard";
import { CaptureErrorCard } from "@/components/projects/dashboard/CaptureErrorCard";
import { ProjectSourceCard } from "@/components/projects/dashboard/ProjectSourceCard";
import { cloneSourceOfTool } from "@/lib/clone/provenance";
import type { CloneReviewData, ProjectCloneSource, Tool } from "@/types";

import { AppCard, itemFromTool } from "./AppCard";
import { CloneWebAppButton } from "./CloneWebAppButton";
import { CloneWebAppForm } from "./CloneWebAppForm";
import { QueuePositionChip } from "./QueuePositionChip";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/tools",
}));

afterEach(() => {
  cleanup();
});

function okJson(body: unknown): typeof fetch {
  return vi.fn(async () =>
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  ) as unknown as typeof fetch;
}

describe("CloneWebAppButton & CloneWebAppForm", () => {
  it("is hidden when apps.clone.enabled is false", () => {
    const { container } = render(<CloneWebAppButton enabled={false} />);
    expect(container.firstChild).toBeNull();
  });

  it("opens the Clone a web app modal when enabled is true and manages keyboard focus", () => {
    render(<CloneWebAppButton enabled={true} />);
    const btn = screen.getByRole("button", { name: /Clone a web app/i });
    fireEvent.click(btn);
    const dialog = screen.getByRole("dialog", { name: /Clone a web app/i });
    expect(dialog).toBeTruthy();
    const urlsInput = screen.getByLabelText(/Source URL\(s\) \*/i);
    expect(document.activeElement).toBe(urlsInput);
    expect(screen.getByLabelText(/Which pages or flows to copy/i)).toBeTruthy();
    expect(
      screen.getByLabelText(/I own this app or have permission to copy it \*/i),
    ).toBeTruthy();

    // Pressing Escape closes the modal and returns focus to the trigger button
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: /Clone a web app/i })).toBeNull();
    expect(document.activeElement).toBe(btn);
  });

  it("requires valid URLs and permission checkbox, then submits POST /api/clones", async () => {
    const fetchMock = okJson({ id: "clone_a1b2c3d4e5f6" });
    const onSubmitted = vi.fn();
    render(<CloneWebAppForm fetchImpl={fetchMock} onSubmitted={onSubmitted} />);

    // Submit empty -> invalid URL error
    fireEvent.click(screen.getByRole("button", { name: /Request clone approval/i }));
    expect(screen.getByRole("alert").textContent).toContain("valid http:// or https:// URL");

    // Enter URLs without permission -> permission error
    fireEvent.change(screen.getByLabelText(/Source URL\(s\) \*/i), {
      target: {
        value: "https://pulseboard.example.com\nhttps://pulseboard.example.com/analytics",
      },
    });
    fireEvent.change(screen.getByLabelText(/Which pages or flows to copy/i), {
      target: { value: "Board list and analytics view" },
    });
    fireEvent.click(screen.getByRole("radio", { name: /External app/i }));
    fireEvent.click(screen.getByRole("button", { name: /Request clone approval/i }));
    expect(screen.getByRole("alert").textContent).toContain("permission to copy it");

    // Check permission and submit
    fireEvent.click(
      screen.getByLabelText(/I own this app or have permission to copy it \*/i),
    );
    fireEvent.click(screen.getByRole("button", { name: /Request clone approval/i }));

    await waitFor(() => {
      expect(screen.getByText(/Clone approval requested/i)).toBeTruthy();
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = (fetchMock as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe("/api/clones");
    expect(init.method).toBe("POST");
    const parsed = JSON.parse(init.body);
    expect(parsed.source_urls).toEqual([
      "https://pulseboard.example.com/",
      "https://pulseboard.example.com/analytics",
    ]);
    expect(parsed.target_hosting).toBe("external");
    expect(parsed.permission_confirmed).toBe(true);
    expect(onSubmitted).toHaveBeenCalledWith({
      id: "clone_a1b2c3d4e5f6",
      site: "pulseboard.example.com",
    });
  });
});

describe("CloneApprovalCard (Needs You)", () => {
  const APPROVAL = {
    clone_id: "clone_112233445566",
    site_host: "pulseboard.example.com",
    requester_name: "May Chen",
    requester_role: "member",
    target_hosting: "internal" as const,
    permission_confirmed_at: "today at 14:02",
    allowed_origins: ["https://pulseboard.example.com"],
    retention_days: 7,
  };

  it("gates Approve/Decline to owner/admin only", () => {
    render(<CloneApprovalCard data={APPROVAL} canApprove={false} />);
    expect(screen.getByText("Approve copying pulseboard.example.com")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Approve$/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Decline$/i })).toBeNull();
    expect(screen.getByTestId("clone-owner-admin-only")).toBeTruthy();
  });

  it("approves via POST /api/clones/[id]/approve for owner/admin and shows Open project link", async () => {
    const fetchMock = okJson({ ok: true, project: "clone-pulseboard-example-com" });
    const onResolved = vi.fn();
    render(
      <CloneApprovalCard
        data={APPROVAL}
        canApprove={true}
        fetchImpl={fetchMock}
        onResolved={onResolved}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /^Approve$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Approved — capture queued/i)).toBeTruthy();
    });
    const projectLink = screen.getByRole("link", { name: /^Open project$/i });
    expect(projectLink.getAttribute("href")).toBe("/projects/clone-pulseboard-example-com");
    const [url, init] = (fetchMock as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe("/api/clones/clone_112233445566/approve");
    expect(init.method).toBe("POST");
    expect(onResolved).toHaveBeenCalledWith("approved");
  });

  it("shows Open project link when clone approval already has a linked project", () => {
    render(
      <CloneApprovalCard
        data={{ ...APPROVAL, project: "existing-clone-proj" }}
        canApprove={true}
      />,
    );
    const projectLink = screen.getByRole("link", { name: /^Open project$/i });
    expect(projectLink.getAttribute("href")).toBe("/projects/existing-clone-proj");
  });

  it("declines via POST /api/clones/[id]/decline for owner/admin", async () => {
    const fetchMock = okJson({ ok: true });
    const onResolved = vi.fn();
    render(
      <CloneApprovalCard
        data={APPROVAL}
        canApprove={true}
        fetchImpl={fetchMock}
        onResolved={onResolved}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /^Decline$/i }));
    await waitFor(() => {
      expect(screen.getByText(/^Declined$/i)).toBeTruthy();
    });
    const [url] = (fetchMock as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe("/api/clones/clone_112233445566/decline");
    expect(onResolved).toHaveBeenCalledWith("declined");
  });
});

describe("ProjectSourceCard & QueuePositionChip", () => {
  const SOURCE: ProjectCloneSource = {
    clone_id: "clone_aabbccddeeff",
    status: "spec_ready",
    source_url: "https://pulseboard.example.com",
    source_site: "pulseboard.example.com",
    captured_at: "2026-12-26",
    approved_by: "Yan",
    origin_lock: "pulseboard.example.com",
    counts: { screens: 4, routes: 5, endpoints: 14, unknowns: 2 },
    confidence: { observed: 11, derived: 3, inferred: 2, unknown: 2 },
    active_step: { number: 5, total: 7, title: "Build features from spec" },
    queue_position: { position: 2, resource: "app-build", resource_label: "App builds" },
    spec_href: "/projects/pulseboard/files/docs/clone-spec/CLONE_SPEC.md",
    unknowns_href: "/projects/pulseboard/files/docs/clone-spec/UNKNOWNS.md",
  };

  it("renders Source provenance, counts, confidence pills, and queue chip", () => {
    render(<ProjectSourceCard source={SOURCE} />);
    expect(screen.getByRole("heading", { name: "Source" })).toBeTruthy();
    expect(screen.getByText("https://pulseboard.example.com")).toBeTruthy();
    expect(screen.getByTestId("clone-spec-counts").textContent).toContain("Screens");
    expect(screen.getByTestId("clone-spec-counts").textContent).toContain("14");
    expect(screen.getByText("Step 5 of 7 · Build features from spec")).toBeTruthy();
    expect(screen.getAllByText("Waiting · #2 in App builds").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Open CLONE_SPEC.md" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Review 2 unknowns" })).toBeTruthy();
  });

  it("links QueuePositionChip to /queue#<resource>", () => {
    render(
      <QueuePositionChip
        queue={{ position: 1, resource: "web-capture", resource_label: "Web capture" }}
      />,
    );
    const link = screen.getByRole("link", { name: /Waiting · #1 in Web capture/i });
    expect(link.getAttribute("href")).toBe("/queue#web-capture");
  });
});

describe("CaptureErrorCard", () => {
  it("renders refused origin and saves updated allowed origins via PATCH", async () => {
    const fetchMock = okJson({ ok: true });
    render(
      <CaptureErrorCard
        cloneId="clone_1234567890ab"
        initialAllowedOrigins={["https://pulseboard.example.com"]}
        error={{
          kind: "refused_origin",
          blocked_target: "http://169.254.169.254/latest/meta-data",
          source_site: "pulseboard.example.com",
        }}
        fetchImpl={fetchMock}
      />,
    );
    expect(screen.getByText("Capture refused — origin not allowed")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit allowed origins" }));
    fireEvent.click(screen.getByRole("button", { name: "Save allowed origins" }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });
    const [url, init] = (fetchMock as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe("/api/clones/clone_1234567890ab/origins");
    expect(init.method).toBe("PATCH");
  });

  it("renders failed capture with Try again, Upload HAR instead, and technical details", async () => {
    const fetchMock = okJson({ ok: true });
    render(
      <CaptureErrorCard
        cloneId="clone_1234567890ab"
        error={{
          kind: "failed",
          reason: "timed out after 5 min",
          target_url: "https://pulseboard.example.com/analytics",
          technical_details: "Error: Playwright page.goto timeout 300000ms",
        }}
        fetchImpl={fetchMock}
      />,
    );
    expect(screen.getByText("Capture failed — timed out after 5 min")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Upload HAR instead" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Show technical details" }));
    expect(screen.getByText(/Playwright page.goto timeout/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });
    const [url, init] = (fetchMock as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe("/api/clones/clone_1234567890ab/retry");
    expect(init.method).toBe("POST");
  });
});

describe("AppCard provenance & CloneReviewPanel", () => {
  const REVIEW: CloneReviewData = {
    clone_id: "clone_aabbccddeeff",
    source_site: "pulseboard.example.com",
    screens: [
      { id: "board", title: "Board", route: "/boards", parity_pct: 96, note: "layout & filters match" },
      { id: "analytics", title: "Analytics", route: "/analytics", parity_pct: 91 },
    ],
    routes_implemented: 5,
    routes_total: 5,
    endpoints_implemented: 12,
    endpoints_total: 14,
    copy_warnings: [
      {
        title: "Original brand name found in footer",
        detail: "Replace 'PulseBoard' with your app name.",
        file: "src/components/Footer.tsx",
        line: 18,
      },
    ],
  };

  it("extracts clone_source from tool.config_json.clone_source and renders Cloned from + CloneReviewPanel", () => {
    const tool = {
      id: "t1",
      name: "team-board",
      display_name: "Team Board",
      kind: "app",
      stack: "nextjs",
      owner_user_id: "u1",
      visibility: "shared",
      mode: "dev",
      status: "running",
      enabled: true,
      mcp_endpoint_ref: null,
      web_url: null,
      app_kind: "internal",
      preview_only: true,
      state: "preview",
      config_json: {
        clone_source: {
          urls: ["https://pulseboard.example.com", "https://pulseboard.example.com/analytics"],
          captured_at: "2026-12-26T10:00:00Z",
          clone_id: "clone_aabbccddeeff",
        },
      },
      clone_review: REVIEW,
    } as unknown as Tool;

    expect(cloneSourceOfTool(tool)?.site).toBe("pulseboard.example.com");

    render(<AppCard item={itemFromTool(tool)} variant="full" />);
    expect(screen.getByText("Internal app")).toBeTruthy();
    expect(screen.getByTestId("app-cloned-from").textContent).toBe(
      "Cloned from pulseboard.example.com",
    );
    expect(screen.getByText("Original vs Clone screenshots")).toBeTruthy();
    expect(screen.getByText("Parity report")).toBeTruthy();
    expect(screen.getByText("Copy-check warnings (1)")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Open preview/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Make it live/i })).toBeTruthy();

    // Switch tab to Analytics
    fireEvent.click(screen.getByRole("tab", { name: /Analytics/i }));
    expect(screen.getByTestId("clone-review-original").textContent).toContain("/analytics");
  });
});
