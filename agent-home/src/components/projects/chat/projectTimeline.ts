import type {
  ChatMessage,
  ProfileSummary,
  ProjectChatProposal,
  ProjectChatTimeline,
  ProjectChatTurn,
} from "@/types";

/** Pages loaded above the newest one, oldest first. */
export interface OlderTurns {
  messages: ProjectChatTurn[];
  proposals: ProjectChatProposal[];
  hasMore: boolean;
}

/** The newest page (re-read by polls) plus the older pages scrolled back to. */
export interface PagedTimeline {
  live: ProjectChatTimeline;
  older: OlderTurns;
}

const NO_OLDER: OlderTurns = { messages: [], proposals: [], hasMore: false };

function mergeProposals(
  a: ProjectChatProposal[],
  b: ProjectChatProposal[],
): ProjectChatProposal[] {
  const byRev = new Map<number, ProjectChatProposal>();
  for (const p of [...a, ...b]) byRev.set(p.rev, p);
  return [...byRev.values()].sort((x, y) => x.rev - y.rev);
}

/** Older pages' proposals as *live* says they are now: discarded ones go. */
function current(
  proposals: ProjectChatProposal[],
  live: ProjectChatTimeline,
): ProjectChatProposal[] {
  if (!live.playbook_revs) return proposals;
  const active = new Map(live.playbook_revs.map((r) => [r.rev, r.active]));
  return proposals
    .filter((p) => active.has(p.rev))
    .map((p) => (active.get(p.rev) === p.active ? p : { ...p, active: Boolean(active.get(p.rev)) }));
}

/**
 * A new newest page replaces the live one. Turns that fell out of it (new
 * turns pushed them out) join the older pages, so nothing shown disappears.
 */
export function takeLatest(prev: PagedTimeline | null, next: ProjectChatTimeline): PagedTimeline {
  if (!prev) return { live: next, older: NO_OLDER };
  const start = next.messages[0]?.timestamp ?? Number.POSITIVE_INFINITY;
  const messages = [...prev.older.messages, ...prev.live.messages].filter(
    (m) => m.timestamp < start,
  );
  if (!messages.length) return { live: next, older: NO_OLDER };
  const proposals = current(
    mergeProposals(prev.older.proposals, prev.live.proposals).filter(
      (p) => (p.created_at ?? Number.POSITIVE_INFINITY) < start,
    ),
    next,
  );
  const hasMore = prev.older.messages.length ? prev.older.hasMore : prev.live.truncated;
  return { live: next, older: { messages, proposals, hasMore } };
}

/** An older page (read with `before` = the oldest shown stamp) goes on top. */
export function prependOlder(prev: PagedTimeline, page: ProjectChatTimeline): PagedTimeline {
  const oldest = oldestStamp(prev) ?? Number.POSITIVE_INFINITY;
  const messages = page.messages.filter((m) => m.timestamp < oldest);
  return {
    live: prev.live,
    older: {
      messages: [...messages, ...prev.older.messages],
      proposals: mergeProposals(page.proposals, prev.older.proposals),
      hasMore: page.truncated,
    },
  };
}

/** The stamp to page back from, or null with nothing shown. */
export function oldestStamp(p: PagedTimeline): number | null {
  return p.older.messages[0]?.timestamp ?? p.live.messages[0]?.timestamp ?? null;
}

/** Every loaded page as one timeline; `truncated` = older turns remain. */
export function pagedView(p: PagedTimeline): ProjectChatTimeline {
  if (!p.older.messages.length) return p.live;
  return {
    ...p.live,
    messages: [...p.older.messages, ...p.live.messages],
    truncated: p.older.hasMore,
    // The live page's copy of a proposal is the current one.
    proposals: mergeProposals(p.older.proposals, p.live.proposals),
  };
}

/** The merged timeline as chat rows, each carrying its profile. */
export function timelineMessages(timeline: ProjectChatTimeline | null): ChatMessage[] {
  if (!timeline) return [];
  return timeline.messages.map((m) => {
    const row: ChatMessage = {
      role: m.role,
      content: m.content,
      timestamp: m.timestamp,
    };
    if (m.profile) row.profile = m.profile;
    if (typeof m.id === "number") row.id = m.id;
    else if (m.id != null) row.clientKey = String(m.id);
    if (m.person) row.person = m.person;
    if (m.person_name) row.personName = m.person_name;
    if (m.member_only) row.memberOnly = true;
    if (m.private) row.privateHistory = true;
    if (m.catch_up) row.catchUp = m.catch_up;
    if (m.seeded) row.seeded = true;
    if (m.seed) {
      // Drawn as the seed note, not as a bubble.
      row.seedNote = m.seed;
      row.content = "";
    }
    if (m.sent_while_working) row.sentWhileWorking = true;
    return row;
  });
}

/** The conversation `profile` keeps in this project, if it has one yet. */
export function sessionFor(
  timeline: ProjectChatTimeline | null,
  profile: string,
): string | null {
  return timeline?.sessions.find((s) => s.profile === profile)?.session_id ?? null;
}

/** A stored turn of the caller's own `profile` conversation. */
export function isOwnTurn(m: ChatMessage, profile: string, me?: string): boolean {
  if (m.memberOnly || m.privateHistory || m.profile !== profile) return false;
  return !me || !m.person || m.person === me;
}

/**
 * Everything in the group chat after the caller's `profile` conversation's
 * own last turn: other members' messages and other conversations' replies
 * (mirrors `missed_turns` in the API). Live rows (no profile yet) are the
 * turn being sent, never missed.
 */
export function missedCount(messages: ChatMessage[], profile: string, me?: string): number {
  let last = -1;
  messages.forEach((m, i) => {
    if (isOwnTurn(m, profile, me)) last = i;
  });
  return messages
    .slice(last + 1)
    .filter((m) => (m.profile || m.memberOnly) && !m.privateHistory && !isOwnTurn(m, profile, me))
    .length;
}

function seconds(ts: ChatMessage["timestamp"]): number | null {
  if (typeof ts === "number") return ts;
  if (typeof ts === "string") {
    const n = Number(ts);
    if (Number.isFinite(n)) return n;
    const d = Date.parse(ts);
    return Number.isFinite(d) ? d / 1000 : null;
  }
  return null;
}

/**
 * Where each proposal card goes: after the last message saved at or before
 * the revision (proposals are saved by a turn, so they land under its reply).
 * Keyed by message index; a proposal older than every message goes first (-1).
 */
export function placeProposals(
  messages: ChatMessage[],
  proposals: ProjectChatProposal[],
): Map<number, ProjectChatProposal[]> {
  const out = new Map<number, ProjectChatProposal[]>();
  const stamps = messages.map((m) => seconds(m.timestamp));
  for (const p of proposals) {
    const at = p.created_at ?? Number.POSITIVE_INFINITY;
    let idx = -1;
    stamps.forEach((s, i) => {
      // Rows without a stamp (the live turn) follow the last stamped row.
      if (s === null ? idx === i - 1 : Math.floor(s) <= at) idx = i;
    });
    out.set(idx, [...(out.get(idx) ?? []), p]);
  }
  return out;
}

/**
 * Who the picker offers: the caller's profiles that are on the project, or
 * every profile they may use when none is (a fresh project).
 */
export function pickerProfiles(
  enrolled: ProfileSummary[],
  projectProfiles: string[],
  current: string,
): ProfileSummary[] {
  const on = enrolled.filter((p) => projectProfiles.includes(p.name));
  const list = on.length ? on : enrolled;
  if (!list.some((p) => p.name === current)) {
    return [...list, { name: current, is_default: false, description: "" }];
  }
  return list;
}
