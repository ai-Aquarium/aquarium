/**
 * Client-side reader for the agent-home chat stream (`POST /api/chat/stream`).
 *
 * The BFF proxies the Python `chat/stream` SSE verbatim; this parses the
 * `event:`/`data:` frames and dispatches them to typed handlers. The one event
 * that is new to agent-home is `approval.request`: a tool gated by
 * `approvals.tools` (e.g. calendar) blocks the turn and asks for approval, so
 * the caller renders an approve/deny card and resolves it via
 * `POST /api/chat/approval`. FG-37 adds `secret.request`: the agent needs a
 * secret, so the caller opens a masked popup that posts the value to
 * `POST /api/chat/secret` (never into the chat). Runs in the browser (client
 * component only).
 */
import type {
  ChatApprovalRequest,
  ChatAttachment,
  ChatInputMode,
  ChatQueueCancelled,
  ChatQueuePosition,
  ChatSecretRequest,
} from "@/types";

import { formatUiContext, getUiContext } from "@/lib/app-mcp/state";
import { chatContextLine, getChatDataSource } from "@/lib/chat/data-source";
import { isInputMode } from "@/lib/chat/pending-inputs";

export interface ChatStreamHandlers {
  /** The server registered the turn (first frame, before the model runs). */
  onAccepted?(runId: string, sessionId: string): void;
  /** Incremental assistant text. */
  onDelta?(delta: string): void;
  /** Incremental model reasoning (extended thinking) text. */
  onReasoning?(text: string): void;
  /** A tool call started; `id` pairs it with its completion. */
  onToolStart?(tool: ChatToolEvent): void;
  /** A tool call finished. */
  onToolComplete?(tool: ChatToolEvent): void;
  /** A tool is blocked awaiting the user's approval decision. */
  onApproval?(req: ChatApprovalRequest): void;
  /** The agent asked for a secret (FG-37); render the masked popup. */
  onSecretRequest?(req: ChatSecretRequest): void;
  /** The turn was stopped at the user's request; completion frames follow. */
  onCancelled?(): void;
  /** The turn is waiting for a box-wide work-queue slot (`queued`). */
  onQueued?(pos: ChatQueuePosition): void;
  /** The turn acquired a box-wide work-queue slot and started (`queue_started`). */
  onQueueStarted?(): void;
  /** The turn was cancelled while waiting in the box-wide queue (`queue_cancelled`). */
  onQueueCancelled?(info: ChatQueueCancelled): void;
  /** The turn finished; `content` is the full assistant message. */
  onCompleted?(content: string, sessionId: string): void;
  /** A terminal, user-safe error message from the stream. */
  onError?(message: string): void;
  /** The server took a message sent while this turn runs. */
  onInputAccepted?(input: { itemId: string; mode: ChatInputMode; text: string }): void;
  /** A steer was injected after the agent's current tool step. */
  onInputSteered?(itemId: string): void;
  /** A steer the turn finished before reading; it runs as the next turn. */
  onInputDeferred?(itemId: string): void;
  /** A queued message was removed before it started (optional `reason`/`text` on abort). */
  onInputRemoved?(itemId: string, info?: { text?: string; reason?: string }): void;
  /**
   * The server started the next turn itself (a queued message, a leftover
   * steer, or a Stop & send). Arrives before `done`; attach to `nextRunId`.
   */
  onRunChained?(chain: ChatRunChain): void;
  /**
   * The server dropped out mid-send (a restart): what the page is doing about
   * it, or null once the turn is flowing again (see {@link reconnectText}).
   */
  onReconnect?(state: ReconnectState | null): void;
}

/** `run.chained`: the follow-up turn the server started on its own. */
export interface ChatRunChain {
  nextRunId: string;
  itemId: string;
  /** Every pending item this turn delivers (a leftover steer merges several). */
  itemIds: string[];
  text: string;
  source: "queue" | "steer_leftover" | "interrupt";
}

/**
 * `POST /api/chat/stream` refused because a turn is already live on this
 * session (started elsewhere, or not yet seen by this page). Carries that
 * run's id so the caller can hand the message to it instead.
 */
export class TurnInProgressError extends Error {
  constructor(readonly runId: string) {
    super("A turn is already running in this conversation.");
    this.name = "TurnInProgressError";
  }
}

