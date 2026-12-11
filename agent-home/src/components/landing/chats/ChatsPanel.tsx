"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { DEFAULT_PROFILE } from "@/components/chat/ProfilePicker";
import type { ProfileSummary } from "@/types";

import { chatHref, chatsApi } from "./chatsApi";
import { ArrowRightIcon, MessageIcon, XIcon } from "@/components/ui/icons";
import { USER_CHAT_SOURCE, isPinned, latestSession, matchesQuery, type LandingSession } from "./model";
import { NewChatButton, profileLabel } from "./NewChatButton";
import { PinSuggestionCard } from "./PinSuggestionCard";
import { SessionRow } from "./SessionRow";
import { MessageSearchSection, type MessageSearchFn, type MessageSearchHit } from "./MessageSearch";
import { SessionSearch } from "./SessionSearch";
import { useLandingChats } from "./useLandingChats";
import { useUndoToast } from "@/components/ui/UndoToast";
import { useT } from "@/i18n";
import { categorizeSession, isTriageSession } from "@/lib/chat/categorize";
import { DEFAULT_CHAT_CATEGORIES, useChatCategories } from "@/lib/chat/category-filter";
import { ChatCategoryFilter } from "./ChatCategoryFilter";

/** Recent rows shown before "All chats" takes over. */
export const RECENT_LIMIT = 30;

const ALL_CHATS_CLASS =
  "mt-auto inline-flex shrink-0 items-center justify-center gap-2 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-[13px] font-medium leading-[18px] text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]";

const allChatsLabel = (
  <>
    <MessageIcon size={16} />
    All chats
    <ArrowRightIcon size={14} className="text-[var(--color-muted)]" />
  </>
);

export interface ChatsPanelProps {
  /** Target profile for API reads/writes (undefined lets the session decide). */
  profile?: string;
  /** Display/selected profile name when `profile` is omitted for default-session parity. */
  selectedProfile?: string;
  /** Signed-in session profile (for NewChatButton session switching). */
  sessionProfile?: string;
  /** Hide NewChatButton's inline profile dropdown when an outer AgentPicker is shown. */
  hideNewChatPicker?: boolean;
  /** Enrolled profiles (skip to have the panel read `/api/chat/profiles`). */
  profiles?: ProfileSummary[];
  /** Highlights the conversation that is open, if any. */
  activeSessionId?: string | null;
  /** Server-rendered first page, so the list paints without a fetch. */
  initialSessions?: LandingSession[];
  /** Where "All chats" goes. */
  allChatsHref?: string;
  /** "All chats" calls this instead of following `allChatsHref` (a page that already is `/chat`). */
  onAllChats?: () => void;
  /** List every chat, not just the latest {@link RECENT_LIMIT}, and drop the "All chats" button. */
  showAll?: boolean;
  /** `page`: the full-page All chats view — controls on one row, chats as a grid of cards. */
  layout?: "list" | "page";
  fetchImpl?: typeof fetch;
  /** Show category checkboxes (All / Kanban / Scheduled / Triage / Others), remembered on this device. */
  categoryFilter?: boolean;
  /** Also search inside every conversation's messages (needs `onOpenMessageHit`). */
  messageSearch?: MessageSearchFn;
  /** Opens the chat a message hit belongs to. */
  onOpenMessageHit?: (hit: MessageSearchHit) => void;
  /** Open a row's chat in place (the landing page) instead of on `/chat`. */
  onOpenChat?: (session: LandingSession) => void;
  /** A row was renamed (the new title, trimmed; empty when cleared). */
  onRenamed?: (session: LandingSession, title: string) => void;
  /** List (and search) only the chats the user started by typing in Aquarium. */
  userChatsOnly?: boolean;
  /** With no chat open, mark the latest chat as the one to continue. */
  highlightLatest?: boolean;
}

function SectionHeader({ label, count }: { label: string; count?: number }) {
  return (
    <h3 className="flex items-center gap-2 px-3 py-1 text-[11px] font-semibold uppercase leading-[14px] tracking-wide text-[var(--color-muted)]">
      {label}
      {count ? <span>{count}</span> : null}
    </h3>
  );
}

function SkeletonRows() {
  return (
    <ul aria-hidden="true" className="flex flex-col gap-1">
      {[0, 1, 2, 3].map((i) => (
        <li key={i} className="flex flex-col gap-1.5 px-3 py-2">
          <span className="h-3.5 w-3/4 rounded-[var(--radius-sm)] bg-[var(--color-surface-2)] motion-safe:animate-pulse" />
          <span className="h-3 w-1/3 rounded-[var(--radius-sm)] bg-[var(--color-surface-2)] motion-safe:animate-pulse" />
        </li>
      ))}
    </ul>
  );
}

