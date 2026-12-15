import { describe, expect, it } from "vitest";

import { splitRunCards } from "./run-card";

describe("splitRunCards", () => {
  it("lifts the run card line out of the reply", () => {
    const out = splitRunCards(
      "Plan v4 is active and Run 2 started.\n\n[run card: bm-daily-report P8-R2 v4 activated]",
    );
    expect(out.text).toBe("Plan v4 is active and Run 2 started.");
    expect(out.cards).toEqual([
      { slug: "bm-daily-report", ref: "P8-R2", runNo: 2, rev: 4, activated: true },
    ]);
  });

  it("reads a run on the plan that was already active", () => {
    expect(splitRunCards("[run card: p8 p8-r3 v4]").cards).toEqual([
      { slug: "p8", ref: "P8-R3", runNo: 3, rev: 4, activated: false },
    ]);
  });

  it("leaves inline mentions, code blocks and malformed lines alone", () => {
    const text =
      "It prints [run card: x P1-R1 v1].\n```\n[run card: y P2-R1 v1]\n```\n[run card: z P3 v1]";
    expect(splitRunCards(text)).toEqual({ text, cards: [] });
  });

  it("draws one card per run", () => {
    const out = splitRunCards("[run card: a P1-R2 v1]\n[run card: a P1-R2 v1]");
    expect(out.cards).toHaveLength(1);
  });
});