/** The run ended before the message reached it; send a normal turn instead. */
export class RunFinishedError extends Error {
  constructor() {
    super("The agent already finished that turn.");
    this.name = "RunFinishedError";
  }
}

function itemIdsOf(data: Record<string, unknown>): string[] {
  const ids = Array.isArray(data.item_ids)
    ? data.item_ids.filter((id): id is string => typeof id === "string" && id !== "")
    : [];
  const one = typeof data.item_id === "string" && data.item_id !== "" ? data.item_id : null;
  return one && !ids.includes(one) ? [one, ...ids] : ids;
}

const CHAIN_SOURCES: readonly ChatRunChain["source"][] = ["queue", "steer_leftover", "interrupt"];

/**
 * Recovering from the server dropping out (a deploy restarts agent-home and
 * the AI layer): `waiting` for it to answer again, `resending` a message that
 * never reached it, `reconnecting` to a reply that was already running.
 */
export type ReconnectState = "waiting" | "resending" | "reconnecting";

export function reconnectText(state: ReconnectState): string {
  if (state === "waiting") return "The server is restarting — your message will be resent when it is back…";
  if (state === "resending") return "Resending your message…";
  return "The connection dropped — reconnecting to the reply…";
}

/** Every {@link reconnectText}, so a caller clears only its own note. */
export const RECONNECT_NOTES: ReadonlySet<string> = new Set(
  (["waiting", "resending", "reconnecting"] as const).map(reconnectText),
);

/** The reply's stream was cut and its run is gone (e.g. the AI layer restarted). */
export const REPLY_LOST_TEXT =
  "The server restarted while the agent was replying. What was saved is shown — if the reply stops short, send “continue”.";

/** How long a send keeps waiting for a restarting server before giving up. */
export const RECONNECT_WINDOW_MS = 90_000;
const RETRY_STATUSES = new Set([502, 503, 504]);

function isNetworkError(err: unknown): boolean {
  return err instanceof TypeError;
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException("Aborted", "AbortError"));
    const t = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(t);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * Poll until the server answers again (any non-5xx) or `deadline` passes.
 * With a session, the probe is its `active` read, so the caller also learns
 * whether a turn is running there (e.g. the one the dropped send started).
 */
async function waitForServer(
  sessionId: string | null,
  profile: string | undefined,
  deadline: number,
  signal?: AbortSignal,
): Promise<{ up: boolean; runId: string | null }> {
  const url = sessionId
    ? `/api/chat/active?sessionId=${encodeURIComponent(sessionId)}` +
      (profile ? `&profile=${encodeURIComponent(profile)}` : "")
    : "/api/chat/profiles";
  for (let attempt = 0; ; attempt++) {
    await sleep(Math.min(1000 * 2 ** attempt, 4000), signal);
    try {
      const res = await fetch(url, { cache: "no-store", signal });
      if (res.status < 500) {
        if (!sessionId || !res.ok) return { up: true, runId: null };
        const body = (await res.json().catch(() => ({}))) as { runId?: string | null };
        return { up: true, runId: body.runId || null };
      }
    } catch (err) {
      if (!isNetworkError(err)) throw err;
    }
    if (Date.now() >= deadline) return { up: false, runId: null };
  }
}

/**
 * Re-attaching replays a run's events from its start. Wrap the handlers once
 * per turn so a replay only delivers what this page has not seen yet.
 */
