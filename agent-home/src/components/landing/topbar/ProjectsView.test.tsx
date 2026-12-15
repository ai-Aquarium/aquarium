// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { PinnedProject } from "@/types";
import { ProjectsView } from "./ProjectsView";

const PROJECT = (over: Partial<PinnedProject>): PinnedProject => ({
  id: "p1",
  slug: "gp-report",
  ref: "P8",
  name: "GP report",
  status: "active",
  health: "ok",
  latest_run: null,
  ...over,
});

afterEach(() => cleanup());

describe("ProjectsView", () => {
  it("renders nothing when nothing is pinned, like the Tools bar", () => {
    const { container } = render(<ProjectsView projects={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it("shows each project's number and name in pin order, linking to the project", () => {
    render(
      <ProjectsView
        projects={[
          PROJECT({ id: "b", slug: "second", ref: "P12", name: "Second" }),
          PROJECT({ id: "a", slug: "first", ref: "P8", name: "First" }),
        ]}
      />,
    );
    const refs = screen.getAllByTestId("projects-bar-ref").map((el) => el.textContent);
    expect(refs).toEqual(["P12", "P8"]);
    const titles = screen.getAllByTestId("projects-bar-title").map((el) => el.textContent);
    expect(titles).toEqual(["Second", "First"]);
    const links = screen.getAllByRole("listitem").map((li) => li.querySelector("a")?.getAttribute("href"));
    expect(links).toEqual(["/projects/second", "/projects/first"]);
    expect(screen.getByText("Edit pins").getAttribute("href")).toBe("/projects");
  });

  it("marks running and needs-you projects", () => {
    render(
      <ProjectsView
        projects={[
          PROJECT({ id: "r", latest_run: { run_no: 1, status: "running" } }),
          PROJECT({ id: "n", health: "attention" }),
          PROJECT({ id: "i" }),
        ]}
      />,
    );
    const states = screen.getAllByRole("listitem").map((li) => li.getAttribute("data-state"));
    expect(states).toEqual(["running", "needsYou", "idle"]);
  });
});
