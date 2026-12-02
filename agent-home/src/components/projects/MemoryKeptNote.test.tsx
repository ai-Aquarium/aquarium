import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { MemoryKeptNote } from "@/components/projects/ProjectLifecycleMenu";

describe("MemoryKeptNote (FG-39 delete dialog)", () => {
  it("says how many memories and documents a delete keeps", () => {
    const html = renderToStaticMarkup(<MemoryKeptNote counts={{ memories: 1, documents: 3 }} />);
    expect(html).toContain("Kept: 1 memory and 3 documents");
  });

  it("says nothing when there is nothing to keep or the count is unknown", () => {
    expect(renderToStaticMarkup(<MemoryKeptNote counts={{ memories: 0, documents: 0 }} />)).toBe("");
    expect(renderToStaticMarkup(<MemoryKeptNote counts={{ memories: null, documents: 2 }} />)).toBe("");
    expect(renderToStaticMarkup(<MemoryKeptNote counts={null} />)).toBe("");
  });
});
