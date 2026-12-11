"use client";

import {
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import Link from "next/link";

import { ApprovalModal } from "@/components/chat/ApprovalModal";
import { SecretRequestPrompt } from "@/components/chat/SecretRequestPrompt";
import { Composer } from "@/components/chat/Composer";
import { QueueWaitingChip } from "@/components/chat/QueueWaitingChip";
import { PromptNavigator } from "@/components/chat/PromptNavigator";
import { ChatTranscript } from "@/components/chat/ChatTranscript";
import {
  assistantIsEmpty,
  useChatConversation,
} from "@/components/chat/useChatConversation";
import {
  onLeadChatRequest,
  reportLeadChatOpen,
} from "@/components/coral/coral-interlock";
import { useComposerClearance } from "@/lib/chat/composer-dock";
import { usePersistentState } from "@/lib/use-persistent-state";

/** Where the floating panel sits and how big it is, once the user moves it. */
interface LeadChatRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

const MIN_W = 260;
const MIN_H = 240;
const EDGE = 8;

/**
 * Lead chat — the second Coral floating button (bottom-right). Opens a
 * floating panel bound to ONE long-running session, resolved from the server
 * (`GET /api/chat/lead`) rather than pinned in this browser: the id is derived
 * from the signed-in principal, so a phone and a desktop open the *same*
 * conversation and a turn still running when you put the phone down is there,
 * mid-flight, when you sign in on the desktop. The Python agent core compacts
 * that session's context automatically when it approaches the context window,
 * which is what makes a session long-running rather than long-forgotten.
 *
 * The panel is a floating window, not a modal: drag the header to move it,
 * drag either corner grip (bottom-right or upper-left) to resize it. The
 * chosen position and size are persisted (`agent-home:leadchat-rect`) and
 * restored the next time it opens.
 */

const NO_MESSAGES: never[] = [];
const noSession = () => undefined;
const noop = () => undefined;

export function LeadChatHost({
  storageEnabled = false,
  hideFabOnPhone = false,
  profile,
}: {
  /** Whether Supabase Storage is configured on the box — gates the attach button. */
  storageEnabled?: boolean;
  /** Phones: no floating button (the chat page is already a chat). */
  hideFabOnPhone?: boolean;
  /** The session's profile: the lead chat's turns run there (no `?profile=`). */
  profile?: string;
}) {
  const [open, setOpen] = useState(false);
  const [composerMenuOpen, setComposerMenuOpen] = useState(false);
  const composerClearance = useComposerClearance();
  const [rect, setRect] = usePersistentState<LeadChatRect | null>(
    "agent-home:leadchat-rect",
    null,
    (raw) => JSON.parse(raw) as LeadChatRect | null,
    (value) => JSON.stringify(value),
  );
  const [dragRect, setDragRect] = useState<LeadChatRect | null>(null);
  const fabRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  // The shared chat logic, in lead mode: the conversation is found once the
  // panel opens (so a page that never opens it creates no session), and its
  // turns run on the session's own profile (no `?profile=`).
  const conv = useChatConversation({
    profile: "",
    initialSessionId: null,
    initialMessages: NO_MESSAGES,
    findSession: noSession,
    onSessionsStale: noop,
    hidden: !open,
    lead: true,
  });
  const { selTurn } = conv;

  const effectiveRect = dragRect ?? rect;

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        // A maximized reply in the panel takes Esc first (restore, not close).
        if (document.querySelector('[data-component="LeadChatHost"] [data-maximized="true"]')) return;
        setOpen(false);
        fabRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  // Interlock with the launcher menu (coral-interlock): it parks this panel
  // while the menu is up and opens it back up afterwards.
  useEffect(() => {
    reportLeadChatOpen(open);
    return () => reportLeadChatOpen(false);
  }, [open]);

  useEffect(() => onLeadChatRequest((requested) => setOpen(requested)), []);

  /** The panel's current box — measured from the DOM until the user moves it. */
  function originRect(): LeadChatRect {
    if (effectiveRect) return effectiveRect;
    const b = panelRef.current?.getBoundingClientRect();
    const origin = b
      ? { x: b.left, y: b.top, w: b.width, h: b.height }
      : { x: EDGE * 1.5, y: 96, w: 0, h: 0 };
    // A measured box can be smaller than the minimums (mid-animation, or a
    // test DOM that reports zeros) — clamp up so a first drag never strands
    // the panel undersized.
    if (origin.w < MIN_W) origin.w = 360;
    if (origin.h < MIN_H) origin.h = 420;
    return origin;
  }

  function computeRect(
    mode: "move" | "resize-br" | "resize-tl",
    origin: LeadChatRect,
    sx: number,
    sy: number,
    cx: number,
    cy: number,
  ): LeadChatRect {
    const dx = cx - sx;
    const dy = cy - sy;
    if (mode === "move") {
      const x = Math.min(
        Math.max(EDGE, origin.x + dx),
        Math.max(EDGE, window.innerWidth - origin.w - EDGE),
      );
      const y = Math.min(
        Math.max(EDGE, origin.y + dy),
        Math.max(EDGE, window.innerHeight - 48),
      );
      return { x, y, w: origin.w, h: origin.h };
    }
    if (mode === "resize-br") {
      const w = Math.min(Math.max(MIN_W, origin.w + dx), window.innerWidth - 2 * EDGE);
      const h = Math.min(Math.max(MIN_H, origin.h + dy), window.innerHeight - 2 * EDGE);
      return { x: origin.x, y: origin.y, w, h };
    }
    // Upper-left grip: the bottom-right corner stays anchored while the
    // top-left edge follows the pointer.
    const x = Math.min(Math.max(EDGE, origin.x + dx), origin.x + origin.w - MIN_W);
    const y = Math.min(Math.max(EDGE, origin.y + dy), origin.y + origin.h - MIN_H);
    return { x, y, w: origin.x + origin.w - x, h: origin.y + origin.h - y };
  }

  /** Pointer-down starter for the header (move) or a corner grip (resize). */
  function startPointer(mode: "move" | "resize-br" | "resize-tl", e: ReactPointerEvent) {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    e.preventDefault();
    const origin = originRect();
    const sx = e.clientX;
    const sy = e.clientY;
    const onMove = (ev: PointerEvent) => {
      setDragRect(computeRect(mode, origin, sx, sy, ev.clientX, ev.clientY));
    };
    const onUp = (ev: PointerEvent) => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      setDragRect(null);
      // Commit the final box to localStorage so it survives reloads.
      setRect(computeRect(mode, origin, sx, sy, ev.clientX, ev.clientY));
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }

  return (
    <div data-component="LeadChatHost">
      {open ? (
        <div
          ref={panelRef}
          className="leadchat-panel"
          role="dialog"
          aria-label="Lead chat"
          style={{
            ...(effectiveRect
              ? {
                  left: effectiveRect.x,
                  top: effectiveRect.y,
                  right: "auto",
                  bottom: "auto",
                  width: effectiveRect.w,
                  height: effectiveRect.h,
                }
              : {}),
            // The composer's mode sheet and its backdrop must cover every
            // floating launcher (z-60), and they can't rise above the panel.
            ...(composerMenuOpen ? { zIndex: 70 } : {}),
          }}
        >
          <div className="leadchat-header">
            <div
              className="leadchat-drag flex min-w-0 flex-1 items-center gap-2.5"
              onPointerDown={(e) => startPointer("move", e)}
              title="Drag to move"
            >
              <span aria-hidden className="leadchat-mark">
                ✦
              </span>
              <div className="min-w-0">
                <h3 className="text-sm font-semibold leading-5">Lead chat</h3>
                <p className="text-[11px] leading-4 text-[var(--color-muted)]">
                  One long-running session, the same on every device.
                </p>
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <Link
                href="/chat"
                className="flex items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-1 text-xs font-medium text-[var(--color-fg)] transition-colors hover:border-[var(--color-accent)]"
              >
                Chats
                <span aria-hidden className="text-[var(--color-muted)]">
                  ↗
                </span>
              </Link>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="Close"
                title="Close"
                className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--color-muted)] transition-colors hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)]"
              >
                <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none">
                  <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
              </button>
            </div>
          </div>
          <div className="flex justify-end px-3 pt-2 empty:hidden">
            <PromptNavigator
              scrollRef={conv.threadRef}
              older={{ hasMore: conv.older.hasMore, loading: conv.older.loading, onLoad: conv.older.onLoad }}
              inline
            />
          </div>
          <ChatTranscript
            scrollRef={conv.threadRef}
            className="leadchat-scroll space-y-3"
            style={effectiveRect ? { maxHeight: "none", flex: 1, minHeight: 0 } : undefined}
            messages={conv.messages}
            loading={conv.loadingThread}
            loadingText="Loading the conversation…"
            empty={
              <p className="text-xs text-[var(--color-muted)]">
                The lead session starts with your first message and keeps
                running from there.
              </p>
            }
            older={{
              ...conv.older,
              labels: {
                load: "Load earlier messages",
                loading: "Loading earlier messages…",
                failed: "Couldn't load earlier messages — retry",
              },
            }}
            busy={conv.selBusy}
            decision={conv.selDecision}
            live={{ reasoning: selTurn?.reasoning ?? "", tools: selTurn?.tools ?? [] }}
            status={{
              activity: conv.selActivity,
              detail: conv.selRunningTool?.name,
              elapsedMs: selTurn ? conv.now - selTurn.startedAt : undefined,
              quietMs: selTurn ? conv.now - selTurn.lastEventAt : undefined,
              hasOutput: !assistantIsEmpty(conv.messages),
              profileName: profile,
            }}
          >
            {conv.error ? (
              <p role="alert" className="mt-2 text-xs text-[var(--color-danger)]">
                {conv.error}
              </p>
            ) : null}
          </ChatTranscript>
          {/* Above the corner resize grip, so the grip never takes the Send arrow's taps. */}
          <div data-component="LeadChatComposer" className="leadchat-composer relative z-[1]">
            {selTurn?.queued ? (
              <QueueWaitingChip
                queued={selTurn.queued}
                stopping={selTurn.stopping}
                onCancel={() => conv.stopTurn()}
                compact
              />
            ) : null}
            <Composer
              narrow
              onMenuOpenChange={setComposerMenuOpen}
              sending={conv.selBusy}
              queued={Boolean(selTurn?.queued)}
              stopping={selTurn?.stopping ?? false}
              storageEnabled={storageEnabled}
              sessionId={conv.sessionId}
              onSend={conv.send}
              onStop={() => void conv.stopTurn()}
              pending={conv.selPending}
              onRemovePending={(itemId) => void conv.removePending(itemId)}
            />
          </div>
          <div
            className="leadchat-resize-tl"
            onPointerDown={(e) => startPointer("resize-tl", e)}
            title="Drag to resize"
            aria-hidden
          />
          <div
            className="leadchat-resize"
            onPointerDown={(e) => startPointer("resize-br", e)}
            title="Drag to resize"
            aria-hidden
          />
        </div>
      ) : null}
      <button data-appmcp-hint="Opens or closes the lead chat panel"
        ref={fabRef}
        type="button"
        onClick={() => setOpen((cur) => !cur)}
        aria-expanded={open}
        aria-label={open ? "Close lead chat" : "Open lead chat"}
        hidden={open}
        className={`coral-fab fixed z-[60] flex h-14 w-14 items-center justify-center rounded-full text-xl text-[var(--color-accent-fg)]${
          hideFabOnPhone ? " max-lg:hidden" : ""
        }`}
        style={{
          right: "1rem",
          // Float above a composer docked at the bottom (its Send controls).
          bottom: composerClearance
            ? `calc(${composerClearance}px + 0.5rem)`
            : "calc(var(--safe-bottom) + 1rem)",
          background:
            "linear-gradient(135deg, var(--color-accent), color-mix(in srgb, var(--color-accent) 60%, #ff7e6b))",
        }}
      >
        <span aria-hidden>✦</span>
      </button>
      {conv.selSecretRequest && !conv.selApproval ? (
        <SecretRequestPrompt
          request={conv.selSecretRequest}
          onResolved={conv.resolveSecretRequest}
        />
      ) : null}
      {conv.selApproval ? (
        <ApprovalModal
          request={conv.selApproval}
          busy={conv.resolvingApproval}
          onResolve={(choice) => conv.resolveApproval(choice)}
        />
      ) : null}
    </div>
  );
}
