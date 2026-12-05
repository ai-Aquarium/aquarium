import { describe, expect, it } from "vitest";

import { agentDisplayName, agentDisplayNameFor } from "@/lib/profiles/display-name";

describe("agentDisplayName", () => {
  it("prefers the display name and falls back to the profile name", () => {
    expect(agentDisplayName({ name: "default", display_name: "Leo's assistant" })).toBe("Leo's assistant");
    expect(agentDisplayName({ name: "coder", display_name: "  " })).toBe("coder");
    expect(agentDisplayName({ name: "coder" })).toBe("coder");
  });

  it("looks a name up in a profile list, else uses the fallback", () => {
    const profiles = [{ name: "default", display_name: "Main" }, { name: "hr" }];
    expect(agentDisplayNameFor("default", profiles)).toBe("Main");
    expect(agentDisplayNameFor("hr", profiles, (n) => n.toUpperCase())).toBe("HR");
    expect(agentDisplayNameFor("gone", [], () => "Default")).toBe("Default");
  });
});
