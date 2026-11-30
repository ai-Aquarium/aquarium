import { describe, expect, it } from "vitest";

import {
  NOW,
  delivery,
  output,
  project,
  run,
} from "@/components/projects/dashboard/__fixtures__/dashboard";
import type { ProjectDelivery } from "@/types";

import { awaitingByRun, latestDeliveryRun, olderAwaiting, runChips } from "./runLabels";


const WORKBOOK = (...deliveries: ProjectDelivery[]) =>
  output({ title: "Auction workbook", status: "delivered", delivered_at: NOW, deliveries });

describe("latestDeliveryRun", () => {
  it("is the run of the newest delivery, null when unknown", () => {
    expect(latestDeliveryRun(WORKBOOK(delivery(12, NOW), delivery(11, NOW - 60)))).toBe(12);
    expect(latestDeliveryRun(WORKBOOK())).toBeNull();
    expect(latestDeliveryRun(WORKBOOK(delivery(null, NOW)))).toBeNull();
  });
});

describe("awaitingByRun", () => {
  it("groups unaccepted outputs by the run that delivered them last", () => {
    const p = project({
      outputs: [
        WORKBOOK(delivery(11, NOW - 600)),
        output({ id: "out_2", status: "accepted", deliveries: [delivery(10, NOW - 900)] }),
      ],
    });
    expect(awaitingByRun(p)).toEqual([expect.objectContaining({ runNo: 11, replaces: [] })]);
  });

  it("a newer delivery of the same output replaces the older run's", () => {
    const p = project({ outputs: [WORKBOOK(delivery(11, NOW - 600), delivery(12, NOW))] });
    expect(awaitingByRun(p)).toEqual([expect.objectContaining({ runNo: 12, replaces: [11] })]);
  });

  it("is null when any unaccepted output has no known run (older servers)", () => {
    expect(awaitingByRun(project({ outputs: [WORKBOOK(delivery(null, NOW))] }))).toBeNull();
  });
});

describe("olderAwaiting", () => {
  it("is the older run's output while a newer run works", () => {
    const p = project({
      runs: [run({ run_no: 12, status: "running" }), run({ run_no: 11 })],
      outputs: [WORKBOOK(delivery(11, NOW - 600))],
    });
    expect(olderAwaiting(p).map((g) => g.runNo)).toEqual([11]);
  });

  it("is empty when no run is open, or the open run delivered it", () => {
    const done = project({ runs: [run({ run_no: 11 })], outputs: [WORKBOOK(delivery(11, NOW))] });
    expect(olderAwaiting(done)).toEqual([]);
    const own = project({ runs: [run({ run_no: 12, status: "waiting" })], outputs: [WORKBOOK(delivery(12, NOW))] });
    expect(olderAwaiting(own)).toEqual([]);
  });
});

describe("runChips", () => {
  const runs = [run({ run_no: 12, status: "running" }), run({ run_no: 11 }), run({ run_no: 10 }), run({ run_no: 9 })];

  it("names the last three runs oldest first, the live one and the unaccepted one", () => {
    const p = project({ runs, outputs: [WORKBOOK(delivery(11, NOW - 600))] });
    expect(runChips(p)).toEqual([
      { runNo: 10, text: "✓ closed", tone: "muted" },
      { runNo: 11, text: "not accepted", tone: "attention" },
      { runNo: 12, text: "live", tone: "live" },
    ]);
  });

  it("after the newer run delivers, the older run reads replaced by it", () => {
    const p = project({
      runs: [run({ run_no: 12 }), run({ run_no: 11 }), run({ run_no: 10 })],
      outputs: [WORKBOOK(delivery(11, NOW - 600), delivery(12, NOW))],
    });
    expect(runChips(p).map((c) => `Run ${c.runNo} · ${c.text}`)).toEqual([
      "Run 10 · ✓ closed",
      "Run 11 · replaced by Run 12",
      "Run 12 · needs acceptance",
    ]);
  });
});
