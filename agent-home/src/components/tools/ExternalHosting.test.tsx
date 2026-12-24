// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn() }),
}));

import { AdoptExternalDialog } from "@/components/tools/AdoptExternalDialog";
import { ExternalHostingPanel } from "@/components/tools/ExternalHostingPanel";
import type { Tool } from "@/types";

const SAMPLE_EXTERNAL_TOOL: Tool = {
  id: "tol_billing",
  name: "billing-portal",
  kind: "external",
  hosting: "external",
  stack: "",
  owner_user_id: "u_owner",
  visibility: "private:u_owner",
  mode: "prod",
  status: "enabled",
  enabled: true,
  public_url: "https://billing.example.com",
  web_url: "https://billing.example.com",
  mcp_endpoint_ref: null,
  config_json: {},
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("AdoptExternalDialog", () => {
  it("requires explicit C6 approval checkbox and submits composable components", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ tool: { name: "billing-portal" }, hosting: { components: [] } }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const onClose = vi.fn();
    const onAdopted = vi.fn();
    render(<AdoptExternalDialog onClose={onClose} onAdopted={onAdopted} />);

    const submit = screen.getByRole("button", { name: /confirm and adopt/i }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);

    fireEvent.change(screen.getByLabelText("Solution slug"), {
      target: { value: "billing-portal" },
    });
    fireEvent.change(screen.getByLabelText("Component 1 resource reference"), {
      target: { value: "prj_123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /add hosting component/i }));
    fireEvent.change(screen.getByLabelText("Component 2 resource reference"), {
      target: { value: "svc_456" },
    });

    fireEvent.click(screen.getByLabelText("Confirm C6 adoption approval"));
    expect(submit.disabled).toBe(false);

    fireEvent.click(submit);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/tools/hosting/adopt");
    const parsed = JSON.parse(String(init.body));
    expect(parsed.name).toBe("billing-portal");
    expect(parsed.approved).toBe(true);
    expect(parsed.components).toHaveLength(2);
    expect(onAdopted).toHaveBeenCalledWith("billing-portal");
    expect(onClose).toHaveBeenCalled();
  });
});

describe("ExternalHostingPanel", () => {
  it("renders nothing for legacy external apps with no tool_hosting record", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ hosting: null }),
      }),
    );

    const { container } = render(<ExternalHostingPanel tool={SAMPLE_EXTERNAL_TOOL} />);
    await waitFor(() => expect(container.textContent).toBe(""));
  });

  it("renders components, auth_required banner, spend cap, deployments, and redacted logs", async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: string) => {
      if (input.includes("/hosting/deployments")) {
        return {
          ok: true,
          json: async () => ({
            deployments: [
              {
                component: "web",
                provider: "vercel",
                id: "dpl_1",
                state: "ready",
                commit_sha: "abc12345deadbeef",
                branch: "main",
              },
            ],
            errors: [],
          }),
        };
      }
      if (input.includes("/hosting/logs")) {
        return {
          ok: true,
          json: async () => ({
            component: "web",
            provider: "vercel",
            lines: ["[INFO] booted with [REDACTED]"],
            truncated: false,
          }),
        };
      }
      return {
        ok: true,
        json: async () => ({
          hosting: {
            tool_id: "tol_billing",
            tool_name: "billing-portal",
            hosting_mode: "adopt",
            monthly_spend_cap_usd: 50,
            last_status: { state: "auth_required", alerts: ["auth_required"] },
            last_usage: { monthly_spend_usd: 62.5, monthly_spend_cap_usd: 50, over_cap: true },
            components: [
              {
                role: "web",
                provider: "vercel",
                resource_ref: "prj_123",
                credential_provider: "vercel",
                credential_name: "vercel-own",
                last_status: { state: "auth_required" },
              },
            ],
          },
        }),
      };
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<ExternalHostingPanel tool={SAMPLE_EXTERNAL_TOOL} />);

    await screen.findByText("Adopt-only (read & observe)");
    expect(screen.getByText(/need reconnection/i)).toBeTruthy();
    expect(screen.getByText("$62.50")).toBeTruthy();
    expect(screen.getByText("Over spend cap")).toBeTruthy();
    expect(screen.getByText("prj_123")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /refresh external deployments/i }));
    await screen.findByText("abc12345");

    fireEvent.click(screen.getByRole("button", { name: /load redacted component logs/i }));
    await screen.findByText("[INFO] booted with [REDACTED]");
  });
});
