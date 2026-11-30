// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { RunReport } from "@/components/projects/execution/RunReport";

afterEach(cleanup);

describe("RunReport", () => {
  it("says what the run did and where that came from", () => {
    render(<RunReport report={{ text: "Run 10 delivered: 99.7% match", source: "delivery" }} />);
    expect(screen.getByTestId("run-report").textContent).toContain("99.7% match");
    expect(screen.getByText("From the delivery note")).toBeTruthy();
  });

  it("names the card a card summary came from and expands a long one", () => {
    render(
      <RunReport
        report={{ text: "x".repeat(500), source: "card", card_title: "Deliver the workbook" }}
      />,
    );
    expect(screen.getByText("From card “Deliver the workbook”")).toBeTruthy();
    fireEvent.click(screen.getByText("Show all"));
    expect(screen.getByText("Show less")).toBeTruthy();
  });

  it("renders nothing without a report", () => {
    const { container } = render(<RunReport report={null} />);
    expect(container.textContent).toBe("");
  });
});
