import "server-only";

import { createHash } from "node:crypto";

import type { ProfileSummary } from "@/types";

import { CREATURE_IDS, isCreatureId, type CreatureId } from "./creatures";

/**
 * Stable creature for an agent profile with none saved — mirrors
 * `hermes_cli/aquarium_creatures.py::profile_creature`. The API already sends
 * each enrolment's creature; this covers an older backend that does not.
 */
export function profileCreature(name: string): CreatureId {
  const digest = createHash("sha256").update(`profile:${name}`, "utf8").digest();
  return CREATURE_IDS[digest.readUInt32BE(0) % CREATURE_IDS.length];
}

/**
 * The landing page's agent picker rows: the enrolled profiles, each with a
 * creature, and never empty — the session's profile stands in alone when the
 * enrolment list could not be read.
 */
export function landingAgents(profiles: ProfileSummary[], currentProfile: string): ProfileSummary[] {
  const rows = profiles.length
    ? profiles
    : [{ name: currentProfile, is_default: currentProfile === "default", description: "" }];
  return rows.map((p) => ({
    ...p,
    creature: isCreatureId(p.creature) ? p.creature : profileCreature(p.name),
  }));
}
