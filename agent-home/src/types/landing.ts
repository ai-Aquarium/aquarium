/**
 * Contract for the landing redesign (docs/design/landing-redesign).
 * BFF routes are owned by the backend workstreams; UI workstreams consume
 * these shapes through `src/lib/landing/api.ts` and must tolerate 404/502
 * (route not deployed yet, upstream down) by keeping the last good data.
 */

import type { CloneLinkQuestion } from "./clone";

export type NeedsYouSeverity = "blocking" | "approval" | "review" | "fyi";

export type NeedsYouSource =
  | "project_checkpoint"
  | "budget"
  | "card_wait"
  | "card_approval"
  | "card_blocked"
  | "output_acceptance"
  | "clarify"
  | "plan_approval"
  | "chat_tool_approval"
  | "webview_approval"
  | "todo"
  | "profile_suggestion"
  | "pin_suggestion"
  | "data_draft"
  | "data_schema"
  | "data_health"
  /** FG-03: someone claimed a source another user owns (box owner/admin only). */
  | "source_claim"
  | "upload_approval"
  /** A run finished while the project's schedule is paused: offer to resume. */
  | "schedule_resume"
  /** A preview-only app is ready for human review and promotion. */
  | "app_review"
  /** Owner/admin approval before capturing a web app for cloning. */
  | "clone_approval"
  /** Owner/admin choice of what links that can't be copied as-is do in the clone. */
  | "clone_link_decision"
  /** A pending notification that maps to no source above (e.g. a proactive ask). */
  | "notification";

export interface NeedsYouAction {
  id: string;
  label: string;
  style: "primary" | "secondary" | "danger";
  /** One-tap action: POST to an existing BFF route. */
  method?: "POST";
  endpoint?: string;
  body?: Record<string, unknown>;
  /** Navigation action. */
  href?: string;
}

export interface NeedsYouEntry {
  id: string;
  /** A duty of the owner/admin role, not of one person ("Team"). */
  team?: boolean;
  /** Somebody else's, shown by "Viewing": view-only (Open is the only action). */
  foreign?: boolean;
  owner_user_id?: string | null;
  source: NeedsYouSource;
  severity: NeedsYouSeverity;
  title: string;
  detail?: string | null;
  context: {
    project_slug?: string | null;
    /** The project's display name (resolved server-side; falls back to slug). */
    project_name?: string | null;
    run_no?: number | null;
    task_id?: string | null;
    session_id?: string | null;
    run_id?: string | null;
    profile?: string | null;
    /** Triage arrival this entry is about (`arrival:<surface>:<account>:<id>`);
     *  rows from several profiles for one arrival are merged into one entry. */
    arrival_key?: string | null;
    /** The system to-do a `todo:` alert is about. */
    todo_id?: string | null;
    /** The to-do is a suggested task right now: the task stands for this alert. */
    suggested?: boolean | null;
    /** Every profile that raised this arrival's to-do/alert. */
    profiles?: string[] | null;
    /** FG-03: the routed batch a triage to-do/alert came from ("Why this profile?"). */
    routing_source_id?: string | null;
    routing_batch_id?: string | null;
    /** FG-03 `source_claim`: the conflict to settle with keep / transfer. */
    conflict_id?: number | null;
    channel?: string | null;
    address?: string | null;
    claimant_user_id?: string | null;
    /** A reply to send (`todo-action:`): where the approved reply goes. */
    reply_channel?: string | null;
    reply_to?: string | null;
    reply_account?: string | null;
    reply_subject?: string | null;
    existing_owner_user_id?: string | null;
    /** `schedule_resume`: the finished run and the paused schedule details. */
    run_number?: number | null;
    run_outcome?: string | null;
    schedule_display?: string | null;
    paused_at?: number | null;
    paused_reason?: string | null;
    /** `app_review`: preview app waiting for review/promotion. */
    tool_name?: string | null;
    mode?: string | null;
    app_kind?: "internal" | "external" | null;
    display_name?: string | null;
    preview_path?: string | null;
    live_path?: string | null;
    app_state?: "preview" | "live" | "asleep" | "archived" | null;
    /** `clone_approval`: owner/admin approval before web capture begins. */
    clone_id?: string | null;
    site_host?: string | null;
    requester_name?: string | null;
    requester_role?: string | null;
    target_hosting?: "internal" | "external" | null;
    permission_confirmed_at?: string | null;
    allowed_origins?: string[] | null;
    retention_days?: number | null;
    viewer_can_approve?: boolean | null;
    /** `clone_link_decision`: undecided links and suggested `#sections`. */
    clone_links?: CloneLinkQuestion[] | null;
    clone_sections?: string[] | null;
  };
  created_at: number;
  href: string;
  actions: NeedsYouAction[];
  /** false → the landing page only offers "open", never a one-tap action. */
  reversible?: boolean;
  notification_id?: string | null;
  /** Translatable parts of `title` / `detail` (agent-home `needsYou` strings);
   *  `title` / `detail` stay the English fallback. */
  i18n?: { title?: NeedsYouTextPart[]; detail?: NeedsYouTextPart[] } | null;
}

export interface NeedsYouTextPart {
  key: string;
  vars?: Record<string, string | number>;
}

export interface NeedsYouResponse {
  items: NeedsYouEntry[];
  count: number;
  by_severity: Record<NeedsYouSeverity, number>;
  /** Every suggested task the caller has (staged/open, not snoozed), read with
   *  the same response's `context.suggested` marks; null when unavailable. */
  suggested_count?: number | null;
  collected_at: number;
}

/** GET /api/landing/bar — one poll for the top bar. */
export interface LandingBarResponse {
  health: {
    verdict: "ok" | "degraded" | "down";
    cpu_pct: number | null;
    mem_pct: number | null;
    disk_pct: number | null;
    build_mismatch: boolean;
    low_storage: boolean;
  };
  usage: { tokens_month: number | null };
  work: { running: number; waiting: number; cron_enabled: number };
  needs_you: { count: number; blocking: number };
  collected_at: number;
}

/** POST /api/chat/sessions/pin  { sessionId, pinned } */
export interface PinRequest {
  sessionId: string;
  pinned: boolean;
  profile?: string;
}

export interface PinResponse {
  session_id: string;
  pinned_at: number | null;
}

export interface PinSuggestion {
  session_id: string;
  title: string | null;
  /** Short human reason, e.g. "Unfinished: waiting on your answer". */
  reason: string;
  last_active: number | null;
}

/** GET /api/chat/pin-suggestions?profile= */
export interface PinSuggestionsResponse {
  items: PinSuggestion[];
  generated_at: number | null;
  /** False when `landing.pin_suggestions.enabled` is off in config.yaml. */
  enabled?: boolean;
  /** A fresh review is running; re-read shortly. */
  pending?: boolean;
  /** Who picked the current items: the auxiliary model or the heuristic. */
  source?: "model" | "heuristic" | null;
}

/** POST /api/chat/pin-suggestions/dismiss { sessionIds } */
export interface DismissPinSuggestionsRequest {
  sessionIds: string[];
  profile?: string;
}

/** GET /api/chat/sessions/rename?sessionId=&profile= — one conversation's title. */
export interface SessionTitleResponse {
  session_id: string;
  /** null while untitled; the agent auto-titles a few seconds after the first reply. */
  title: string | null;
}

/** PATCH /api/chat/sessions/rename { sessionId, title, profile? } — empty title clears it. */
export interface RenameSessionRequest {
  sessionId: string;
  title: string;
  profile?: string;
}

export interface RenameSessionResponse {
  ok: boolean;
  title: string;
}
