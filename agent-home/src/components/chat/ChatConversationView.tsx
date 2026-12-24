"use client";

import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { SecretRequestPrompt } from "@/components/chat/SecretRequestPrompt";
import { ApprovalCard } from "@/components/chat/ApprovalCard";
import { ChatSessionApps } from "@/components/chat/ChatSessionApps";
import { Composer, type ComposerDraft } from "@/components/chat/Composer";
import { QueueWaitingChip } from "@/components/chat/QueueWaitingChip";
import { ChatTranscript, type OlderHistory } from "@/components/chat/ChatTranscript";
import { RefBadge } from "@/components/refs/RefBadge";
import type { ChatMessage } from "@/types";
import { PromptNavigator } from "@/components/chat/PromptNavigator";
import { chatTranscriptText, copyText } from "@/lib/chat/copy-chat";
import {
  assistantIsEmpty,
  type ChatConversation,
} from "@/components/chat/useChatConversation";

export type { OlderHistory };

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
      <ChatTranscript
        scrollRef={threadRef}
        messages={messages}
        loading={loadingThread}
        empty={
          emptyState ?? (
            <p className="py-8 text-center text-sm text-[var(--color-muted)]">
              {sessionId ? "No messages yet — say hello." : "Start a new conversation with your agent."}
            </p>
          )
        }
        older={older}
        busy={selBusy}
        highlightTerm={highlightTerm}
        isFromOther={isFromOther}
        renderAround={renderAround}
        decision={selDecision}
        live={{ reasoning: liveActivity[selKey]?.reasoning ?? "", tools: liveActivity[selKey]?.tools ?? [] }}
        status={{
          activity: selActivity,
          detail: selRunningTool?.name,
          elapsedMs: selTurn ? now - selTurn.startedAt : undefined,
          quietMs: selTurn ? now - selTurn.lastEventAt : undefined,
          hasOutput: !assistantIsEmpty(messages),
          profileName: conv.profile,
        }}
      >
        {selApproval ? (
          <ApprovalCard request={selApproval} busy={resolvingApproval} onResolve={conv.resolveApproval} />
        ) : null}
        {selSecretRequest ? (
          <SecretRequestPrompt
            request={selSecretRequest}
            profile={conv.profile}
            onResolved={conv.resolveSecretRequest}
          />
        ) : null}
        <ChatSessionApps sessionId={sessionId} messageCount={messages.length} busy={selBusy} />
      </ChatTranscript>

      {error ? (
        <p className="mt-2 rounded-lg bg-[var(--color-surface-2)] px-3 py-2 text-sm text-[var(--color-danger)]">
          {error}
        </p>
      ) : null}

      {aboveComposer}
      {selTurn?.queued && !readOnly ? (
        <QueueWaitingChip
          queued={selTurn.queued}
          stopping={selTurn.stopping}
          onCancel={() => conv.stopTurn()}
          compact={compactOnPhone}
        />
      ) : null}
      {readOnly ?? (
      <Composer
        sending={selBusy}
        queued={Boolean(selTurn?.queued)}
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
