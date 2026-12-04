"use client";

import {
  Fragment,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { SecretRequestPrompt } from "@/components/chat/SecretRequestPrompt";
import { ApprovalCard } from "@/components/chat/thread/ApprovalCard";
import { Composer, type ComposerDraft } from "@/components/chat/Composer";
import { LiveActivity } from "@/components/chat/LiveActivity";
import { MessageBubble } from "@/components/chat/MessageBubble";
import { StatusIndicator } from "@/components/chat/StatusIndicator";
import { RefBadge } from "@/components/refs/RefBadge";
import type { ChatMessage } from "@/types";
import { PromptNavigator } from "@/components/chat/PromptNavigator";
import { chatTranscriptText, copyText } from "@/lib/chat/copy-chat";
import {
  assistantIsEmpty,
  type ChatConversation,
} from "@/components/chat/useChatConversation";

/** Paging back through a long transcript (the project chat's timeline). */
export interface OlderHistory {
  hasMore: boolean;
  loading: boolean;
  /** The last page failed: wait for a click instead of retrying on scroll. */
  failed?: boolean;
  onLoad: () => void;
  labels: { load: string; loading: string; failed: string };
}

/** Older pages start loading this far before the top edge comes into view. */
const OLDER_ROOT_MARGIN = "600px 0px 0px 0px";

/**
 * The open conversation's transcript, live activity, approval card, error
 * line and composer, driven by {@link useChatConversation}. Used by the chat
 * page and the landing page's inline chat.
 */
export function ChatConversationView({
  conv,
  storageEnabled,
  composerInitialText,
  composerDraft,
  composerLauncherClearance = true,
  sessionRef,
  compactOnPhone = false,
  aboveComposer,
  renderAround,
  emptyState,
  onComposerTextChange,
  readOnly,
  isFromOther,
  older,
}: {
  /** Older turns load as the top of the transcript comes near. */
  older?: OlderHistory;
  /** A group chat's other people's messages (shown on the left). */
  isFromOther?: (message: ChatMessage) => boolean;
  /** Shown instead of the composer: the reader may not post here. */
  readOnly?: ReactNode;
  /** The composer's text changed. */
  onComposerTextChange?: (text: string) => void;
  /** Rows shown before / after a message (the project chat's labels and cards). */
  renderAround?: (
    message: ChatMessage,
    index: number,
  ) => { before?: ReactNode; after?: ReactNode } | null;
  /** Replaces the default empty-transcript copy. */
  emptyState?: ReactNode;
  /** Shown right above the composer (the chat page's "Ask about" picker). */
  aboveComposer?: ReactNode;
  conv: ChatConversation;
  storageEnabled: boolean;
  composerInitialText?: string;
  /** Text put into the composer later (a new `seq` replaces the field). */
  composerDraft?: ComposerDraft;
  composerLauncherClearance?: boolean;
  /**
   * The chat page's phone layout: no ref/copy row (Copy is in the title-bar
   * menu, the ref in Details), a taller composer, and no left reserve for the
   * floating launcher, which phones hide there.
   */
  compactOnPhone?: boolean;
  /** The open chat's short ref (`C1024`), shown above the transcript. */
  sessionRef?: string | null;
}) {
  const {
    sessionId,
    messages,
    loadingThread,
    error,
    now,
    liveActivity,
    selKey,
    selBusy,
    selApproval,
    selSecretRequest,
    selDecision,
    selTurn,
    selRunningTool,
    selActivity,
    resolvingApproval,
    threadRef,
    highlightTerm,
  } = conv;
  const live = liveActivity[selKey];

  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const autoOlder = Boolean(older?.hasMore && !older.loading && !older.failed && !selBusy);
  const loadOlder = older?.onLoad;
  // Re-created after each page, so a sentinel still in range keeps paging.
  useEffect(() => {
    const root = threadRef.current;
    const target = sentinelRef.current;
    if (!autoOlder || !loadOlder || !root || !target || typeof IntersectionObserver === "undefined") {
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) loadOlder();
      },
      { root, rootMargin: OLDER_ROOT_MARGIN },
    );
    io.observe(target);
    return () => io.disconnect();
  }, [autoOlder, loadOlder, threadRef, messages.length]);

  // A page added on top keeps the rows on screen where they were.
  const first = messages[0];
  const firstKey = first ? String(first.id ?? first.clientKey ?? first.timestamp) : null;
  const anchor = useRef<{ key: string | null; height: number }>({ key: null, height: 0 });
  const paged = older !== undefined;
  useLayoutEffect(() => {
    const el = threadRef.current;
    if (!el || !paged) return;
    const prev = anchor.current;
    if (prev.key !== null && firstKey !== prev.key && el.scrollHeight > prev.height) {
      el.scrollTop += el.scrollHeight - prev.height;
    }
    anchor.current = { key: firstKey, height: el.scrollHeight };
  });
  useEffect(() => {
    const el = threadRef.current;
    if (!el || !paged) return;
    const onScroll = () => {
      anchor.current = { ...anchor.current, height: el.scrollHeight };
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [paged, threadRef]);

  const canCopy =
    messages.length > 0 || (live?.tools.length ?? 0) > 0 || (live?.reasoning ?? "") !== "";

  return (
    <>
      {canCopy || sessionRef || older?.hasMore ? (
        <div className="mb-1 flex items-center justify-end gap-2">
          <PromptNavigator scrollRef={threadRef} older={older} inline />
          <RefBadge value={sessionRef} className={`lg:!min-h-0${compactOnPhone ? " max-lg:hidden" : ""}`} />
          {canCopy ? (
            <span className={compactOnPhone ? "max-lg:hidden" : undefined}>
              <CopyChatButton
                getText={() =>
                  chatTranscriptText(
                    messages,
                    live ? { tools: live.tools, reasoning: live.reasoning } : null,
                  )
                }
              />
            </span>
          ) : null}
        </div>
      ) : null}
      <div
        ref={threadRef}
        className="min-h-0 flex-1 space-y-3 overflow-y-auto rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3"
      >
        {older?.hasMore && messages.length > 0 && !loadingThread ? (
          <div data-component="LoadEarlier" className="flex flex-col items-center gap-1">
            <div ref={sentinelRef} aria-hidden="true" className="h-px w-full" />
            {older.loading ? (
              <span role="status" className="flex items-center gap-2 text-xs text-[var(--color-muted)]">
                <span
                  aria-hidden="true"
                  className="h-4 w-4 animate-spin rounded-full border-2 border-[var(--color-border)] border-t-[var(--color-accent)]"
                />
                <span className="sr-only">{older.labels.loading}</span>
              </span>
            ) : (
              <button
                type="button"
                onClick={older.onLoad}
                data-appmcp-hint={older.labels.load}
                className="rounded-full px-3 py-1 text-xs text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)]"
              >
                {older.failed ? older.labels.failed : older.labels.load}
              </button>
            )}
          </div>
        ) : null}
        {loadingThread ? (
          <p className="py-8 text-center text-sm text-[var(--color-muted)]">
            Loading conversation…
          </p>
        ) : messages.length === 0 && emptyState ? (
          emptyState
        ) : messages.length === 0 ? (
          <p className="py-8 text-center text-sm text-[var(--color-muted)]">
            {sessionId
              ? "No messages yet — say hello."
              : "Start a new conversation with your agent."}
          </p>
        ) : (
          messages
            .filter((m) => m.role !== "assistant" || m.content !== "")
            .map((m, i) => {
              const bubble = (
                <MessageBubble
                  key={m.id ?? i}
                  message={m}
                  msgIndex={i}
                  highlightTerm={highlightTerm}
                  fromOther={isFromOther?.(m) ?? false}
                />
              );
              const around = renderAround?.(m, i);
              if (!around) return bubble;
              return (
                <Fragment key={m.id ?? m.clientKey ?? i}>
                  {around.before}
                  {bubble}
                  {around.after}
                </Fragment>
              );
            })
        )}
        {selDecision ? (
          <div
            data-component="DecisionNotice"
            className="flex justify-start"
          >
            <span className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-1.5 text-xs text-[var(--color-muted)]">
              {selDecision}
            </span>
          </div>
        ) : null}
        <LiveActivity
          reasoning={liveActivity[selKey]?.reasoning ?? ""}
          tools={liveActivity[selKey]?.tools ?? []}
        />
        <StatusIndicator
          activity={selActivity}
          detail={selRunningTool?.name}
          elapsedMs={selTurn ? now - selTurn.startedAt : undefined}
          quietMs={selTurn ? now - selTurn.lastEventAt : undefined}
          hasOutput={!assistantIsEmpty(messages)}
          profileName={conv.profile}
        />
        {selApproval ? (
          <ApprovalCard
            request={selApproval}
            busy={resolvingApproval}
            onResolve={conv.resolveApproval}
          />
        ) : null}
        {selSecretRequest ? (
          <SecretRequestPrompt
            request={selSecretRequest}
            profile={conv.profile}
            onResolved={conv.resolveSecretRequest}
          />
        ) : null}
      </div>

      {error ? (
        <p className="mt-2 rounded-lg bg-[var(--color-surface-2)] px-3 py-2 text-sm text-[var(--color-danger)]">
          {error}
        </p>
      ) : null}

      {aboveComposer}
      {readOnly ?? (
      <Composer
        sending={selBusy}
        storageEnabled={storageEnabled}
        sessionId={sessionId}
        initialText={composerInitialText}
        draft={composerDraft}
        onTextChange={onComposerTextChange}
        onSend={conv.send}
        onStop={() => void conv.stopTurn()}
        stopping={selTurn?.stopping ?? false}
        pending={conv.selPending}
        onRemovePending={(itemId) => void conv.removePending(itemId)}
        launcherClearance={composerLauncherClearance && compactOnPhone ? "desktop" : composerLauncherClearance}
        tall={compactOnPhone}
      />
      )}
    </>
  );
}

/** Copies the whole conversation, including each turn's reasoning and the live activity. */
function CopyChatButton({ getText }: { getText: () => string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  const copy = async () => {
    const ok = await copyText(getText());
    setState(ok ? "copied" : "failed");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), 1500);
  };
  return (
    <button
      type="button"
      data-action="copy-chat"
      aria-label="Copy entire chat"
      title="Copy the whole conversation, including agent activity"
      onClick={() => void copy()}
      className="rounded-md border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-0.5 text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] lg:!min-h-0"
    >
      {state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : "Copy chat"}
    </button>
  );
}
