import { describe, expect, it } from "vitest";

import { hasAnyInput, inputsSummary } from "@/components/projects/inputs/wizard";

const NONE = { files: 0, memories: 0, links: 0 };

describe("inputs tally helpers", () => {
  it("reports whether any input is queued", () => {
    expect(hasAnyInput(NONE)).toBe(false);
    expect(hasAnyInput({ ...NONE, files: 1 })).toBe(true);
    expect(hasAnyInput({ ...NONE, memories: 1 })).toBe(true);
    expect(hasAnyInput({ ...NONE, links: 1 })).toBe(true);
  });

  it("summarises inputs in plain words", () => {
    expect(inputsSummary(NONE)).toBeNull();
    expect(inputsSummary({ files: 1, memories: 1, links: 1 })).toBe(
      "1 file · 1 memory · 1 link or note",
    );
    expect(inputsSummary({ files: 2, memories: 3, links: 0 })).toBe("2 files · 3 memories");
  });
});
