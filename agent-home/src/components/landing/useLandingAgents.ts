"use client";

import { useMemo } from "react";

import { usePersistentState } from "@/lib/use-persistent-state";
import type { ProfileSummary } from "@/types";

export const LEFT_AGENT_STORAGE_KEY = "aquarium.landing.leftProfile";
export const RIGHT_AGENT_STORAGE_KEY = "aquarium.landing.rightProfile";

const identity = (v: string) => v;

/**
 * Resolve a remembered profile against the user's current active enrolments.
 * Falls back to `currentProfile` if the remembered profile is no longer
 * available, or to the first enrolled profile if `currentProfile` isn't listed.
 */
export function resolvePanelProfile(
  stored: string,
  profiles: readonly ProfileSummary[],
  currentProfile: string,
): string {
  if (profiles.some((p) => p.name === stored)) return stored;
  if (profiles.some((p) => p.name === currentProfile)) return currentProfile;
  return profiles[0]?.name ?? currentProfile;
}

/**
 * The `?profile=` query/body value to send when targeting `selected` from a
 * session signed into `sessionProfile`.
 *
 * - Non-default target: always send `selected`.
 * - Default target while signed into a non-default session: send `"default"` so
 *   the BFF does not fall back to the session's profile.
 * - Default target while signed into `"default"`: omit (`undefined`), keeping
 *   single-profile / default-session requests identical to existing callers.
 */
export function targetProfileParam(
  selected: string,
  sessionProfile: string,
): string | undefined {
  if (selected !== "default") return selected;
  return sessionProfile !== "default" ? "default" : undefined;
}

/**
 * Independent agent selections for the left (Chats & Incomings) and right
 * (Needs you) landing panels, remembered per browser in localStorage.
 */
export function useLandingAgents(
  profiles: readonly ProfileSummary[],
  currentProfile: string,
) {
  const [storedLeft, setLeftProfile] = usePersistentState<string>(
    LEFT_AGENT_STORAGE_KEY,
    currentProfile,
    identity,
    identity,
  );
  const [storedRight, setRightProfile] = usePersistentState<string>(
    RIGHT_AGENT_STORAGE_KEY,
    currentProfile,
    identity,
    identity,
  );

  const agentList = useMemo<ProfileSummary[]>(
    () =>
      profiles.length > 0
        ? [...profiles]
        : [{ name: currentProfile, is_default: currentProfile === "default", description: "" }],
    [profiles, currentProfile],
  );

  const leftProfile = resolvePanelProfile(storedLeft, agentList, currentProfile);
  const rightProfile = resolvePanelProfile(storedRight, agentList, currentProfile);

  return {
    agents: agentList,
    leftProfile,
    setLeftProfile,
    rightProfile,
    setRightProfile,
  };
}