function replayGuard(h: ChatStreamHandlers): ChatStreamHandlers {
  let text = 0;
  let thought = 0;
  let textPos = 0;
  let thoughtPos = 0;
  const seen = new Set<string>();
  const once = (key: string) => (seen.has(key) ? false : (seen.add(key), true));
  const tail = (chunk: string, pos: number, delivered: number) =>
    pos + chunk.length <= delivered ? "" : chunk.slice(Math.max(0, delivered - pos));
  return {
    ...h,
    onReconnect: undefined,
    onAccepted: (runId, sid) => {
      textPos = 0;
      thoughtPos = 0;
      h.onAccepted?.(runId, sid);
    },
    onDelta: (d) => {
      const out = tail(d, textPos, text);
      textPos += d.length;
      if (out) {
        text = textPos;
        h.onDelta?.(out);
      }
    },
    onReasoning: (r) => {
      const out = tail(r, thoughtPos, thought);
      thoughtPos += r.length;
      if (out) {
        thought = thoughtPos;
        h.onReasoning?.(out);
      }
    },
    onToolStart: (t) => {
      if (!t.id || once(`ts:${t.id}`)) h.onToolStart?.(t);
    },
    onToolComplete: (t) => {
      if (!t.id || once(`tc:${t.id}`)) h.onToolComplete?.(t);
    },
    onApproval: (req) => {
      if (once(`ap:${req.runId}:${req.command ?? ""}:${req.patternKey ?? ""}:${req.toolName ?? ""}`)) {
        h.onApproval?.(req);
      }
    },
    onSecretRequest: (req) => {
      if (once(`sr:${req.requestId}`)) h.onSecretRequest?.(req);
    },
    onCancelled: () => {
      if (once("cancelled")) h.onCancelled?.();
    },
    onQueueCancelled: (info) => {
      if (once("queue_cancelled")) h.onQueueCancelled?.(info);
    },
    onError: (m) => {
      if (once(`err:${m}`)) h.onError?.(m);
    },
    onInputAccepted: (i) => {
      if (once(`ia:${i.itemId}`)) h.onInputAccepted?.(i);
    },
    onInputSteered: (id) => {
      if (once(`is:${id}`)) h.onInputSteered?.(id);
    },
    onInputDeferred: (id) => {
      if (once(`id:${id}`)) h.onInputDeferred?.(id);
    },
    onInputRemoved: (id, info) => {
      if (once(`ir:${id}`)) h.onInputRemoved?.(id, info);
    },
    onRunChained: (c) => {
      if (once(`rc:${c.nextRunId}`)) h.onRunChained?.(c);
    },
  };
}

/** A tool lifecycle event (id + name only — args/results stay server-side). */
export interface ChatToolEvent {
  id: string;
  name: string;
}

export interface ChatStreamParams {
  sessionId: string | null;
  message: string;
  attachments: ChatAttachment[];
  signal?: AbortSignal;
  /**
   * Which profile answers this turn (FG-28). The whole turn runs under that
   * profile's `HERMES_HOME` — its SOUL, config, skills, memory and
   * credentials — so omitting it here would run the default brain and file the
   * reply in the selected profile's history.
   */
  profile?: string;
  /**
   * Project chat: the turn joins this project's chat timeline, and the server
   * puts the project context / catch-up at the top of this same user turn.
   */
  projectSlug?: string;
}

/** One parsed SSE frame. Exported: the projects run activity stream is the
 * same wire format read by a different consumer. */
export interface StreamFrame {
  event: string;
  data: Record<string, unknown>;
}

/** Parse one SSE block (`event:`/`data:` lines) into a frame, or null. */
function parseFrame(block: string): StreamFrame | null {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }
  if (dataLines.length === 0) return null;
  try {
    return { event, data: JSON.parse(dataLines.join("\n")) as Record<string, unknown> };
  } catch {
    return null;
  }
}

function str(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * Read a `secret.request` frame (FG-37). Null when it lacks a request id or a
 * name, so a malformed frame never opens a popup that cannot be answered.
 */
export function parseSecretRequest(data: Record<string, unknown>): ChatSecretRequest | null {
  const requestId = str(data.request_id)?.trim() ?? "";
  const name = str(data.name)?.trim() ?? "";
  if (!requestId || !name) return null;
  const expires = typeof data.expires_at === "number" && Number.isFinite(data.expires_at)
    ? data.expires_at
    : null;
  return {
    requestId,
    messageId: str(data.message_id),
    name,
    label: str(data.label)?.trim() || name,
    purpose: str(data.purpose)?.trim() ?? "",
    kind: data.kind === "password" ? "password" : "secret",
    username: str(data.username) || null,
    expiresAt: expires,
  };
}

function postTurn(params: ChatStreamParams): Promise<Response> {
  return fetch("/api/chat/stream", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      sessionId: params.sessionId,
      message: params.message,
      attachments: params.attachments,
      profile: params.profile,
      projectSlug: params.projectSlug,
      uiContext: chatContextLine(formatUiContext(getUiContext()), getUiContext()?.path ?? null, getChatDataSource()) ?? undefined,
    }),
    signal: params.signal,
  });
}

