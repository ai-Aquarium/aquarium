"use client";

import {
  Fragment,
  useEffect,
  useRef,
  type ComponentProps,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from "react";

import { LiveActivity } from "@/components/chat/LiveActivity";
import { MessageBubble } from "@/components/chat/MessageBubble";
import { StatusIndicator } from "@/components/chat/StatusIndicator";
import type { ChatMessage } from "@/types";

/** Paging back through a long transcript (the project chat's timeline, the lead chat). */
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

const DEFAULT_CLASS =
  "min-h-0 flex-1 space-y-3 overflow-y-auto rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3";

/**
 * The scrolling message list every chat window shows: earlier-page loader,
 * message bubbles, decision note, live agent activity and turn status, then
 * whatever the window adds below (approval card, secret prompt, notes).
 * Rendered by {@link ChatConversationView}, the floating lead chat and the
 * Skills Lab chats.
 */
export function ChatTranscript({
  scrollRef,
  className = DEFAULT_CLASS,
  style,
  messages,
  loading,
  loadingText = "Loading conversation…",
  empty,
  older,
  busy,
  highlightTerm,
  isFromOther,
  renderAround,
  decision,
  liveReply,
  live,
  status,
  children,
}: {
  scrollRef?: RefObject<HTMLDivElement | null>;
  className?: string;
  style?: CSSProperties;
  messages: ChatMessage[];
  loading: boolean;
  loadingText?: string;
  /** Shown when there are no messages (null: nothing). */
  empty: ReactNode;
  older?: OlderHistory;
  /** A turn is running: older pages wait instead of loading on scroll. */
  busy: boolean;
  highlightTerm?: string;
  /** A group chat's other people's messages (shown on the left). */
  isFromOther?: (message: ChatMessage) => boolean;
  /** Rows shown before / after a message (the project chat's labels and cards). */
  renderAround?: (
    message: ChatMessage,
    index: number,
  ) => { before?: ReactNode; after?: ReactNode } | null;
  /** The note after an approval decision. */
  decision?: string | null;
  /** The reply streaming in, when the window renders it outside `messages`. */
  liveReply?: ReactNode;
  /** Streaming turns: the agent's reasoning and tool calls. */
  live?: ComponentProps<typeof LiveActivity>;
  /** Streaming turns: what the agent is doing and for how long. */
  status?: ComponentProps<typeof StatusIndicator>;
  children?: ReactNode;
}) {
  const ownRef = useRef<HTMLDivElement | null>(null);
  const listRef = scrollRef ?? ownRef;
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const autoOlder = Boolean(older?.hasMore && !older.loading && !older.failed && !busy);
  const loadOlder = older?.onLoad;
  // Re-created after each page, so a sentinel still in range keeps paging.
  useEffect(() => {
    const root = listRef.current;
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
  }, [autoOlder, loadOlder, listRef, messages.length]);

  return (
    <div ref={listRef} data-component="ChatTranscript" className={className} style={style}>
      {older?.hasMore && messages.length > 0 && !loading ? (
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
      {loading ? (
        <p className="py-8 text-center text-sm text-[var(--color-muted)]">{loadingText}</p>
      ) : messages.length === 0 ? (
        empty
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
      {liveReply}
      {decision ? (
        <div data-component="DecisionNotice" className="flex justify-start">
          <span className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-1.5 text-xs text-[var(--color-muted)]">
            {decision}
          </span>
        </div>
      ) : null}
      {live ? <LiveActivity {...live} /> : null}
      {status ? <StatusIndicator {...status} /> : null}
      {children}
    </div>
  );
}
