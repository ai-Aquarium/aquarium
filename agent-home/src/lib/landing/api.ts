import { withTargetProfileQuery } from "@/lib/chat/profile";
import { withOwners } from "@/lib/viewing";
import { signedOut } from "@/lib/auth/expired-session";
import type {
  LandingBarResponse,
  NeedsYouResponse,
  PinResponse,
  PinSuggestionsResponse,
} from "@/types/landing";

/**
 * Browser-side reads for the landing page. Each returns `null` when the
 * route is missing or failing so callers keep their last good data; a 401
 * also sends the browser to sign in again.
 * Writes (pin, dismiss, needs-you actions) go through the existing
 * mutation hooks so they get the click lock and Idempotency-Key.
 */
async function getJson<T>(url: string): Promise<T | null> {
  try {
    const res = await fetch(url, { cache: "no-store", method: "GET" });
    if (signedOut(res) || !res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export const landingApi = {
  bar: () => getJson<LandingBarResponse>("/api/landing/bar"),
  needsYou: (opts?: { countOnly?: boolean; owners?: string[]; profile?: string }) => {
    const base = opts?.countOnly
      ? "/api/needs-you?include=count"
      : withOwners("/api/needs-you", opts?.owners ?? []);
    return getJson<NeedsYouResponse>(
      opts?.profile ? withTargetProfileQuery(base, opts.profile) : base,
    );
  },
  pinSuggestions: (profile?: string) =>
    getJson<PinSuggestionsResponse>(
      profile ? withTargetProfileQuery("/api/chat/pin-suggestions", profile) : "/api/chat/pin-suggestions",
    ),
};

export const LANDING_ROUTES = {
  pin: "/api/chat/sessions/pin",
  dismissPinSuggestions: "/api/chat/pin-suggestions/dismiss",
} as const;

export type { PinResponse };
