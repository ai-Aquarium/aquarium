/**
 * The project page's status panel names its run on every line: the open
 * run's card, the older run's slim line, the runs strip and the journey step.
 */
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { JourneyBar } from "@/components/projects/dashboard/JourneyBar";
import { NOW, delivery, output, project, run } from "@/components/projects/dashboard/__fixtures__/dashboard";
import { nextAction } from "@/components/projects/dashboard/nextAction";
import type { ProjectDetail } from "@/types";

import { OlderRunOutputs } from "./RunLines";

const noop = () => {};

function panel(p: ProjectDetail): string {
  const action = nextAction(p, null, [], null, NOW);
  return renderToStaticMarkup(
    <>
      <JourneyBar
        project={p}
        action={action}
        readiness={[]}
        canLead
        canAct
        onNavigate={noop}
        onReveal={noop}
        onChangeRequest={noop}
        flat
        showRuns
      />
      <OlderRunOutputs project={p} onNavigate={noop} onChangeRequest={noop} />
    </>,
  );
}

const WORKBOOK = (...ds: ReturnType<typeof delivery>[]) =>
  output({ title: "Auction workbook", status: "delivered", delivered_at: NOW, deliveries: ds });

describe("status panel while Run 12 works and Run 11's output waits", () => {
  const html = panel(
    project({
      runs: [run({ run_no: 12, status: "running", ended_at: null }), run({ run_no: 11 }), run({ run_no: 10 })],
      outputs: [WORKBOOK(delivery(11, NOW - 600))],
    }),
  );

  it("shows Run 11's output as one slim line, not a headline", () => {
    expect(html).toContain('data-component="OlderRunOutputs" data-run="11"');
    expect(html).toContain("Run 11&#x27;s “Auction workbook” isn&#x27;t accepted yet.");
    expect(html).toContain("Run 12 is making a newer one — you can wait for it.");
    expect(html).toContain("Review Run 11&#x27;s output");
    expect(html).not.toContain("delivered output isn");
    expect(html).not.toContain('data-component="JourneyHeadline"');
  });

  it("names the run on the 5-stop track and the runs strip", () => {
    expect(html).toContain('data-step="run" data-step-state="current"');
    expect(html).toContain(">Run 12<");
    expect(html).toMatch(/data-run="12" data-tone="live"[^>]*><b[^>]*>Run 12<\/b><span>· live/);
    expect(html).toMatch(/data-run="11" data-tone="attention"[^>]*><b[^>]*>Run 11<\/b><span>· not accepted/);
  });
});

describe("status panel after Run 12 delivers", () => {
  const html = panel(
    project({
      runs: [run({ run_no: 12 }), run({ run_no: 11 }), run({ run_no: 10 })],
      outputs: [WORKBOOK(delivery(11, NOW - 600), delivery(12, NOW - 60))],
    }),
  );

  it("only Run 12 asks for acceptance, as its own card", () => {
    expect(html).toContain('data-component="DeliveredRunCard" data-run="12"');
    expect(html).toContain("Delivered — waiting for your acceptance");
    expect(html).toContain("Run 12&#x27;s “Auction workbook” isn&#x27;t accepted yet");
    expect(html).toContain("Replaces Run 11&#x27;s unaccepted output — accepting Run 12&#x27;s is enough.");
    expect(html).toContain("Review Run 12&#x27;s output");
    expect(html).not.toContain('data-component="OlderRunOutputs"');
  });

  it("the older run's chip says it was replaced; the track moves to Review", () => {
    expect(html).toContain("· replaced by Run 12");
    expect(html).toContain("✓ Run 12");
    expect(html).toContain('data-step="review" data-step-state="current"');
  });
});