function postAttach(params: {
  sessionId: string;
  runId: string;
  signal?: AbortSignal;
  profile?: string;
}): Promise<Response> {
  return fetch("/api/chat/attach", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      sessionId: params.sessionId,
      runId: params.runId,
      ...(params.profile ? { profile: params.profile } : {}),
    }),
    signal: params.signal,
  });
}

/**
 * Send one turn and stream the reply. Resolves to the session id the turn
 * landed on (a new conversation is created server-side when `sessionId` is
 * null). Rejects on transport failure; stream-level errors are delivered via
 * `onError`.
 *
 * A server restart is ridden out for up to {@link RECONNECT_WINDOW_MS}: a
 * send that never reached the server is resent once it answers again, and a
 * reply whose stream was cut is re-attached. `onReconnect` reports each step.
 * `interrupted` means the reply's run was gone by then; the caller should
 * reload the transcript.
 */
export async function streamChatTurn(
  params: ChatStreamParams,
  handlers: ChatStreamHandlers,
): Promise<{ sessionId: string; interrupted?: boolean }> {
  const guarded = replayGuard(handlers);
  const deadline = Date.now() + RECONNECT_WINDOW_MS;
  let reconnecting = false;
  const report = (state: ReconnectState | null) => {
    if (state === null && !reconnecting) return;
    reconnecting = state !== null;
    handlers.onReconnect?.(state);
  };
  let res: Response | null = null;
  for (;;) {
    let failure: unknown = null;
    try {
      res = await postTurn(params);
      if (!RETRY_STATUSES.has(res.status)) break;
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      failure = err;
      res = null;
    }
    if (Date.now() >= deadline) {
      report(null);
      if (failure) throw failure;
      break;
    }
    report("waiting");
    const server = await waitForServer(params.sessionId, params.profile, deadline, params.signal);
    if (!server.up) {
      report(null);
      if (failure) throw failure;
      break;
    }
    if (server.runId && params.sessionId) {
      // The send did reach the server before the connection dropped: follow
      // that reply instead of sending the message twice.
      report("reconnecting");
      return followRun(params.sessionId, server.runId, params, guarded, report);
    }
    report("resending");
  }

  if (!res || !res.ok || !res.body) {
    report(null);
    let detail = "The message could not be sent.";
    try {
      const body = (await res!.json()) as { detail?: string; runId?: string };
      if (res!.status === 409 && body.runId) throw new TurnInProgressError(body.runId);
      if (body.detail) detail = body.detail;
    } catch (err) {
      if (err instanceof TurnInProgressError) throw err;
      // Non-JSON error body — keep the generic message.
    }
    throw new Error(detail);
  }

  report(null);
  const sessionId = res.headers.get("x-hermes-session-id") || params.sessionId || "";
  let runId = "";
  let sid = sessionId;
  const tracked: ChatStreamHandlers = {
    ...guarded,
    onAccepted: (r, s) => {
      runId = r || runId;
      if (s) sid = s;
      guarded.onAccepted?.(r, s);
    },
  };
  try {
    const { completedContent, landedSessionId } = await consumeStream(res, tracked, sessionId);
    handlers.onCompleted?.(completedContent, landedSessionId);
    return { sessionId: landedSessionId };
  } catch (err) {
    if (!isNetworkError(err) || !runId || !sid) throw err;
  }
  report("reconnecting");
  return followRun(sid, runId, params, guarded, report);
}

/**
 * After a dropped connection: wait for the server, then re-attach to `runId`.
 * A run that is gone by then (finished or killed by the restart) resolves
 * `interrupted` so the caller reloads what was saved.
 */
async function followRun(
  sessionId: string,
  runId: string,
  params: ChatStreamParams,
  handlers: ChatStreamHandlers,
  report: (state: ReconnectState | null) => void,
): Promise<{ sessionId: string; interrupted?: boolean }> {
  const deadline = Date.now() + RECONNECT_WINDOW_MS;
  for (;;) {
    const server = await waitForServer(sessionId, params.profile, deadline, params.signal);
    if (!server.up || server.runId !== runId) break;
    let res: Response;
    try {
      res = await postAttach({ sessionId, runId, signal: params.signal, profile: params.profile });
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      continue;
    }
    if (!res.ok || !res.body) break;
    report(null);
    try {
      const { completedContent, landedSessionId } = await consumeStream(res, handlers, sessionId);
      handlers.onCompleted?.(completedContent, landedSessionId);
      return { sessionId: landedSessionId };
    } catch (err) {
      if (!isNetworkError(err)) throw err;
      report("reconnecting");
    }
    if (Date.now() >= deadline) break;
  }
  report(null);
  handlers.onError?.(REPLY_LOST_TEXT);
  return { sessionId, interrupted: true };
}

