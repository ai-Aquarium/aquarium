"use client";

import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import Link from "next/link";

import { ApprovalModal } from "@/components/chat/ApprovalModal";
import { SecretRequestPrompt } from "@/components/chat/SecretRequestPrompt";
import { Composer } from "@/components/chat/Composer";
import { LiveActivity } from "@/components/chat/LiveActivity";
import { MessageBubble } from "@/components/chat/MessageBubble";
import { PromptNavigator } from "@/components/chat/PromptNavigator";
import { ReplyReader } from "@/components/chat/ReplyReader";
import { StatusIndicator } from "@/components/chat/StatusIndicator";
import {
  onLeadChatRequest,
  reportLeadChatOpen,
} from "@/components/coral/coral-interlock";
import { useComposerClearance } from "@/lib/chat/composer-dock";
import { insertSteeredBubble } from "@/lib/chat/messages";
import {
  dropPending,
  initialStatus,
  DELIVERED_MS,
  markDeferred,
  markDelivered,
  notSentNotice,
  pendingFromActive,
  upsertPending,
} from "@/lib/chat/pending-inputs";
import {
  attachChatStream,
  cancelChatTurn,
  removeQueuedInput,
  RunFinishedError,
  steerChatTurn,
  streamChatTurn,
  TurnInProgressError,
  type ChatRunChain,
  type ChatStreamHandlers,
} from "@/lib/chat/stream";
import { CHAT_PAGE_SIZE, mergeOlderPage, visibleTurns } from "@/lib/chat/transcript";
import {
  decisionText,
  deriveActivity,
  emptyActivity,
  runningTool,
  STOPPED_NOTE,
  type TurnActivity,
} from "@/lib/chat/turn-activity";
import { usePersistentState } from "@/lib/use-persistent-state";
import type {
  ChatApprovalRequest,
  ChatSecretRequest,
  ChatAttachment,
  ChatInputMode,
  ChatMessage,
  ChatSendResult,
  PendingChatInput,
} from "@/types";
import { useAction } from "@/lib/use-action";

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

/** Older pages start loading this far before the top edge comes into view. */
const OLDER_ROOT_MARGIN = "600px 0px 0px 0px";
/** Within this distance of the bottom, the transcript follows new content. */
const FOLLOW_SLACK_PX = 80;

