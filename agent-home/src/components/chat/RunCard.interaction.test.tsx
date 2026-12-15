// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { RunCard } from "@/components/chat/RunCard";

afterEach(() => cleanup());

describe("RunCard", () => {
  it("names the run, its plan and opens the run by ref", () => {
    const r = render(
      <RunCard card={{ slug: "bm-daily-report", ref: "P8-R2", runNo: 2, rev: 4, activated: true }} />,
    );
    expect(r.getByText("Run 2 started")).toBeTruthy();
    expect(r.getByText("P8-R2")).toBeTruthy();
    expect(r.getByText("Uses plan v4, made active for this run")).toBeTruthy();
    expect(r.getByRole("link", { name: "Open run" }).getAttribute("href")).toBe("/go/P8-R2");
  });

  it("says the plan was already active", () => {
    const r = render(
      <RunCard card={{ slug: "p8", ref: "P8-R3", runNo: 3, rev: 4, activated: false }} />,
    );
    expect(r.getByText("Uses plan v4")).toBeTruthy();
  });
});
