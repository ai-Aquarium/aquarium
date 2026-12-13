// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { MOCK_NOW } from "./mockData";
import { ScheduledPanelBody } from "./ScheduledPanel";

afterEach(cleanup);

describe("ScheduledPanelBody", () => {
  it("shows loading before the first read and an error when the read failed", () => {
    const { container, unmount } = render(
      <ScheduledPanelBody summary={null} loaded={false} now={MOCK_NOW} countsLine="" />,
    );
    expect(container.querySelector('[data-state="loading"]')?.textContent).toBe("Loading what's scheduled…");
    unmount();
    render(<ScheduledPanelBody summary={null} loaded now={MOCK_NOW} countsLine="" />);
    expect(screen.getByRole("alert").textContent).toContain("Couldn't load what's scheduled.");
  });
});