function EmptyState() {
  return (
    <div
      data-component="ChatsEmpty"
      className="flex flex-col items-center gap-2 px-4 py-6 text-center"
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src="/brand/illustrations/empty-sessions@2x.png"
        alt=""
        width={160}
        height={120}
        className="h-auto w-40"
      />
      <p className="text-[13px] font-medium text-[var(--color-fg)]">No chats yet</p>
      <p className="text-xs text-[var(--color-muted)]">
        Start one with New chat — it will show up here.
      </p>
    </div>
  );
}

/**
 * The chats list shared by the desktop sidebar and the mobile drawer
 * (Figma `sessions-sidebar` in 5:2, `chats-drawer` in 6:195).
 */
export function ChatsPanel({
  profile,
  selectedProfile,
  sessionProfile,
  hideNewChatPicker = false,
  profiles: givenProfiles,
  activeSessionId = null,
  initialSessions,
  allChatsHref = "/chats",
  onAllChats,
  showAll = false,
  layout = "list",
  fetchImpl = fetch,
  searchShortcut = false,
  onNavigate,
  searchId,
  categoryFilter = false,
  messageSearch,
  onOpenMessageHit,
  onOpenChat,
  onRenamed,
  userChatsOnly = false,
  highlightLatest = false,
}: ChatsPanelProps & {
  searchShortcut?: boolean | "hint";
  onNavigate?: () => void;
  searchId?: string;
}) {
  const chats = useLandingChats({
    profile,
    initialSessions,
    fetchImpl,
    userChatsOnly,
    complete: categoryFilter,
  });
  const { hiddenIds } = chats;
  const searchMessages = useMemo<MessageSearchFn | undefined>(
    () =>
      messageSearch && userChatsOnly
        ? async (q, signal) =>
            (await messageSearch(q, signal)).filter(
              (h) => (h.source ?? USER_CHAT_SOURCE) === USER_CHAT_SOURCE && !hiddenIds.has(h.session_id),
            )
        : messageSearch,
    [messageSearch, userChatsOnly, hiddenIds],
  );
  const [query, setQuery] = useState("");
  const [fetchedProfiles, setFetchedProfiles] = useState<ProfileSummary[]>([]);
  const profiles = givenProfiles ?? fetchedProfiles;

  useEffect(() => {
    if (givenProfiles) return;
    let cancelled = false;
    void chatsApi.profiles(fetchImpl).then((p) => {
      if (!cancelled && p) setFetchedProfiles(p);
    });
    return () => {
      cancelled = true;
    };
  }, [givenProfiles, fetchImpl]);

  const effectiveProfile = selectedProfile ?? profile ?? DEFAULT_PROFILE;
  const label = profileLabel(effectiveProfile, profiles);
  const searching = query.trim().length > 0;
  const results = useMemo(
    () => (searching ? [...chats.pinned, ...chats.recent].filter((s) => matchesQuery(s, query)) : []),
    [searching, chats.pinned, chats.recent, query],
  );
  const t = useT("chatPage");
  const [categories, setCategories] = useChatCategories();
  const ticked = new Set(categories);
  // Kanban, Scheduled and Triage chats are started by the agent: they start
  // unticked, and triage turns never show in a list without the category filter.
  const inCategory = (s: LandingSession) =>
    categoryFilter ? ticked.has(categorizeSession(s)) : !isTriageSession(s);
  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = { all: 0 };
    if (!categoryFilter) return counts;
    for (const s of [...chats.pinned, ...chats.recent]) {
      const c = categorizeSession(s);
      counts.all += 1;
      counts[c] = (counts[c] ?? 0) + 1;
    }
    return counts;
  }, [categoryFilter, chats.pinned, chats.recent]);
  const { show: showUndo, toast } = useUndoToast();
  const { togglePin } = chats;
  const onTogglePin = async (s: LandingSession) => {
    const wasPinned = isPinned(s);
    if (!(await togglePin(s))) return;
    showUndo(t(wasPinned ? "unpinnedToast" : "pinnedToast"), () =>
      togglePin({ ...s, pinned_at: wasPinned ? null : Date.now() / 1000 }),
    );
  };
  const { setArchived } = chats;
  const onArchive = async (s: LandingSession) => {
    if (!(await setArchived(s, true))) return;
    showUndo(t("archivedToast"), () => setArchived({ ...s, archived: true }, false));
  };
  const pinned = chats.pinned.filter(inCategory);
  const recentInCategory = chats.recent.filter(inCategory);
  const recent = showAll ? recentInCategory : recentInCategory.slice(0, RECENT_LIMIT);
  const empty = !chats.loading && chats.sessions.filter((s) => !s.archived).length === 0;
  const resumeId =
    highlightLatest &&
    !activeSessionId &&
    !searching &&
    (!categoryFilter || DEFAULT_CHAT_CATEGORIES.every((c) => ticked.has(c)))
      ? latestSession([...pinned, ...recent])?.id ?? null
      : null;

  const page = layout === "page";
  const listClass = page
    ? "grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3 [&>li]:border [&>li]:border-[var(--color-border)] [&>li]:bg-[var(--color-surface)]"
    : "flex flex-col";

  const row = (s: LandingSession) => (
    <SessionRow
      key={s.id}
      session={s}
      href={chatHref(s.id, s.profile ?? profile)}
      profileLabel={label}
      active={s.id === activeSessionId}
      resume={s.id === resumeId}
      canPin={chats.canPin}
      busy={chats.busyIds.has(s.id)}
      onTogglePin={(s) => void onTogglePin(s)}
      onRename={async (session, title) => {
        const ok = await chats.rename(session, title);
        if (ok) onRenamed?.(session, title.trim());
        return ok;
      }}
      onArchive={(s) => void onArchive(s)}
      onNavigate={onNavigate}
      onOpen={onOpenChat}
    />
  );

  return (
    <div data-component="ChatsPanel" data-layout={layout} className={`flex min-h-0 flex-1 flex-col ${page ? "gap-3" : "gap-2"}`}>
      <div className={page ? "grid gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,16rem)]" : "contents"}>
        <div className={page ? "sm:order-2" : "contents"}>
          <NewChatButton
            currentProfile={selectedProfile ?? profile ?? DEFAULT_PROFILE}
            sessionProfile={sessionProfile}
            profiles={profiles}
            hidePicker={hideNewChatPicker}
            onStarted={onNavigate}
            fetchImpl={fetchImpl}
          />
        </div>
        <SessionSearch value={query} onChange={setQuery} shortcut={searchShortcut} id={searchId} />
      </div>

      {categoryFilter && !searching ? (
        <ChatCategoryFilter
          selected={categories}
          counts={categoryCounts}
          onChange={setCategories}
          showSavedNote={page}
        />
      ) : null}

      {chats.error ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-xs text-[var(--color-danger)]"
        >
          <span className="min-w-0 flex-1">{chats.error}</span>
          <button type="button" onClick={chats.clearError} aria-label="Dismiss error">
            <XIcon size={12} />
          </button>
        </div>
      ) : null}

      {!searching ? (
        <PinSuggestionCard
          suggestions={chats.suggestions}
          busy={chats.busyIds.has("suggestions")}
          onAccept={(ids) => void chats.acceptSuggestions(ids)}
          onDismiss={(ids) => void chats.dismissSuggestions(ids)}
        />
      ) : null}

      <nav aria-label="Chats" className="-mx-1 flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto px-1">
        {chats.loading ? (
          <SkeletonRows />
        ) : chats.failed ? (
          <p className="px-3 py-2 text-xs text-[var(--color-muted)]">
            Chats couldn't be loaded.{" "}
            <button type="button" onClick={() => void chats.refresh()} className="underline">
              Try again
            </button>
          </p>
        ) : empty ? (
          <EmptyState />
        ) : searching ? (
          <>
            <SectionHeader label="Results" count={results.length} />
            {results.length ? (
              <ul className={listClass}>{results.map(row)}</ul>
            ) : (
              <p className="px-3 py-2 text-xs text-[var(--color-muted)]">No chats match “{query.trim()}”.</p>
            )}
            {searchMessages && onOpenMessageHit ? (
              <MessageSearchSection
                query={query}
                search={searchMessages}
                onOpen={onOpenMessageHit}
                onNavigate={onNavigate}
              />
            ) : null}
          </>
        ) : (
          <>
            {pinned.length ? (
              <section aria-label="Pinned chats" className="flex flex-col">
                <SectionHeader label="Pinned" count={pinned.length} />
                <ul className={listClass}>{pinned.map(row)}</ul>
              </section>
            ) : null}
            {recent.length ? (
              <section aria-label="Recent chats" className="flex flex-col">
                <SectionHeader label="Recent" />
                <ul className={listClass}>{recent.map(row)}</ul>
              </section>
            ) : null}
            {categoryFilter && !pinned.length && !recent.length ? (
              <p className="px-3 py-2 text-xs text-[var(--color-muted)]">
                {t(categories.length ? "categoryEmpty" : "categoryNone")}
              </p>
            ) : null}
          </>
        )}
      </nav>

      {showAll ? null : onAllChats ? (
        <button type="button" onClick={onAllChats} data-component="AllChatsButton" className={ALL_CHATS_CLASS}>
          {allChatsLabel}
        </button>
      ) : (
        <Link href={allChatsHref} onClick={onNavigate} data-component="AllChatsButton" className={ALL_CHATS_CLASS}>
          {allChatsLabel}
        </Link>
      )}
      {toast}
    </div>
  );
}
