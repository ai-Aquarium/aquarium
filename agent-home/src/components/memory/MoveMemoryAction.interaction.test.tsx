// @vitest-environment jsdom
/** FG-39: the move picker offers every project the caller can open. */
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { MoveMemoryAction } from "./MemoryMap";

afterEach(cleanup);

describe("MoveMemoryAction project picker", () => {
  it("lists every page of projects", async () => {
    const fetchMock = vi.fn((url: string) =>
      Promise.resolve(
        new Response(
          JSON.stringify(
            url.includes("cursor=c2")
              ? { items: [{ id: "p2", slug: "later", name: "Later project" }], next_cursor: null }
              : { items: [{ id: "p1", slug: "first", name: "First project" }], next_cursor: "c2" },
          ),
          { status: 200 },
        ),
      ),
    );
    const { getByText, findByText } = render(
      <MoveMemoryAction
        point={{
          id: "m1", x: 0, y: 0, owner_user_id: "leo", topic: null, kind: "fact",
          elevated: false, provenance: "", label: "x", movable: true, project_id: null,
        }}
        fetchImpl={fetchMock as unknown as typeof fetch}
      />,
    );
    fireEvent.click(getByText("Move to a project…"));
    expect(await findByText("Later project")).toBeTruthy();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  });
});
