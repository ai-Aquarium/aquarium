import { describe, expect, it } from "vitest";

import { landingAgents, profileCreature } from "./profile-creature";

describe("profileCreature", () => {
  it("matches hermes_cli.aquarium_creatures.profile_creature", () => {
    // Values computed by the Python helper; the two must pick the same creature.
    expect(profileCreature("default")).toBe("swordfish");
    expect(profileCreature("maintenance")).toBe("shrimp");
    expect(profileCreature("storytellar-author")).toBe("manatee");
    expect(profileCreature("hr")).toBe("starfish");
  });
});

describe("landingAgents", () => {
  it("keeps a saved creature and fills a missing or unknown one", () => {
    const rows = landingAgents(
      [
        { name: "default", is_default: true, description: "", creature: "octopus" },
        { name: "maintenance", is_default: false, description: "" },
        { name: "hr", is_default: false, description: "", creature: "dragon" },
      ],
      "default",
    );
    expect(rows.map((r) => [r.name, r.creature])).toEqual([
      ["default", "octopus"],
      ["maintenance", "shrimp"],
      ["hr", "starfish"],
    ]);
  });

  it("falls back to the session's profile when no enrolments were read", () => {
    expect(landingAgents([], "maintenance")).toEqual([
      { name: "maintenance", is_default: false, description: "", creature: "shrimp" },
    ]);
  });
});
