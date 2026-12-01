// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { installDecision, SkillsHubView } from "@/components/skills/SkillsHubView";
import type { SkillHubScan } from "@/types";

const scanOf = (verdict: string, policy: SkillHubScan["policy"]): SkillHubScan => ({
  name: "x",
  identifier: "x",
  source: "github",
  trust_level: "community",
  verdict,
  summary: "",
  policy,
  policy_reason: "",
  findings: [],
  severity_counts: {},
});

const fetchMock = vi.fn();
const reply = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));

const RESULTS = ["safe", "caution", "dangerous"].map((v) => ({
  name: `linear-${v}`,
  description: v,
  source: "github",
  identifier: `id-${v}`,
  trust_level: v === "safe" ? "trusted" : "community",
  repo: null,
  tags: [],
}));

describe("installDecision", () => {
  it("blocks dangerous, asks on caution, allows safe", () => {
    expect(installDecision(scanOf("dangerous", "block"))).toBe("block");
    expect(installDecision(scanOf("caution", "ask"))).toBe("ask");
    expect(installDecision(scanOf("safe", "allow"))).toBe("allow");
    expect(installDecision(scanOf("safe", "block"))).toBe("block");
    expect(installDecision(undefined)).toBe("unknown");
  });
});

describe("SkillsHubView", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url.startsWith("/api/skills/hub/sources")) {
        return reply({ sources: [{ id: "github", label: "GitHub" }], featured: RESULTS, installed: {}, index_available: true });
      }
      if (url.startsWith("/api/skills/hub/browse")) {
        const p = new URL(url, "http://x").searchParams;
        const offset = Number(p.get("offset") ?? 0);
        return reply({
          results: offset === 0 ? RESULTS : [{ ...RESULTS[0], identifier: "id-page2", name: "page-two" }],
          total: 23,
          offset,
          limit: 20,
          source_counts: { github: 21, official: 2 },
          source_labels: { github: "GitHub", official: "Official (Nous)" },
          index_available: true,
          installed: {},
        });
      }
      if (url.startsWith("/api/skills/hub/scan")) {
        const v = url.split("id-")[1];
        return reply(scanOf(v, v === "safe" ? "allow" : v === "caution" ? "ask" : "block"));
      }
      if (url === "/api/skills/hub/install" && init?.method === "POST") return reply({ ok: true });
      return reply({}, 404);
    });
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("shows trust and scan verdicts; dangerous is blocked, caution asks first", async () => {
    render(<SkillsHubView profile="coder" onInstalled={async () => {}} />);
    await screen.findByText("scan: Dangerous");
    expect(screen.getByText("scan: Safe")).toBeTruthy();
    expect(screen.getByText("trusted")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Install blocked" }) as HTMLButtonElement).disabled).toBe(true);

    const caution = document.querySelector('[data-identifier="id-caution"]')!;
    fireEvent.click(caution.querySelector("button:last-child")!);
    expect(await screen.findByText(/flagged this skill as/i)).toBeTruthy();
    expect(fetchMock.mock.calls.some(([u]) => u === "/api/skills/hub/install")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Install anyway" }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/skills/hub/install",
        expect.objectContaining({ body: JSON.stringify({ identifier: "id-caution", profile: "coder" }) }),
      ),
    );
  });

  it("pages through the whole hub and filters by source", async () => {
    render(<SkillsHubView profile="coder" onInstalled={async () => {}} />);
    expect((await screen.findByText(/of 23/)).textContent).toBe("1–3 of 23");
    expect(screen.getByRole("button", { name: /All 23/ }).getAttribute("aria-pressed")).toBe("true");
    expect((screen.getByRole("button", { name: "Previous" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("page-two");
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("offset=20"))).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /Official \(Nous\) 2/ }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([u]) => /source=official&offset=0/.test(String(u)))).toBe(true),
    );
  });
});
