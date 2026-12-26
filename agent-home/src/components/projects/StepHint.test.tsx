import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/digest",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

import { PlanPanel } from "@/components/projects/panels/PlanPanel";
import { RunView } from "@/components/projects/RunView";
import type { ProjectPlaybookResponse, ProjectRun } from "@/types";

const HINTS = { draft: { median_duration_seconds: 240, samples: 3 } };

const run = (over: Partial<ProjectRun>) =>
  ({
    id: "run_4", project_id: "p", run_no: 4, status: "running", started_at: 1_700_000_000,
    ended_at: null, completion_percent: 50, deliveries: [],
    cards: [
      { task_id: "t1", step_key: "draft", status: "done", title: "Draft it" },
      { task_id: "t2", step_key: "send", status: "running", title: "Send it" },
    ],
    ...over,
  }) as unknown as ProjectRun;

const playbook = {
  active: { rev: 1, steps: [{ key: "draft", title: "Draft it" }, { key: "send", title: "Send it" }] },
  revisions: [],
} as unknown as ProjectPlaybookResponse;

const count = (html: string) => html.split('data-component="StepHint"').length - 1;

describe("typical step times", () => {
  it("sits on the run's steps with history and leaves the progress count alone", () => {
    const html = renderToStaticMarkup(<RunView slug="digest" run={run({ step_hints: HINTS })} />);
    expect(html).toContain("typical ~4m");
    expect(count(html)).toBe(1);
    expect(html).toContain("1 of 2 steps done");
    expect(html).toContain("50%");
  });

  it("shows on the plan's steps, and nowhere without history", () => {
    const plan = (stepHints?: typeof HINTS) =>
      renderToStaticMarkup(
        <PlanPanel
          slug="digest" playbook={playbook} profiles={[]} canActivate archived={false}
          stepHints={stepHints}
        />,
      );
    expect(count(plan(HINTS))).toBe(1);
    expect(count(plan())).toBe(0);
    expect(count(renderToStaticMarkup(<RunView slug="digest" run={run({})} />))).toBe(0);
  });
});
