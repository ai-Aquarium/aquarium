import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

// The form navigates with next/navigation — stub the router hook so SSR
// rendering works.
vi.mock("next/navigation", () => ({
  usePathname: () => "/projects/new",
  useRouter: () => ({ refresh: () => {}, push: () => {} }),
}));

import { NewProjectForm } from "@/components/projects/NewProjectForm";

describe("NewProjectForm", () => {
  it("renders the one-screen layout with no 4-step wizard or plan-mode choice", () => {
    const html = renderToStaticMarkup(<NewProjectForm servingProfile="default" />);
    expect(html).toContain("What should get done?");
    expect(html).toContain("How often");
    expect(html).toContain("Who checks the work");
    expect(html).toContain("Me, before anything is sent");
    expect(html).toContain("Name");
    expect(html).toContain("Output");
    expect(html).toContain("+ Add files, memories or links");
    expect(html).toContain("Cancel");
    expect(html).toContain("Create — the agent asks a few questions next");

    // No 4-step wizard chrome and no 3-way plan choice.
    expect(html).not.toContain("Step 1 of 4");
    expect(html).not.toContain("Next: inputs");
    expect(html).not.toContain("Let the agent draft the plan right away");
    expect(html).not.toContain("I’ll write it myself");
    // Inputs panel starts collapsed.
    expect(html).not.toContain("Drop files here");
  });
});