/** The newest page of the lead session's visible turns (before `before`). */
function leadPageUrl(sessionId: string, before?: number): string {
  return (
    `/api/chat/messages?sessionId=${encodeURIComponent(sessionId)}&visible=1&limit=${CHAT_PAGE_SIZE}` +
    (before != null ? `&before=${before}` : "")
  );
}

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
  const [leadSession, setLeadSession] = useState<string | null>(null);
  const [rect, setRect] = usePersistentState<LeadChatRect | null>(
    "agent-home:leadchat-rect",
    null,
    (raw) => JSON.parse(raw) as LeadChatRect | null,
    (value) => JSON.stringify(value),
  );
  const [dragRect, setDragRect] = useState<LeadChatRect | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  // Older pages of the lead session (compacted turns included), fetched as the
  // top of the transcript comes near — never the whole history at once.
  const [hasOlder, setHasOlder] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [olderFailed, setOlderFailed] = useState(false);
  const olderBusyRef = useRef(false);
  const olderSentinelRef = useRef<HTMLDivElement>(null);
  /** Scroll position before a page is prepended, so the rows on screen stay put. */
  const prependAnchorRef = useRef<{ height: number; top: number } | null>(null);
  /** Near the bottom: new content scrolls into view. Off while reading older turns. */
  const followRef = useRef(true);
  // The transcript fetch records which session it last completed; the spinner
  // derives from that instead of a synchronous setState inside the effect.
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  // The same per-turn activity record as the main chat pane drives the same
  // phase/elapsed indicator, long-task hint, stall warning and Stop here.
  const [turn, setTurn] = useState<TurnActivity | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [streamText, setStreamText] = useState("");
  const [approval, setApproval] = useState<ChatApprovalRequest | null>(null);
  const [resolvingApproval, setResolvingApproval] = useState(false);
  const [secretRequest, setSecretRequest] = useState<ChatSecretRequest | null>(null);
  /** Inline note after an approval decision or a Stop, like the main chat. */
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const fabRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  /** Bumped on every turn started here, so a slow history load can tell it is stale. */
  const turnsRef = useRef(0);
  // Messages sent while the agent works that it has not read yet (chips);
  // the ref is read inside stream callbacks, the state renders them.
  const [pending, setPending] = useState<PendingChatInput[]>([]);
  const pendingRef = useRef<PendingChatInput[]>([]);
  /** Synchronous mirror of `sending` for code that runs after an await. */
  const busyRef = useRef(false);
  /** `run.chained` seen on the current stream: the run to attach to next. */
  const chainRef = useRef<ChatRunChain | null>(null);
  /** Queued items the user is taking back (their `input.removed` is expected). */
  const removingRef = useRef(new Set<string>());

  const effectiveRect = dragRect ?? rect;

  const loading = open && leadSession !== null && loadedFor !== leadSession;

  // Which conversation this panel is. Asked once the panel opens, so a
  // signed-in page that never opens the lead chat creates no session.
  useEffect(() => {
    if (!open || leadSession) return;
    let cancelled = false;
    void resolveLeadSession().then((sid) => {
      if (!cancelled && sid) setLeadSession(sid);
    });
    return () => {
      cancelled = true;
    };
  }, [open, leadSession]);

  useEffect(() => {
    if (!open || !leadSession) return;
    let cancelled = false;
    // A turn begun while this load is in flight is newer than the transcript
    // it answers with; applying it would erase what the user just sent.
    const turnsAtStart = turnsRef.current;
    const stale = () => cancelled || turnsRef.current !== turnsAtStart;
    fetch(leadPageUrl(leadSession))
      .then((res) => (res.ok ? res.json() : { messages: [] }))
      .then((data: { messages?: ChatMessage[]; has_more?: boolean }) => {
        if (stale()) return;
        setMessages(visibleTurns(data.messages ?? []));
        setHasOlder(data.has_more === true);
        setOlderFailed(false);
      })
      .catch(() => {
        if (!stale()) {
          setMessages([]);
          setHasOlder(false);
        }
      })
      .finally(() => {
        if (!cancelled) setLoadedFor(leadSession);
      });
    return () => {
      cancelled = true;
    };
  }, [open, leadSession]);

  // Reload mid-turn: the server-side turn outlives the page, so re-attach
  // to its stream and keep the content flowing instead of staring at a
  // transcript that ends at the user message.
  useEffect(() => {
    if (!open || !leadSession || sending) return;
    let cancelled = false;
    fetch(`/api/chat/active?sessionId=${encodeURIComponent(leadSession)}`)
      .then((res) => (res.ok ? res.json() : { runId: null }))
      .then((data: { runId?: string | null; pending?: unknown }) => {
        if (cancelled || !data.runId) return;
        void attachRun(leadSession, data.runId, pendingFromActive(data.pending));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
    // attachRun is re-created each render; the probe should only re-run when
    // the panel opens, the session resolves, or a turn ends.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, leadSession, sending]);

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const before = prependAnchorRef.current;
    if (before !== null) {
      // An older page went on top: keep the rows on screen where they were.
      // Absolute, so a browser's own scroll anchoring isn't added twice.
      prependAnchorRef.current = null;
      el.scrollTop = before.top + (el.scrollHeight - before.height);
      return;
    }
    // A message just sent here brings the view back down.
    const last = messages[messages.length - 1];
    if (last?.role === "user" && last.id == null) followRef.current = true;
    if (followRef.current) el.scrollTop = el.scrollHeight;
  }, [messages, streamText, turn, approval, secretRequest, note, error, open]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!open || !el) return;
    followRef.current = true;
    const onScroll = () => {
      followRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < FOLLOW_SLACK_PX;
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [open]);

  /** Prepend the next older page of the lead session. */
  async function loadOlder() {
    const sid = leadSession;
    const before = messages.find((m) => m.id != null)?.id;
    if (!sid || before == null || olderBusyRef.current) return;
    olderBusyRef.current = true;
    setLoadingOlder(true);
    try {
      const res = await fetch(leadPageUrl(sid, before));
      if (!res.ok) throw new Error("older page failed");
      const data = (await res.json()) as { messages?: ChatMessage[]; has_more?: boolean };
      const el = scrollRef.current;
      prependAnchorRef.current = el ? { height: el.scrollHeight, top: el.scrollTop } : null;
      setMessages((prev) => {
        const next = mergeOlderPage(prev, visibleTurns(data.messages ?? []));
        if (next === prev) prependAnchorRef.current = null;
        return next;
      });
      setHasOlder(data.has_more === true);
      setOlderFailed(false);
    } catch {
      setOlderFailed(true);
    } finally {
      olderBusyRef.current = false;
      setLoadingOlder(false);
    }
  }

  const autoOlder = open && hasOlder && !loadingOlder && !olderFailed && !sending;
  useEffect(() => {
    const root = scrollRef.current;
    const target = olderSentinelRef.current;
    if (!autoOlder || !root || !target || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) void loadOlder();
      },
      { root, rootMargin: OLDER_ROOT_MARGIN },
    );
    io.observe(target);
    return () => io.disconnect();
    // loadOlder is re-created each render; re-observe after each page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoOlder, messages.length]);

  // Wall clock, ticked only while a turn is in flight, so the elapsed counter,
  // long-task hint and stall warning advance.
  useEffect(() => {
    if (!sending) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [sending]);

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
  function startPointer(mode: "move" | "resize-br" | "resize-tl") {
    return (e: ReactPointerEvent) => {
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
    };
  }

  function beginTurn(runId: string | null, sessionId: string) {
    busyRef.current = true;
    setSending(true);
    setTurn({ ...emptyActivity(runId), sessionId });
    setStreamText("");
    setNote(null);
    setError(null);
  }

  function endTurn() {
    busyRef.current = false;
    chainRef.current = null;
    // Any chip still showing was neither read nor run.
    const left = pendingRef.current;
    updatePending(() => []);
    flagNotSent(left);
    setSending(false);
    setTurn(null);
    setApproval(null);
    setSecretRequest(null);
    abortRef.current = null;
  }

  function flagNotSent(items: PendingChatInput[]) {
    const notice = notSentNotice(items);
    if (notice) setError(notice);
  }

  function updatePending(update: (cur: PendingChatInput[]) => PendingChatInput[]) {
    pendingRef.current = update(pendingRef.current);
    setPending(pendingRef.current);
  }

  function makeHandlers(): ChatStreamHandlers {
    // Every stream event bumps lastEventAt so the stall detector only fires
    // on genuine silence, not on a long but visibly active step.
    const touch = (update: (cur: TurnActivity) => Partial<TurnActivity>) =>
      setTurn((prev) => {
        const cur = prev ?? emptyActivity();
        return { ...cur, ...update(cur), lastEventAt: Date.now() };
      });
    return {
      onAccepted: (runId, sid) =>
        touch((cur) => ({
          accepted: true,
          runId: runId || cur.runId,
          sessionId: sid || cur.sessionId,
        })),
      onCancelled: () => {
        touch(() => ({ stopping: true }));
        setNote(STOPPED_NOTE);
      },
      onDelta: (delta) => {
        setStreamText((prev) => prev + delta);
        touch(() => ({ accepted: true }));
      },
      onReasoning: (textDelta) =>
        touch((cur) => ({ reasoning: cur.reasoning + textDelta, accepted: true })),
      onToolStart: (tool) =>
        touch((cur) => ({
          tools: [...cur.tools, { ...tool, done: false }],
          accepted: true,
        })),
      onToolComplete: (tool) =>
        touch((cur) => ({
          tools: cur.tools.map((c) => (c.id === tool.id ? { ...c, done: true } : c)),
        })),
      onApproval: (req) => {
        setApproval(req);
        touch(() => ({}));
      },
      onSecretRequest: (req) => {
        setSecretRequest(req);
        touch(() => ({}));
      },
      onCompleted: (content) => {
        // Deliberately does NOT re-pin to the id the turn reports: a compacted
        // conversation answers under a continuation id, and adopting it here
        // would make this browser's lead chat diverge from every other one.
        // Every read path resolves the chain from the root id.
        if (content) {
          setMessages((prev) => [...prev, { role: "assistant", content }]);
        }
        setStreamText("");
        setApproval(null);
        setSecretRequest(null);
      },
      onError: (message) => setError(message),
      onInputAccepted: (input) =>
        updatePending((cur) => upsertPending(cur, { ...input, status: initialStatus(input.mode) })),
      onInputSteered: (itemId) => {
        const item = pendingRef.current.find((p) => p.itemId === itemId);
        // The chip says "Delivered" for a moment; the bubble carries the label.
        updatePending((cur) => markDelivered(cur, itemId));
        window.setTimeout(() => updatePending((cur) => dropPending(cur, itemId)), DELIVERED_MS);
        if (item) setMessages((prev) => insertSteeredBubble(prev, item.text));
        touch(() => ({}));
      },
      onInputDeferred: (itemId) => updatePending((cur) => markDeferred(cur, itemId)),
      onInputRemoved: (itemId) => {
        const item = pendingRef.current.find((p) => p.itemId === itemId);
        updatePending((cur) => dropPending(cur, itemId));
        if (removingRef.current.delete(itemId) || !item) return;
        flagNotSent([item]);
      },
      onRunChained: (chain) => {
        chainRef.current = chain;
      },
    };
  }

  /**
   * The server starts the next turn itself after a queued message, a leftover
   * steer or a Stop & send (`run.chained`): attach to each follow-up run in
   * turn, staying busy throughout.
   */
  async function followChain(sessionId: string) {
    for (let chain = chainRef.current; chain; chain = chainRef.current) {
      chainRef.current = null;
      const next = chain;
      updatePending((cur) =>
        cur.filter((p) => p.itemId !== next.itemId && !next.itemIds.includes(p.itemId)),
      );
      setMessages((prev) => [...prev, { role: "user", content: next.text }]);
      setTurn({ ...emptyActivity(next.nextRunId), sessionId });
      setStreamText("");
      setApproval(null);
      setSecretRequest(null);
      setNote(null);
      const controller = new AbortController();
      abortRef.current = controller;
      try {
        await attachChatStream(
          { sessionId, runId: next.nextRunId, signal: controller.signal },
          makeHandlers(),
        );
      } catch {
        return;
      }
    }
  }

  /** Follow a run already going on the server (a reload, or another device's turn). */
  async function attachRun(sessionId: string, runId: string, restored: PendingChatInput[] = []) {
    if (busyRef.current) return;
    beginTurn(runId, sessionId);
    if (restored.length > 0) updatePending(() => restored);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await attachChatStream({ sessionId, runId, signal: controller.signal }, makeHandlers());
      await followChain(sessionId);
    } catch {
      // The run ended before we could attach; the transcript has it.
    } finally {
      endTurn();
    }
  }

  /** Steer / queue / Stop & send a message into the running turn. */
  async function sendWhileWorking(text: string, mode: ChatInputMode): Promise<ChatSendResult> {
    const runId = turn?.runId ?? null;
    const sid = turn?.sessionId || leadSession;
    if (!runId || !sid) {
      setError("The agent is still starting — send that again in a moment.");
      return false;
    }
    setError(null);
    try {
      const item = await steerChatTurn({ sessionId: sid, runId, text, mode });
      if (item.itemId && busyRef.current) {
        updatePending((cur) =>
          upsertPending(cur, { itemId: item.itemId, mode: item.mode, text, status: item.status }),
        );
      }
      return true;
    } catch (err) {
      if (err instanceof RunFinishedError) {
        // The turn ended meanwhile: its stream is closing; send a normal turn after it.
        for (let i = 0; i < 200 && busyRef.current; i += 1) {
          await new Promise((r) => window.setTimeout(r, 50));
        }
        return (await send(text, [])) ?? true;
      }
      setError(err instanceof Error ? err.message : "The message could not be sent.");
      return false;
    }
  }

  async function removePending(itemId: string) {
    const runId = turn?.runId ?? null;
    const sid = turn?.sessionId || leadSession;
    if (!runId || !sid) return;
    removingRef.current.add(itemId);
    try {
      if (await removeQueuedInput({ sessionId: sid, runId, itemId })) {
        updatePending((cur) => dropPending(cur, itemId));
      } else {
        removingRef.current.delete(itemId);
      }
    } catch (err) {
      removingRef.current.delete(itemId);
      setError(err instanceof Error ? err.message : "That message could not be removed.");
    }
  }

  /** The server's answer to "which conversation am I", or null if it can't say. */
  async function resolveLeadSession(): Promise<string | null> {
    try {
      const res = await fetch("/api/chat/lead");
      if (!res.ok) return null;
      const data = (await res.json()) as { sessionId?: string | null };
      return data.sessionId ?? null;
    } catch {
      return null;
    }
  }

  async function send(
    text: string,
    attachments: ChatAttachment[],
    mode?: ChatInputMode,
  ): Promise<ChatSendResult | void> {
    if (busyRef.current) return sendWhileWorking(text, mode ?? "steer");
    // Sending with no session id would start a *new* conversation, which is
    // the bug this panel used to have in a different shape: a lead chat that
    // is only this browser's. Better to say so than to fork it silently.
    const sessionId = leadSession ?? (await resolveLeadSession());
    if (!sessionId) {
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content:
            "The lead conversation could not be reached, so this message was not sent. Try again in a moment.",
        },
      ]);
      return;
    }
    if (sessionId !== leadSession) setLeadSession(sessionId);
    turnsRef.current += 1;
    beginTurn(null, sessionId);
    const controller = new AbortController();
    abortRef.current = controller;
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    let busyRunId: string | null = null;
    try {
      await streamChatTurn(
        { sessionId, message: text, attachments, signal: controller.signal },
        makeHandlers(),
      );
      await followChain(sessionId);
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === "AbortError";
      if (err instanceof TurnInProgressError) {
        // A turn is already running here (another device): follow it and
        // steer this message into it instead of failing.
        busyRunId = err.runId;
        setMessages((prev) => prev.slice(0, -1));
      } else if (!aborted) {
        setError(err instanceof Error ? err.message : "The turn failed.");
      }
    } finally {
      endTurn();
    }
    if (busyRunId) {
      const runId = busyRunId;
      void attachRun(sessionId, runId);
      setTurn((prev) => (prev ? { ...prev, runId, sessionId } : prev));
      try {
        const item = await steerChatTurn({ sessionId, runId, text, mode: "steer" });
        if (item.itemId && busyRef.current) {
          updatePending((cur) =>
            upsertPending(cur, { itemId: item.itemId, mode: item.mode, text, status: item.status }),
          );
        }
        // The running turn takes the text only; the files go back to the composer.
        return attachments.length > 0 ? "attachments_kept" : true;
      } catch (err) {
        setError(err instanceof Error ? err.message : "The message could not be sent.");
        return false;
      }
    }
  }

  async function resolveApproval(choice: string) {
    const req = approval;
    if (!req || resolvingApproval) return;
    setResolvingApproval(true);
    setError(null);
    try {
      const res = await fetch("/api/chat/approval", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ runId: req.runId, choice }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        throw new Error(body.detail ?? "Your decision could not be submitted.");
      }
      setApproval(null);
      setNote(decisionText(choice, req));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Your decision could not be submitted.");
    } finally {
      setResolvingApproval(false);
    }
  }
  const { run: resolveOnce } = useAction(resolveApproval);

  // Stop the in-flight turn. Closing the connection alone would NOT stop the
  // server-side turn (it survives a closed tab by design), so ask the server
  // to interrupt the agent and keep the stream open for the partial reply.
  // Before the server has acknowledged the turn there is no run to cancel.
  async function stopTurn() {
    const runId = turn?.runId ?? null;
    const sid = turn?.sessionId ?? leadSession;
    if (!runId || !sid || turn?.stopping) {
      abortRef.current?.abort();
      return;
    }
    setTurn((prev) => (prev ? { ...prev, stopping: true } : prev));
    try {
      await cancelChatTurn({ sessionId: sid, runId });
    } catch (err) {
      abortRef.current?.abort();
      setError(err instanceof Error ? err.message : "The agent could not be stopped.");
    }
  }

  const activity = deriveActivity({
    busy: sending,
    turn,
    approval: approval !== null,
    secret: secretRequest !== null,
    hasOutput: streamText !== "",
  });
  const tool = runningTool(turn);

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
              onPointerDown={startPointer("move")}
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
          <div
            ref={scrollRef}
            className="leadchat-scroll space-y-3"
            style={
              effectiveRect ? { maxHeight: "none", flex: 1, minHeight: 0 } : undefined
            }
          >
            <PromptNavigator
              scrollRef={scrollRef}
              older={{ hasMore: hasOlder, loading: loadingOlder, onLoad: () => void loadOlder() }}
            />
            {loading ? (
              <p className="text-xs text-[var(--color-muted)]">Loading the conversation…</p>
            ) : messages.length === 0 && !streamText ? (
              <p className="text-xs text-[var(--color-muted)]">
                The lead session starts with your first message and keeps
                running from there.
              </p>
            ) : (
              <>
                {hasOlder ? (
                  <div data-component="LoadEarlier" className="flex flex-col items-center gap-1">
                    <div ref={olderSentinelRef} aria-hidden="true" className="h-px w-full" />
                    {loadingOlder ? (
                      <span role="status" className="flex items-center gap-2 text-xs text-[var(--color-muted)]">
                        <span
                          aria-hidden="true"
                          className="h-4 w-4 animate-spin rounded-full border-2 border-[var(--color-border)] border-t-[var(--color-accent)]"
                        />
                        <span className="sr-only">Loading earlier messages…</span>
                      </span>
                    ) : (
                      <button data-appmcp-hint="Loads older Lead chat messages"
                        type="button"
                        data-appmcp-hint="Load earlier messages in lead chat"
                        onClick={() => void loadOlder()}
                        className="rounded-full px-3 py-1 text-xs text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)]"
                      >
                        {olderFailed ? "Couldn't load earlier messages — retry" : "Load earlier messages"}
                      </button>
                    )}
                  </div>
                ) : null}
                {messages.map((m, i) => (
                  <MessageBubble key={m.id ?? `live-${i}`} message={m} msgIndex={i} />
                ))}
              </>
            )}
            {streamText ? (
              <ReplyReader
                component="LeadChatLiveReply"
                live
                interrupt={approval !== null || secretRequest !== null}
                text={streamText}
                className="group mt-2 flex justify-start gap-1"
                bubble={
                  <div className="min-w-0 flex-1 whitespace-pre-wrap rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm">
                    {streamText}
                  </div>
                }
                body={<div className="whitespace-pre-wrap">{streamText}</div>}
              />
            ) : null}
            <LiveActivity reasoning={turn?.reasoning ?? ""} tools={turn?.tools ?? []} />
            <StatusIndicator
              activity={activity}
              detail={tool?.name}
              elapsedMs={turn ? now - turn.startedAt : undefined}
              quietMs={turn ? now - turn.lastEventAt : undefined}
              hasOutput={streamText !== ""}
              profileName={profile}
            />
            {note ? (
              <p
                role="status"
                className="mt-2 text-xs text-[var(--color-muted)]"
              >
                {note}
              </p>
            ) : null}
            {error ? (
              <p role="alert" className="mt-2 text-xs text-[var(--color-danger)]">
                {error}
              </p>
            ) : null}
          </div>
          {/* Above the corner resize grip, so the grip never takes the Send arrow's taps. */}
          <div data-component="LeadChatComposer" className="leadchat-composer relative z-[1]">
            <Composer
              narrow
              onMenuOpenChange={setComposerMenuOpen}
              sending={sending}
              stopping={turn?.stopping ?? false}
              storageEnabled={storageEnabled}
              sessionId={leadSession}
              onSend={(text, attachments, mode) => send(text, attachments, mode)}
              onStop={() => void stopTurn()}
              pending={pending}
              onRemovePending={(itemId) => void removePending(itemId)}
            />
          </div>
          <div
            className="leadchat-resize-tl"
            onPointerDown={startPointer("resize-tl")}
            title="Drag to resize"
            aria-hidden
          />
          <div
            className="leadchat-resize"
            onPointerDown={startPointer("resize-br")}
            title="Drag to resize"
            aria-hidden
          />
        </div>
      ) : null}
      <button data-appmcp-hint="Opens or closes Lead chat"
        ref={fabRef}
        type="button"
        data-appmcp-hint="Open or close lead chat"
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
      {secretRequest && !approval ? (
        <SecretRequestPrompt
          request={secretRequest}
          onResolved={(text) => {
            setSecretRequest(null);
            setNote(text);
          }}
        />
      ) : null}
      {approval ? (
        <ApprovalModal
          request={approval}
          busy={resolvingApproval}
          onResolve={(choice) => resolveOnce(choice)}
        />
      ) : null}
    </div>
  );
}
