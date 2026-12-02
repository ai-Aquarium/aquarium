// @vitest-environment jsdom
/** The atlas page: the server component fetches the payload (with `?agent=`)
 * and hands it to AtlasClient; a 404 upstream is Next's not-found (C2). */
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const atlasMock = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), refresh: vi.fn() }),
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

vi.mock("@/lib/auth/principal", () => ({
  requirePrincipal: async () => ({ user_id: "leo", role: "owner" }),
  apiClientForRequest: async () => ({ getGoalAtlas: atlasMock }),
}));

vi.mock("@/i18n/server", async () => {
  const { createTranslator } = await import("@/i18n/translate");
  const goalAtlas = (await import("@/i18n/messages/en/goalAtlas.json")).default;
  return { getT: async (ns: string) => createTranslator({ goalAtlas }, ns) };
});

vi.mock("@/components/MobileShell", () => ({
  MobileShell: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="shell">{children}</div>
  ),
}));

import { HermesApiError } from "@/lib/api/client";
import type { GoalAtlasPayload } from "@/types";

import Page from "./page";

afterEach(() => {
  cleanup();
  atlasMock.mockReset();
});

const PAYLOAD: GoalAtlasPayload = {
  goal: {
    id: "g1",
    title: "Revenue",
    score: 58,
    level: 0,
    path: [{ id: "g1", title: "Revenue" }],
    measurable: true,
    source: "manual",
  },
  metrics: [],
  tree: [{ id: "g1", title: "Revenue", score: 58, depth: 0, children_hint: 0, pending_n: 0 }],
  edges: { projects: [], skills: [], data: [], agents: [] },
  agents: [],
  suggestions: [],
  versions: [],
};

describe("Goal atlas page", () => {
  it("fetches the payload for the goalId param and renders the shell", async () => {
    atlasMock.mockResolvedValue(PAYLOAD);
    const ui = await Page({
      params: Promise.resolve({ goalId: "g1" }),
      searchParams: Promise.resolve({ agent: "growth" }),
    });
    expect(atlasMock).toHaveBeenCalledWith("g1", { agent: "growth" });
    const { container } = render(ui);
    expect(container.querySelector('[data-component="GoalAtlas"]')).not.toBeNull();
  });

  it("omits the agent option when no ?agent= is given", async () => {
    atlasMock.mockResolvedValue(PAYLOAD);
    await Page({ params: Promise.resolve({ goalId: "g1" }) });
    expect(atlasMock).toHaveBeenCalledWith("g1", {});
  });

  it("renders not-found for a missing or unreadable goal (404)", async () => {
    atlasMock.mockRejectedValue(new HermesApiError(404, "not found"));
    await expect(
      Page({ params: Promise.resolve({ goalId: "nope" }) }),
    ).rejects.toThrow("NEXT_NOT_FOUND");
  });
});
