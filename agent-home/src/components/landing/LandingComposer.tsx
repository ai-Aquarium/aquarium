"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Composer, type ComposerDraft } from "@/components/chat/Composer";
import { setHandOffAttachments } from "@/lib/chat/pending-attachments";
import { useAction } from "@/lib/use-action";
import { agentDisplayName, agentDisplayNameFor } from "@/lib/profiles/display-name";
import type { ChatAttachment, ProfileSummary } from "@/types";

import { chatHref } from "./chats/chatsApi";
import { displayTitle, lastUpdated, type LandingSession } from "./chats/model";
import { useResumeChat } from "./chats/useResumeChat";
import { chatHandOffUrl, greetingFor } from "./startChat";

export const LANDING_SUGGESTIONS = [
  "What did my agents get done today?",
  "What needs my attention?",
  "Plan a new project with me",
  "Pick up where I left off",
] as const;

/**
 * The centre of the landing page (Figma `composer` 4:36): greeting, the
 * shared chat box and suggestion chips. Sending starts a new chat in the chosen
 * profile and opens it on the chat page with the message already sent,
 * together with any files attached here (Figma "Inner — Landing upload
 * files", 115:487).
 */
export function LandingComposer({
  profiles,
  currentProfile,
  needsYouCount = 0,
  name,
  onOpenChat,
  storageEnabled = false,
}: {
  profiles: ProfileSummary[];
  currentProfile: string;
  needsYouCount?: number;
  name?: string | null;
  /** Open the "Continue" chat in place (the landing page); without it the
   * chip navigates to the chat page. */
  onOpenChat?: (session: LandingSession) => void;
  /** File storage is set up on this box (else there is no attach button). */
  storageEnabled?: boolean;
}) {
  const router = useRouter();
  const [draft, setDraft] = useState<ComposerDraft | undefined>(undefined);
  const [profile, setProfile] = useState(currentProfile);
  // Stays true after a successful hand-off so the button keeps its busy look
  // until the chat page replaces this one.
  const [leaving, setLeaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Server and browser clocks can differ by an hour boundary; the h1
  // tolerates that mismatch rather than flashing a placeholder.
  const greeting = greetingFor(new Date().getHours());

  const start = useAction(async (message: string, target: string, attachments: ChatAttachment[]) => {
    setError(null);
    try {
      if (target !== currentProfile) {
        // A profile is a whole HERMES_HOME: switch the session first so the
        // chat page, its history and the reply all belong to it.
        const res = await fetch("/api/session/profile", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ profile: target }),
        });
        if (!res.ok) throw new Error(`Couldn't switch to ${target}.`);
      }
      setLeaving(true);
      // After the switch: the files are the caller's own, in any profile.
      setHandOffAttachments(message, attachments);
      router.push(chatHandOffUrl(message));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't start the chat.");
    }
  });
  const pending = start.pending || leaving;

  const hello = name ? `${greeting}, ${name}` : greeting;
  const subline =
    needsYouCount > 0
      ? `${needsYouCount} ${needsYouCount === 1 ? "thing needs" : "things need"} you`
      : "What should we work on?";
  const resume = useResumeChat(currentProfile);
  return (
    <section data-component="LandingComposer" className="flex w-full max-w-2xl flex-1 flex-col items-center gap-6 lg:flex-none">
      <div className="order-1 mt-auto text-center lg:mt-0">
        <h1 suppressHydrationWarning className="text-2xl font-semibold tracking-tight lg:text-3xl">{hello}</h1>
        <p
          data-testid="landing-subline"
          className={`mt-1 text-sm ${needsYouCount > 0 ? "text-[var(--color-warn-text)]" : "text-[var(--color-muted)]"}`}
        >
          {subline}
        </p>
        {resume ? (
          <ContinueChip
            session={resume}
            onOpen={
              onOpenChat
                ? () => onOpenChat(resume)
                : () => router.push(chatHref(resume.id, resume.profile ?? currentProfile))
            }
          />
        ) : null}
      </div>

      <div className="sticky bottom-0 order-3 w-full lg:static lg:order-2">
        <Composer
          sending={false}
          storageEnabled={storageEnabled}
          sessionId={null}
          draft={draft}
          onSend={(message, attachments) => start.run(message, profile, attachments)}
          placeholder="Ask anything, or describe a task…"
          sendLabel="Start chat"
          busySendLabel="Starting chat…"
          requireText
          clearOnSend={false}
          locked={pending}
          minimizable={false}
          launcherClearance={false}
          actions={
            profiles.length > 1 ? (
              <label className="flex min-w-0 items-center gap-2 text-xs text-[var(--color-muted)]">
                <span className="shrink-0">Profile</span>
                <select
                  aria-label="Profile for the new chat"
                  value={profile}
                  disabled={pending}
                  onChange={(e) => setProfile(e.target.value)}
                  className="min-w-0 rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-1 text-xs text-[var(--color-text)]"
                >
                  {profiles.map((p) => (
                    <option key={p.name} value={p.name}>
                      {agentDisplayName(p)}
                      {p.is_default ? " (default)" : ""}
                    </option>
                  ))}
                </select>
                {profile !== currentProfile ? (
                  <span className="truncate text-[var(--color-accent)]">
                    Starting in {agentDisplayNameFor(profile, profiles)}
                  </span>
                ) : null}
              </label>
            ) : null
          }
        />
      </div>
      {error ? (
        <p role="alert" className="order-4 text-sm lg:order-3 text-[var(--color-danger)]">
          {error}
        </p>
      ) : null}

      <ul aria-label="Suggestions" className="order-2 mb-auto flex flex-wrap justify-center gap-2 lg:order-4 lg:mb-0">
        {LANDING_SUGGESTIONS.map((s, i) => (
          <li key={s} className={i >= 2 ? "hidden lg:list-item" : undefined}>
            <button
              type="button"
              onClick={() => setDraft((cur) => ({ text: s, seq: (cur?.seq ?? 0) + 1 }))}
              className="rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-1.5 text-sm text-[var(--color-muted)] hover:border-[var(--color-accent)] hover:text-[var(--color-text)]"
            >
              {s}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * One-tap way back into the last chat, under the greeting: the Continue
 * pill the sidebar's resume row wears, plus the chat's title and when it
 * was last touched.
 */
function ContinueChip({ session, onOpen }: { session: LandingSession; onOpen: () => void }) {
  const { text, untitled } = displayTitle(session);
  const updated = lastUpdated(session);
  return (
    <button
      type="button"
      data-component="ContinueChip"
      onClick={onOpen}
      title={updated ? `Last updated ${updated.full}` : undefined}
      className="mt-3 inline-flex max-w-full items-center gap-2 rounded-full border border-[var(--color-accent)] bg-[var(--color-surface)] py-1.5 pl-1.5 pr-3 text-sm shadow-sm hover:bg-[var(--color-surface-2)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent)]"
    >
      <span
        data-slot="continue-badge"
        className="shrink-0 rounded-full bg-[var(--color-accent)] px-1.5 text-[10px] font-semibold leading-4 text-[var(--color-accent-fg)]"
      >
        Continue
      </span>
      <span
        data-slot="continue-title"
        className={`min-w-0 truncate ${untitled ? "italic text-[var(--color-muted)]" : "font-medium text-[var(--color-fg)]"}`}
      >
        {text}
      </span>
      {updated ? (
        <span data-slot="continue-updated" className="shrink-0 text-xs tabular-nums text-[var(--color-muted)]">
          {updated.label}
        </span>
      ) : null}
    </button>
  );
}
