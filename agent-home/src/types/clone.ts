/**
 * Shared types for REA web-app cloning UI in agent-home.
 * Mirrors the Phase 1 (`app_clones`) and Phase 2 (spec/compare/provenance)
 * backend contracts.
 */

export type CloneStatus =
  | "pending_approval"
  | "approved"
  | "declined"
  | "capturing"
  | "captured"
  | "analyzing"
  | "analyzed"
  | "failed"
  | "expired";

export type CloneTargetHosting = "internal" | "external";

export interface QueuePositionRef {
  /** 1-based position in the resource's waiting queue. */
  position: number;
  /** Resource identifier (e.g. "app-build", "web-capture", "model"). */
  resource: string;
  /** Human label matching Figma (e.g. "App builds", "Web capture", "Model work"). */
  resource_label: string;
}

export interface CloneSourceRef {
  /** Source hostname/site shown in "Cloned from <site>". */
  site: string;
  /** Full source URL when available. */
  url?: string | null;
  /** Provenance row id (`clone_...`). */
  clone_id?: string | null;
}

export interface CloneSpecCounts {
  screens: number;
  routes: number;
  endpoints: number;
  unknowns: number;
}

export interface CloneConfidenceCounts {
  observed: number;
  derived: number;
  inferred: number;
  unknown: number;
}

export interface CloneWorkflowStep {
  step: number;
  label: string;
  status: "done" | "active" | "waiting" | "pending" | "failed";
  queue_position?: QueuePositionRef | null;
}

export interface CaptureErrorInfo {
  kind: "refused_origin" | "failed";
  /** Refused origin: blocked URL/target. */
  blocked_target?: string | null;
  /** Refused origin: original source site. */
  source_site?: string | null;
  /** Failed capture: short headline suffix (e.g. "timed out after 5 min"). */
  reason?: string | null;
  /** Failed capture: target URL where capture failed. */
  target_url?: string | null;
  /** Human summary sentence. */
  detail?: string | null;
  /** Sandbox cleanup note (e.g. SIGTERM / slot released). */
  cleanup_note?: string | null;
  /** Raw technical error / stderr for expandable disclosure. */
  technical_details?: string | null;
}

export interface ProjectCloneSource {
  clone_id: string;
  status: CloneStatus | "spec_ready";
  status_label?: string | null;
  source_url: string;
  source_site: string;
  captured_at?: string | null;
  approved_by?: string | null;
  origin_lock?: string | null;
  allowed_origins?: string[];
  retention_days?: number;
  counts?: CloneSpecCounts | null;
  confidence?: CloneConfidenceCounts | null;
  active_step?: {
    number: number;
    total: number;
    title: string;
  } | null;
  queue_position?: QueuePositionRef | null;
  spec_href?: string | null;
  unknowns_href?: string | null;
  workflow_steps?: CloneWorkflowStep[];
  capture_error?: CaptureErrorInfo | null;
}

export interface CloneReviewScreen {
  id: string;
  title: string;
  route: string;
  parity_pct: number;
  note?: string | null;
  original_url?: string | null;
  original_label?: string | null;
  clone_label?: string | null;
  original_screenshot?: string | null;
  clone_screenshot?: string | null;
}

export interface CloneCopyWarning {
  id?: string;
  title: string;
  detail: string;
  file?: string | null;
  line?: number | null;
}

export type CloneLinkAction = "keep" | "replace" | "remove";

/** One link of the original an owner/admin decides on before the build. */
export interface CloneLinkQuestion {
  target: string;
  labels: string[];
  screens: string[];
  /** Goes to the original owner's own site. */
  owner_site: boolean;
  /** The target carried a secret, so it cannot be reproduced as is. */
  redacted: boolean;
}

export type CloneLinkStatus =
  | "matched"
  | "replaced"
  | "missing"
  | "dead"
  | "no_effect"
  | "unverified"
  | "no_target";

export interface CloneReviewLink {
  label: string;
  screen: string;
  original_target: string;
  clone_target?: string | null;
  status: CloneLinkStatus;
  detail?: string | null;
  approval?: {
    action: CloneLinkAction;
    approved_by: string;
    reason: string;
    approved_at?: string | null;
  } | null;
  /** True when nobody decided and the original target was kept. */
  kept_by_default?: boolean;
  /** The current choice, which the clone may not do yet (see `rebuild`). */
  decision?: CloneLinkDecision | null;
  /** Set while the last build predates `decision`: its rebuild is queued, or nothing has started one. */
  rebuild?: "queued" | "waiting" | null;
}

export interface CloneLinkDecision {
  action: CloneLinkAction;
  replacement?: string | null;
  approved_by: string;
  reason: string;
  approved_at?: string | null;
}

/** Answer of `POST /api/clones/[id]/link-decisions`. */
export interface CloneLinkSaveResult {
  link_overrides: (CloneLinkDecision & { target: string; approved_at: string; changed_at?: string | null })[];
  rebuilding: boolean;
}

export interface CloneReviewData {
  clone_id?: string | null;
  source_site: string;
  screens: CloneReviewScreen[];
  routes_implemented: number;
  routes_total: number;
  routes_note?: string | null;
  endpoints_implemented: number;
  endpoints_total: number;
  endpoints_note?: string | null;
  copy_warnings: CloneCopyWarning[];
  copied_js_css_chunks?: number;
  copied_images_fonts?: number;
  secrets_in_spec?: number;
  /** False when the comparison ran without the app's source, so nothing was checked. */
  copy_checked?: boolean;
  links?: CloneReviewLink[];
  /** Whether every link was clicked in a real browser. */
  links_clicked?: boolean;
  /** The viewer is an owner or admin. */
  can_change_links?: boolean;
}

export interface AppCloneRecord {
  id: string;
  project?: string | null;
  requester: string;
  source_urls: string[];
  allowed_origins: string[];
  permission_statement: string;
  confirmed_by?: string | null;
  confirmed_at?: string | null;
  login_method: "none" | "credentials" | "har_upload";
  target_app_slug?: string | null;
  target_hosting?: CloneTargetHosting | null;
  status: CloneStatus;
  error?: string | null;
  queue_position?: QueuePositionRef | null;
  created_at: string;
  updated_at: string;
}