/**
 * Re-attach to an in-flight turn after a reload: the BFF replays the turn's
 * buffered events and then tails it live, so the page resumes streaming
 * instead of waiting for the transcript to catch up.
 */
export async function attachChatStream(
  params: { sessionId: string; runId: string; signal?: AbortSignal; profile?: string },
  handlers: ChatStreamHandlers,
): Promise<void> {
  const res = await postAttach(params);
  if (!res.ok || !res.body) {
    throw new Error("That run can no longer be attached.");
  }
  const { completedContent, landedSessionId } = await consumeStream(
    res,
    handlers,
    params.sessionId,
  );
  handlers.onCompleted?.(completedContent, landedSessionId);
}

/** Read SSE frames off a proxied turn stream and dispatch them. */
async function consumeStream(
  res: Response,
  handlers: ChatStreamHandlers,
  initialSessionId: string,
): Promise<{ completedContent: string; landedSessionId: string }> {
  let completedContent = "";
  let landedSessionId = initialSessionId;

  const dispatch = (frame: StreamFrame): void => {
    const { event, data } = frame;
    if (event === "run.accepted") {
      handlers.onAccepted?.(str(data.run_id) ?? "", str(data.session_id) ?? "");
    } else if (event === "assistant.delta") {
      const delta = str(data.delta);
      if (delta) handlers.onDelta?.(delta);
    } else if (event === "reasoning.delta") {
      const text = str(data.text);
      if (text) handlers.onReasoning?.(text);
    } else if (event === "tool.start") {
      handlers.onToolStart?.({
        id: str(data.tool_id) ?? "",
        name: str(data.name) ?? "tool",
      });
    } else if (event === "tool.complete") {
      handlers.onToolComplete?.({
        id: str(data.tool_id) ?? "",
        name: str(data.name) ?? "tool",
      });
    } else if (event === "approval.request") {
      handlers.onApproval?.({
        runId: str(data.run_id) ?? "",
        toolName: str(data.tool_name),
        command: str(data.command),
        description: str(data.description),
        patternKey: str(data.pattern_key),
        choices: Array.isArray(data.choices)
          ? (data.choices.filter((c) => typeof c === "string") as string[])
          : ["once", "deny"],
      });
    } else if (event === "secret.request") {
      const req = parseSecretRequest(data);
      if (req) handlers.onSecretRequest?.(req);
    } else if (event === "run.cancelled") {
      handlers.onCancelled?.();
    } else if (event === "queued") {
      const position = num(data.position);
      if (position !== null && position >= 1) {
        const ahead = num(data.ahead) ?? Math.max(0, position - 1);
        const waiting = num(data.waiting) ?? position;
        const capacity = num(data.capacity) ?? 4;
        handlers.onQueued?.({ position, ahead, waiting, capacity });
      }
    } else if (event === "queue_started") {
      handlers.onQueueStarted?.();
    } else if (event === "queue_cancelled") {
      const rawBy = str(data.by);
      const by: "admin" | "user" = rawBy === "user" ? "user" : "admin";
      const message =
        str(data.message) ??
        (by === "admin"
          ? "An admin cancelled this request while it was waiting."
          : "Cancelled while waiting in the queue.");
      handlers.onQueueCancelled?.({ by, message });
    } else if (event === "assistant.completed") {
      completedContent = str(data.content) ?? completedContent;
    } else if (event === "run.completed") {
      landedSessionId = str(data.session_id) ?? landedSessionId;
    } else if (event === "error") {
      handlers.onError?.(str(data.message) ?? "The turn failed.");
      // An error about a pending item means it will never run.
      for (const itemId of itemIdsOf(data)) handlers.onInputRemoved?.(itemId);
    } else if (event === "input.accepted") {
      const itemId = str(data.item_id);
      const mode = data.mode;
      if (itemId && isInputMode(mode)) {
        handlers.onInputAccepted?.({ itemId, mode, text: str(data.text) ?? "" });
      }
    } else if (event === "input.steered") {
      const itemId = str(data.item_id);
      if (itemId) handlers.onInputSteered?.(itemId);
    } else if (event === "input.deferred") {
      const itemId = str(data.item_id);
      if (itemId) handlers.onInputDeferred?.(itemId);
    } else if (event === "input.removed") {
      const itemId = str(data.item_id);
      if (itemId) {
        const text = str(data.text);
        const reason = str(data.reason);
        handlers.onInputRemoved?.(
          itemId,
          text !== undefined || reason !== undefined ? { text, reason } : undefined,
        );
      }
    } else if (event === "run.chained") {
      const nextRunId = str(data.next_run_id);
      const source = str(data.source) as ChatRunChain["source"] | undefined;
      if (nextRunId) {
        handlers.onRunChained?.({
          nextRunId,
          itemId: str(data.item_id) ?? "",
          itemIds: itemIdsOf(data),
          text: str(data.text) ?? "",
          source: source && CHAIN_SOURCES.includes(source) ? source : "queue",
        });
      }
    }
  };

  await readSseFrames(res, dispatch);

  return { completedContent, landedSessionId };
}

