// @vitest-environment jsdom
/** Settings → Uploads saves both limits together, so editing one never moves the other. */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { UploadsSettings } from "@/components/settings/AppsSettings";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const MB = 1024 * 1024;

describe("UploadsSettings", () => {
  it("keeps the shown hard limit when only the no-approval limit is lowered", async () => {
    const view = {
      max_bytes: 1024 * MB,
      default_max_bytes: 1024 * MB,
      approved_max_bytes: 3072 * MB,
      default_approved_max_bytes: 5120 * MB,
      min_max_bytes: MB,
      max_max_bytes: 5120 * MB,
      legacy_override_bytes: null,
    };
    const puts: unknown[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "PUT") puts.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify(view), { status: 200, headers: { "content-type": "application/json" } });
    });
    render(<UploadsSettings />);
    const field = (await screen.findByDisplayValue("1024")) as HTMLInputElement;
    fireEvent.change(field, { target: { value: "500" } });
    const save = document.querySelector('[data-action="save-uploads"]') as HTMLButtonElement;
    fireEvent.click(save);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toEqual({ max_bytes: 500 * MB, approved_max_bytes: 3072 * MB });
  });
});
