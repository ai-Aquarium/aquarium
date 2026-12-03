import { ChatHeaderActions } from "@/components/chat/ChatHeaderActions";
import { ChatPane } from "@/components/chat/ChatPane";
import { SwitchOnArrival } from "@/components/SwitchOnArrival";
import { MobileShell } from "@/components/MobileShell";
import { ErrorState } from "@/components/ui/ErrorState";
import { apiClientForRequest, requirePrincipal } from "@/lib/auth/principal";
import { readSession } from "@/lib/auth/session";
import { isTriageSession } from "@/lib/chat/categorize";
import { CHAT_PAGE_SIZE } from "@/lib/chat/transcript";
import { storageConfigured } from "@/lib/env";
import type { ChatMessage, SessionSummary } from "@/types";

// Reads the live principal (cookie) + the C2-scoped conversation list per
// request — never at build time.
export const dynamic = "force-dynamic";

/**
 * FG-20 Wave C1 — the one-brain chat tab. BFF: the server resolves the
 * principal and loads the principal's conversations (every source,
 * including cron — see `categorizeSession`/`SessionTabs`, which groups
 * them inline instead of hiding them, and the most recent one's
 * transcript) from the Python API, then hands them to the interactive
 * {@link ChatPane}. Sending routes back through `/api/chat/*` to the
 * principal-scoped `POST /api/sessions/{id}/chat` endpoint.
 */
export default async function Page({
  searchParams,
}: {
  searchParams: Promise<{
    session?: string;
    profile?: string;
    draft?: string;
    new?: string;
    autosend?: string;
    find?: string;
    source?: string;
  }>;
}) {
  await requirePrincipal();
  // `?session=<id>` is where a memory's citation link lands. The chat
  // addresses the session's profile (FG-28) — a whole HERMES_HOME, so it is
  // the brain that answers *and* the conversations shown. A `?profile=<name>`
  // link (an old bookmark, a shared URL) switches the session first, so the
  // header, the chat and every later page agree on one profile.
  // `?draft=<text>` pre-fills the composer (a project's "ask the agent to
  // draft a plan" door) — nothing is sent until the user presses send.
  const {
    session: requested,
    profile: requestedProfile,
    draft,
    new: startNew,
    autosend,
    find,
    source,
  } = await searchParams;
  // `?new=1` opens a fresh conversation (the landing composer's hand-off);
  // `&autosend=1` sends `draft` as its first turn.
  const freshChat = startNew === "1";
  const profile = (await readSession())?.profile ?? "default";
  const wanted = (requestedProfile ?? "").trim();
  if (wanted && wanted !== profile) {
    return (
      <MobileShell title="Chat">
        <SwitchOnArrival profile={wanted} current={profile} />
      </MobileShell>
    );
  }

  let sessions: SessionSummary[] = [];
  let sessionId: string | null = null;
  let messages: ChatMessage[] = [];
  let hasOlder = false;
  let error: string | null = null;
  try {
    const client = await apiClientForRequest({ profile });
    // Every conversation: the strip groups them into categories, and a
    // recent-first page cap would empty the older end of each category.
    const list = await client.allSessions({ order: "recent", excludeSources: "project_chat" });
    sessions = list.sessions;
    if (freshChat) {
      sessionId = null;
    } else if (requested && sessions.some((s) => s.id === requested)) {
      sessionId = requested;
    } else {
      // The newest real chat — a triage-agent turn is never opened on its own.
      sessionId = sessions.find((s) => !isTriageSession(s))?.id ?? null;
    }
    if (sessionId) {
      // The newest page only; older pages load as the user scrolls up.
      const transcript = await client.sessionMessages(sessionId, {
        visible: true,
        limit: CHAT_PAGE_SIZE,
      });
      messages = transcript.messages;
      hasOlder = transcript.has_more === true;
    }
  } catch (err) {
    error = err instanceof Error ? err.message : "Failed to load conversations";
  }

  const active = sessionId ? sessions.find((s) => s.id === sessionId) : undefined;
  const activeTitle = active?.title?.trim() || (sessionId ? "Chat" : "New chat");

  return (
    <MobileShell
      title={activeTitle}
      wide
      fill
      chatChrome
      actions={error ? null : <ChatHeaderActions />}
    >
      {error ? (
        <div data-component="ChatError" className="mx-auto w-full max-w-lg">
          <ErrorState kind="error" details={error} />
        </div>
      ) : (
        <ChatPane
          key={sessionId ?? "new"}
          initialSessions={sessions}
          initialSessionId={sessionId}
          initialMessages={messages}
          initialHasOlder={hasOlder}
          storageEnabled={storageConfigured()}
          profile={profile}
          initialDraft={(draft ?? "").trim() || undefined}
          autoSend={freshChat && autosend === "1"}
          initialHighlight={sessionId && find?.trim() ? find.trim() : undefined}
          initialDataSourceId={source?.trim() || undefined}
        />
      )}
    </MobileShell>
  );
}