/**
 * Stop an in-flight turn. Aborting the fetch only detaches this browser —
 * the server-side turn keeps running (by design, so a closed tab does not
 * lose work) — so Stop asks the server to interrupt the agent. The open
 * stream then receives `run.cancelled` and the normal completion frames with
 * whatever was produced so far. Rejects when the run is unknown/unreachable.
 */
export async function cancelChatTurn(params: {
  sessionId: string;
  runId: string;
  profile?: string;
}): Promise<void> {
  const res = await fetch("/api/chat/cancel", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      sessionId: params.sessionId,
      runId: params.runId,
      profile: params.profile,
    }),
  });
  if (!res.ok) {
    let detail = "The agent could not be stopped.";
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Non-JSON error body — keep the generic message.
    }
    throw new Error(detail);
  }
}

async function errorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: string };
    return body.detail || fallback;
  } catch {
    return fallback;
  }
}

/**
 * Send a message to a turn that is still running (`mode` says how it is
 * delivered). Resolves with the server's item id and initial status; rejects
 * with {@link RunFinishedError} when the run already ended.
 */
export async function steerChatTurn(params: {
  sessionId: string;
  runId: string;
  text: string;
  mode: ChatInputMode;
  profile?: string;
}): Promise<{ itemId: string; mode: ChatInputMode; status: "pending" | "queued" }> {
  const res = await fetch("/api/chat/steer", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      sessionId: params.sessionId,
      runId: params.runId,
      text: params.text,
      mode: params.mode,
      profile: params.profile,
    }),
  });
  if (!res.ok) {
    const detail = await errorDetail(res, "The message could not be sent.");
    if (res.status === 409 && detail === "run_finished") throw new RunFinishedError();
    throw new Error(detail);
  }
  const body = (await res.json()) as {
    item_id?: string;
    mode?: ChatInputMode;
    status?: "pending" | "queued";
  };
  return {
    itemId: body.item_id ?? "",
    mode: body.mode ?? params.mode,
    status: body.status ?? (params.mode === "steer" ? "pending" : "queued"),
  };
}

/** Remove a queued message before it starts; resolves whether it was removed. */
export async function removeQueuedInput(params: {
  sessionId: string;
  runId: string;
  itemId: string;
  profile?: string;
}): Promise<boolean> {
  const res = await fetch("/api/chat/queue/remove", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      sessionId: params.sessionId,
      runId: params.runId,
      itemId: params.itemId,
      profile: params.profile,
    }),
  });
  if (!res.ok) throw new Error(await errorDetail(res, "That message could not be removed."));
  const body = (await res.json()) as { removed?: boolean };
  return Boolean(body.removed);
}

/**
 * Read an SSE response frame by frame until the stream ends. Shared by the
 * chat turn reader and the projects run activity reader — one parser, so a
 * keepalive comment or a split frame is handled the same way on both.
 */
export async function readSseFrames(
  res: Response,
  onFrame: (frame: StreamFrame) => void,
): Promise<void> {
  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep = buffer.indexOf("\n\n");
    while (sep !== -1) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      if (block.trim() && !block.startsWith(":")) {
        const frame = parseFrame(block);
        if (frame) onFrame(frame);
      }
      sep = buffer.indexOf("\n\n");
    }
  }
}
