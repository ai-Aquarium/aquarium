// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const router = vi.hoisted(() => ({ push: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/mou-set",
  useRouter: () => router,
}));
vi.mock("@/components/projects/outputs/LatestOutputsShelf", () => ({
  LatestOutputsShelf: () => null,
}));

import { ProjectDetailView } from "@/components/projects/ProjectDetailView";
import { board, playbook, project } from "@/components/projects/dashboard/__fixtures__/dashboard";
import {
  answeredState,
  confirmedState,
  openState,
} from "@/components/projects/scope/__fixtures__/clarify";
import type { ClarifyState, ProjectPlaybookResponse } from "@/types";

function proposedPlaybook(): ProjectPlaybookResponse {
  const draft = { ...playbook().active!, active: 0, activated_at: null };
  return { active: null, revisions: [draft] };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  router.refresh.mockClear();
  router.push.mockClear();
});

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

async function flush() {
  await act(async () => {});
}

function stubWorkspaceFetch(
  clarify: ClarifyState,
  onPost?: (url: string, body: unknown) => Response,
) {
  const fetchMock = vi.fn((url: string, init?: RequestInit) => {
    if (init?.method === "POST" && onPost) {
      return Promise.resolve(onPost(url, init.body ? JSON.parse(String(init.body)) : undefined));
    }
    if (url.endsWith("/clarify")) {
      return Promise.resolve(json(200, clarify));
    }
    if (url.includes("/chat")) {
      return Promise.resolve(
        json(200, {
          session_id: "sess-1",
          channel_id: "ch-1",
          messages: [],
        }),
      );
    }
    return Promise.resolve(json(200, {}));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("ProjectDetailView — scope questions in middle Project chat", () => {
  it("renders open questions in the middle ProjectChatPanel, not stacked in the left ScopeTab, and saves + drafts in one click", async () => {
    const postCalls: Array<{ url: string; body: unknown }> = [];
    stubWorkspaceFetch(openState(), (url, body) => {
      postCalls.push({ url, body });
      if (url.endsWith("/answers")) {
        return json(200, answeredState());
      }
      if (url.endsWith("/confirm")) {
        return json(200, {
          state: confirmedState(),
          plan_draft: { status: "drafting" },
        });
      }
      return json(200, {});
    });

    const { container } = render(
      <ProjectDetailView
        project={project({
          clarify: {
            status: "open",
            round: 1,
            open_count: 3,
            answered_count: 0,
            understanding: null,
            confirmed_at: null,
          },
        })}
        board={board()}
        playbook={null}
        directives={null}
        callerUserId="yan"
        isInstanceAdmin={false}
      />,
    );
    await flush();

    // Questions live inside the middle ProjectChatPanel without unmounting the chat pane
    const chatPanel = container.querySelector('[data-component="ProjectChatEmbedded"]') as HTMLElement;
    expect(chatPanel).not.toBeNull();
    expect(chatPanel.querySelector('[data-component="ProjectChatClarifyRegion"]')).not.toBeNull();
    const chatQuestions = within(chatPanel).getByText("Answer the agent's 3 questions");
    expect(chatQuestions).toBeTruthy();

    // Answer chip + free text + skip update the counter
    const q1 = chatPanel.querySelector('[data-question-id="q1"]') as HTMLElement;
    fireEvent.click(within(q1).getByRole("button", { name: "Legal" }));
    expect(within(chatPanel).getByText(/1 of 3 answered/)).toBeTruthy();

    const q3 = chatPanel.querySelector('[data-question-id="q3"]') as HTMLElement;
    fireEvent.click(within(q3).getByRole("button", { name: "Skip" }));
    expect(within(chatPanel).getByText(/1 of 3 answered · 1 skipped/)).toBeTruthy();

    // No separate "Save answers" or "Here's what I understood" confirm step
    expect(within(chatPanel).queryByRole("button", { name: "Save answers" })).toBeNull();
    expect(within(chatPanel).queryByText("Here’s what I understood")).toBeNull();

    // One button saves answers and drafts the plan
    fireEvent.click(within(chatPanel).getByRole("button", { name: "Done — draft the plan" }));
    await flush();

    expect(postCalls.filter((c) => c.url.includes("/clarify/"))).toEqual([
      {
        url: "/api/projects/mou-set/clarify/answers",
        body: {
          answers: [
            { id: "q1", answer: "Legal" },
            { id: "q3", skip: true },
          ],
        },
      },
      {
        url: "/api/projects/mou-set/clarify/confirm",
        body: { draft_plan: true },
      },
    ]);
  });

  it("shows the agent's understanding in Project chat next to the drafted plan without a confirm button", async () => {
    stubWorkspaceFetch(confirmedState());

    const { container } = render(
      <ProjectDetailView
        project={project({
          clarify: {
            status: "confirmed",
            round: 1,
            open_count: 0,
            answered_count: 2,
            understanding: "Four MOUs for legal, in Word and PDF.",
            confirmed_at: 1713400000,
          },
        })}
        board={board()}
        playbook={proposedPlaybook()}
        directives={null}
        callerUserId="yan"
        isInstanceAdmin={false}
        initialTab="plan"
      />,
    );
    await flush();

    const chatPanel = container.querySelector('[data-component="ProjectChatEmbedded"]') as HTMLElement;
    expect(chatPanel).not.toBeNull();
    const card = chatPanel.querySelector('[data-component="ChatUnderstandingCard"]') as HTMLElement;
    expect(card).not.toBeNull();
    const toggle = within(card).getByRole("button", { name: /What I understood/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(within(card).queryByText("Four MOUs for legal, in Word and PDF.")).toBeNull();
    fireEvent.click(toggle);
    expect(within(card).getByText("Four MOUs for legal, in Word and PDF.")).toBeTruthy();
    const summary = within(card).getByRole("region", { name: /What I understood/ });
    expect(summary.getAttribute("tabindex")).toBe("0");
    expect(within(card).queryByRole("button", { name: /Confirm/ })).toBeNull();
    expect(screen.queryByText("Here’s what I understood")).toBeNull();
  });

  it("shows the agent's understanding on the Plan tab even before the first draft finishes populating playbook", async () => {
    stubWorkspaceFetch(confirmedState());

    const { container } = render(
      <ProjectDetailView
        project={project({
          clarify: {
            status: "confirmed",
            round: 1,
            open_count: 0,
            answered_count: 2,
            understanding: "Four MOUs for legal, in Word and PDF.",
            confirmed_at: 1713400000,
          },
        })}
        board={board()}
        playbook={null}
        directives={null}
        callerUserId="yan"
        isInstanceAdmin={false}
        initialTab="plan"
      />,
    );
    await flush();

    const chatPanel = container.querySelector('[data-component="ProjectChatEmbedded"]') as HTMLElement;
    const card = chatPanel.querySelector('[data-component="ChatUnderstandingCard"]') as HTMLElement;
    expect(card).not.toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: /What I understood/ }));
    expect(within(card).getByText("Four MOUs for legal, in Word and PDF.")).toBeTruthy();
  });

  it("drops the agent's understanding from Project chat once the plan is active", async () => {
    stubWorkspaceFetch(confirmedState());

    const { container } = render(
      <ProjectDetailView
        project={project({
          clarify: {
            status: "confirmed",
            round: 1,
            open_count: 0,
            answered_count: 2,
            understanding: "Four MOUs for legal, in Word and PDF.",
            confirmed_at: 1713400000,
          },
        })}
        board={board()}
        playbook={playbook()}
        directives={null}
        callerUserId="yan"
        isInstanceAdmin={false}
        initialTab="plan"
      />,
    );
    await flush();

    const chatPanel = container.querySelector('[data-component="ProjectChatEmbedded"]') as HTMLElement;
    expect(chatPanel.querySelector('[data-component="ChatUnderstandingCard"]')).toBeNull();
  });

  it("keeps a refused draft alert visible in Project chat after questions unmount", async () => {
    stubWorkspaceFetch(answeredState(), (url) => {
      if (url.endsWith("/confirm")) {
        return json(200, {
          state: confirmedState(),
          plan_draft: { status: "refused", detail: "Add at least one output first." },
        });
      }
      return json(200, {});
    });

    const { container } = render(
      <ProjectDetailView
        project={project({
          clarify: {
            status: "answered",
            round: 1,
            open_count: 0,
            answered_count: 2,
            understanding: "Four MOUs, one per partner, for legal sign-off.",
            confirmed_at: null,
          },
        })}
        board={board()}
        playbook={null}
        directives={null}
        callerUserId="yan"
        isInstanceAdmin={false}
      />,
    );
    await flush();

    const chatPanel = container.querySelector('[data-component="ProjectChatEmbedded"]') as HTMLElement;
    fireEvent.click(within(chatPanel).getByRole("button", { name: "Done — draft the plan" }));
    await flush();

    const refusal = chatPanel.querySelector('[data-component="ChatDraftRefusal"]') as HTMLElement;
    expect(refusal).not.toBeNull();
    expect(refusal.textContent).toContain("Add at least one output first.");
  });
});
