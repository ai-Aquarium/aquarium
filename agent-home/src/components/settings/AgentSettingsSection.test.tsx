import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { AgentSettingsSection } from "@/components/settings/AgentSettingsSection";
import type { AgentSettingsResponse } from "@/types";

const SETTINGS: AgentSettingsResponse = {
  max_turns: 500,
  default_max_turns: 90,
  min: 1,
  max: 10000,
  managed: false,
  effective: "next_run",
};

describe("AgentSettingsSection", () => {
  it("shows the configured limit, the default and the bounds", () => {
    const html = renderToStaticMarkup(<AgentSettingsSection settings={SETTINGS} />);
    expect(html).toContain("Iteration limit");
    expect(html).toContain('value="500"');
    expect(html).toContain("Default 90");
    expect(html).toContain("Save limit");
  });

  it("says a change applies from the next run", () => {
    const html = renderToStaticMarkup(<AgentSettingsSection settings={SETTINGS} />);
    expect(html).toContain("Changes apply");
    expect(html).toContain("from the next run");
  });

  it("explains an out-of-range value instead of only disabling Save", () => {
    const html = renderToStaticMarkup(
      <AgentSettingsSection settings={{ ...SETTINGS, max_turns: 20000 }} />,
    );
    expect(html).toContain("Enter a whole number from 1 to 10000.");
    expect(html).toContain('aria-invalid="true"');
  });

  it("shows no validation message for a valid value", () => {
    const html = renderToStaticMarkup(<AgentSettingsSection settings={SETTINGS} />);
    expect(html).not.toContain("Enter a whole number");
  });

  it("is read-only for a non-owner", () => {
    const html = renderToStaticMarkup(
      <AgentSettingsSection settings={SETTINGS} readOnly />,
    );
    expect(html).toContain("Only the owner can change the iteration limit");
    expect(html).not.toContain("Save limit");
    expect(html).toContain("disabled");
  });

  it("is locked when the managed layer pins the value", () => {
    const html = renderToStaticMarkup(
      <AgentSettingsSection settings={{ ...SETTINGS, managed: true }} />,
    );
    expect(html).toContain("set by your administrator");
    expect(html).not.toContain("Save limit");
  });

  it("explains when the settings could not be loaded", () => {
    const html = renderToStaticMarkup(<AgentSettingsSection settings={null} />);
    expect(html).toContain("could not be loaded");
  });
});
