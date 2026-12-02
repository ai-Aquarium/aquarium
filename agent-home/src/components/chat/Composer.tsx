"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { SecretRequestModal } from "@/components/chat/SecretRequestModal";
import { ActionButton } from "@/components/ui/ActionButton";
import { ChevronDownIcon, ChevronUpIcon, LockIcon } from "@/components/ui/icons";
import { useT } from "@/i18n";
import { useAction } from "@/lib/use-action";

import { dockComposer } from "@/lib/chat/composer-dock";
import { takePendingAttachments } from "@/lib/chat/pending-attachments";
import { detectSecret, removeSecret, suggestedSecretName } from "@/lib/chat/secret-detect";
import { insertSecretRef, saveVolunteeredSecret } from "@/lib/chat/secret-prompt";
import { parseJsonObject, uploadFailureMessage } from "@/lib/chat/upload-error";
import { formatUploadLimit, UPLOAD_WARN_BYTES } from "@/lib/chat/upload-limit";
import { uploadLimitBytes } from "@/lib/chat/upload-limit-client";
import type { ChatAttachment, ChatInputMode, ChatSendResult, PendingChatInput } from "@/types";

/** Text handed to a mounted composer; a new `seq` puts `text` in the field again. */
export interface ComposerDraft {
  text: string;
  seq: number;
  /** Add below what is already typed (a quote, a picked option) instead of replacing it. */
  append?: boolean;
}

/** The person's own Minimize choice, kept per browser. */
const MINIMIZED_KEY = "aquarium.composer.minimized";

function rememberMinimized(on: boolean) {
  try {
    window.localStorage.setItem(MINIMIZED_KEY, on ? "1" : "0");
  } catch {
    // Storage blocked (private mode): the choice lasts for this page only.
  }
}

/** Smallest limit Settings → Uploads allows: smaller files skip the lookup. */
const MIN_LIMIT_BYTES = 1024 * 1024;

/** The Send split button's modes while the agent works, in menu order. */
const INPUT_MODES: { mode: ChatInputMode; label: string; hint: string; enter: string }[] = [
  {
    mode: "steer",
    label: "Steer",
    hint: "Agent reads it after its current step and changes course",
    enter: "Enter steers",
  },
  {
    mode: "queue",
    label: "Queue",
    hint: "Runs as the next turn when this one finishes",
    enter: "Enter queues",
  },
  {
    mode: "interrupt",
    label: "Stop & send",
    hint: "Stops now and starts this message",
    enter: "Enter stops & sends",
  },
];

function modeInfo(mode: ChatInputMode) {
  return INPUT_MODES.find((m) => m.mode === mode) ?? INPUT_MODES[0];
}

function ModeIcon({ mode }: { mode: ChatInputMode }) {
  if (mode === "interrupt") {
    return <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-[2px] bg-current" />;
  }
  return <span aria-hidden="true">{mode === "queue" ? "◷" : "↪"}</span>;
}

/** One chip's wording: what will happen to a message sent while working. */
function chipText(p: PendingChatInput): { label: string; suffix: string | null } {
  if (p.mode === "queue") return { label: "Queued next", suffix: null };
  if (p.mode === "interrupt") return { label: "Stop & send", suffix: "starts once the agent stops" };
  if (p.status === "delivered") return { label: "Delivered ✓", suffix: null };
  return {
    label: "Steer",
    suffix: p.status === "deferred" ? "will run next" : "will be read after the current step",
  };
}

/**
 * Messages sent while the agent works that have not reached the model yet.
 * Queued ones can still be taken back (✕) until they start.
 */
function PendingInputs({
  pending,
  onRemove,
}: {
  pending: PendingChatInput[];
  onRemove?: (itemId: string) => void;
}) {
  if (pending.length === 0) return null;
  return (
    <ul data-component="PendingInputs" aria-label="Sent while working" className="mb-2 flex flex-col items-start gap-1.5">
      {pending.map((p) => {
        const { label, suffix } = chipText(p);
        return (
          <li
            key={p.itemId}
            data-mode={p.mode}
            data-status={p.status}
            className="flex max-w-full items-center gap-1.5 rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-1 text-xs"
          >
            <span className="shrink-0 text-[var(--color-muted)]">
              <ModeIcon mode={p.mode} />
            </span>
            <span className="shrink-0 font-semibold">{label}</span>
            <span className="min-w-0 truncate text-[var(--color-muted)]">
              “{p.text}”{suffix ? ` · ${suffix}` : ""}
            </span>
            {p.mode === "queue" && onRemove ? (
              <button
                type="button"
                aria-label={`Remove queued message: ${p.text}`}
                title="Remove from the queue"
                onClick={() => onRemove(p.itemId)}
                className="shrink-0 px-0.5 text-[var(--color-muted)]"
              >
                ✕
              </button>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

/**
 * The message composer: an auto-clearing text field, an optional attach button
 * (present only when Storage is configured on the box), and a send button.
 * Uploads route through the `agent-home` BFF so the browser never holds a
 * storage key; attachment chips are included on the next send.
 */
/** The composer card: the input on its own row, the actions on one row below it. */
const CARD =
  "relative rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-2 transition-colors focus-within:border-[var(--color-accent)]";
/** The lead chat panel's card sits on the panel's surface, so it takes the page colour. */
const PANEL_CARD =
  "relative rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)] p-1.5 transition-colors focus-within:border-[var(--color-accent)]";
/**
 * Three lines tall (20px lines + padding), growing to about eight before it
 * scrolls — never past 40% of the visible height above a phone keyboard.
 */
const TEXTAREA =
  "block min-h-[72px] max-h-[min(172px,calc(var(--vv-height,100dvh)*0.4))] w-full resize-none overflow-y-auto bg-transparent px-2 py-1.5 text-sm leading-5 focus:outline-none";

function SendArrowIcon() {
  return (
    <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none">
      <path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Composer({
  sending,
  storageEnabled,
  sessionId,
  onSend,
  onStop,
  stopping = false,
  initialText = "",
  draft,
  launcherClearance = true,
  pending = [],
  onRemovePending,
  narrow = false,
  tall = false,
  onMenuOpenChange,
  onTextChange,
}: {
  sending: boolean;
  /** A Stop was requested and the server is winding the turn down. */
  stopping?: boolean;
  storageEnabled: boolean;
  sessionId: string | null;
  /** Pre-filled text (a deep link's `?draft=`); the user still presses send. */
  initialText?: string;
  /**
   * Text handed over after mount (the project page's "Discuss in chat"):
   * each new `seq` replaces the field and focuses it; the user still sends.
   */
  draft?: ComposerDraft;
  /**
   * Resolves `false` when the message never reached the agent (a transport
   * failure, not a mid-turn error) — the composer then puts the draft and
   * its attachments back so nothing is lost to a flaky network. Any other
   * resolution (void/true/undefined) leaves the field cleared.
   * `"attachments_kept"` means the text was delivered but the files were
   * not (a running turn takes text only): the files go back into the box.
   */
  onSend: (
    text: string,
    attachments: ChatAttachment[],
    /** Set only while the agent works: how the message reaches the running turn. */
    mode?: ChatInputMode,
  ) => void | Promise<ChatSendResult | void> | ChatSendResult;
  /** Cancel the in-flight turn for the conversation on screen. */
  onStop?: () => void;
  /**
   * Left margin that keeps the composer clear of the left-edge Coral
   * launcher. Off where the layout already clears it (the landing dock).
   */
  launcherClearance?: boolean | "desktop";
  /** Messages sent while the agent works that it has not read yet (chips). */
  pending?: PendingChatInput[];
  /** Take back a queued message before it starts. */
  onRemovePending?: (itemId: string) => void;
  /**
   * The composer sits in a narrow panel (the lead chat): compact actions, no
   * status hint, and Stop shows its icon only at every screen width.
   */
  narrow?: boolean;
  /** The mode menu opened or closed (the host may need to lift itself too). */
  onMenuOpenChange?: (open: boolean) => void;
  /** Below `lg` (the chat page): touch-sized (44px) actions. */
  tall?: boolean;
  /** The field's text changed (the project chat carries it across profiles). */
  onTextChange?: (text: string) => void;
}) {
  const [text, setText] = useState(initialText);
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [oversizeFiles, setOversizeFiles] = useState<File[] | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const textRef = useRef<HTMLTextAreaElement | null>(null);
  // A handed-over draft replaces the field once per `seq` (state adjusted
  // during render), then the field takes focus.
  const [draftSeen, setDraftSeen] = useState<number | undefined>(undefined);
  // Minimized by hand (kept per browser), or on its own while the agent
  // replies to a prompt sent from here, until the reply ends or it is opened.
  const [pinnedMinimized, setPinnedMinimized] = useState(false);
  const [justSent, setJustSent] = useState(false);
  const [autoMinimized, setAutoMinimized] = useState(false);
  const [turnSeen, setTurnSeen] = useState(sending);
  if (turnSeen !== sending) {
    setTurnSeen(sending);
    setAutoMinimized(sending && justSent);
    setJustSent(false);
  }
  if (draft && draft.seq !== draftSeen) {
    setDraftSeen(draft.seq);
    setPinnedMinimized(false);
    setAutoMinimized(false);
    setText(draft.append && text.trim() ? `${text.trimEnd()}\n\n${draft.text}` : draft.text);
  }
  useEffect(() => {
    onTextChange?.(text);
  }, [text, onTextChange]);
  const draftSeq = draft?.seq;
  useEffect(() => {
    if (draftSeq != null) textRef.current?.focus();
  }, [draftSeq]);
  const ts = useT("secretPrompt");
  // FG-37: the "share a secret" popup (lock button, or text moved out of the box).
  const [secretBox, setSecretBox] = useState<{
    name: string;
    value: string;
    insertAt: number;
  } | null>(null);
  const [keptAsText, setKeptAsText] = useState<string | null>(null);
  const detected = useMemo(() => detectSecret(text), [text]);
  const secretWarning = detected && detected.value !== keptAsText ? detected : null;

  function openSecretBox() {
    const at = textRef.current?.selectionStart ?? text.length;
    setSecretBox({ name: "", value: "", insertAt: at });
  }

  function moveSecretToBox() {
    if (!secretWarning) return;
    setText(removeSecret(text, secretWarning));
    setSecretBox({
      name: suggestedSecretName(secretWarning.kind),
      value: secretWarning.value,
      insertAt: secretWarning.start,
    });
  }

  // A prefilled or handed-over draft (e.g. after a profile switch) starts open.
  const openOnMount = useRef(Boolean(initialText || draft?.text));
  useEffect(() => {
    if (openOnMount.current) return;
    queueMicrotask(() => {
      try {
        if (window.localStorage.getItem(MINIMIZED_KEY) === "1") setPinnedMinimized(true);
      } catch {
        // Storage blocked: start open.
      }
    });
  }, []);

  // A file sent here from Files → Browse ("Ask the agent about this file").
  // Read after mount (sessionStorage is browser-only, so not in the initial
  // state: the server render must match the first client render).
  useEffect(() => {
    queueMicrotask(() => {
      const pending = takePendingAttachments();
      if (pending.length > 0) setAttachments((prev) => [...prev, ...pending]);
    });
  }, []);

  // Grow the input to fit its content (from three rows) up to a max height,
  // then let it scroll. Runs on every text change and after clearing on send.
  useLayoutEffect(() => {
    const el = textRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  const [mode, setMode] = useState<ChatInputMode>("steer");
  const [menuOpen, setMenuOpen] = useState(false);
  const splitRef = useRef<HTMLDivElement | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);

  // Keep the floating lead-chat launcher off the Send controls.
  useEffect(() => (rootRef.current ? dockComposer(rootRef.current) : undefined), []);

  // While the agent works a message goes to the running turn, which takes
  // text only — attachments stay in the box for the next normal turn.
  const attachmentsWait = sending && attachments.length > 0;
  const menuShown = sending && menuOpen;
  useEffect(() => onMenuOpenChange?.(menuShown), [menuShown, onMenuOpenChange]);
  // The left-edge launcher sits beside the composer on desktop; on a phone
  // (and always in a narrow panel) the input takes the full width and the
  // reserve moves onto the action row below it.
  const reserve = launcherClearance === "desktop"
    ? " lg:ml-14"
    : launcherClearance
    ? narrow
      ? ""
      : " ml-14 max-sm:ml-0"
    : "";
  const actionReserve =
    launcherClearance === true ? (narrow ? " ml-14" : " max-sm:ml-14") : "";
  // Touch-sized (44px) actions on a phone, and on the chat page below lg.
  const actionHeight = narrow ? "h-9" : `h-10 max-sm:h-11${tall ? " max-lg:h-11" : ""}`;
  const iconButton = `flex shrink-0 items-center justify-center rounded-lg border border-[var(--color-border)] text-[var(--color-muted)] transition-colors hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] ${
    narrow ? "h-9 w-9" : `h-10 w-10 max-sm:h-11 max-sm:w-11${tall ? " max-lg:h-11 max-lg:w-11" : ""}`
  }`;
  const canSend =
    !uploading &&
    (sending ? text.trim() !== "" : text.trim() !== "" || attachments.length > 0);

  const minimized =
    !secretWarning &&
    !secretBox &&
    !oversizeFiles &&
    !uploadError &&
    (pinnedMinimized || (autoMinimized && sending && text === "" && attachments.length === 0));
  const focusAfterExpand = useRef<string | null>(null);
  function expand(typed = "") {
    setPinnedMinimized(false);
    rememberMinimized(false);
    setAutoMinimized(false);
    if (typed) setText((cur) => cur + typed);
    focusAfterExpand.current = typed;
  }
  function minimize() {
    setMenuOpen(false);
    setPinnedMinimized(true);
    rememberMinimized(true);
  }
  useEffect(() => {
    if (minimized || focusAfterExpand.current === null) return;
    focusAfterExpand.current = null;
    const el = textRef.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [minimized]);

  // Close the mode menu on Escape or a press outside it.
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    const onDown = (e: MouseEvent) => {
      if (splitRef.current && !splitRef.current.contains(e.target as Node)) setMenuOpen(false);
    };
    window.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [menuOpen]);

  // A normal send hands the turn to the host and resolves when the whole
  // turn ends — far too late to hold the send lock, since the box must take
  // a steer while the agent works. Instead the hand-off holds it until the
  // host reports `sending` (or the turn fails to start).
  const handoffRef = useRef(false);
  useEffect(() => {
    if (sending) handoffRef.current = false;
  }, [sending]);

  async function submit() {
    if (!canSend || handoffRef.current) return;
    const sent = text.trim();
    const sentAttachments = sending ? [] : attachments;
    setText("");
    setMenuOpen(false);
    // The turn never started — the error line names why; give the draft
    // back (unless the user already typed something new) so they retry
    // instead of retyping.
    const restore = (ok: ChatSendResult | void) => {
      if (ok === "attachments_kept") {
        if (sentAttachments.length > 0) setAttachments((cur) => [...sentAttachments, ...cur]);
        return;
      }
      if (ok !== false) return;
      setText((cur) => (cur === "" ? sent : cur));
      if (sentAttachments.length > 0) setAttachments(sentAttachments);
    };
    if (sending) {
      // Stop & send is a one-off; the next message steers again.
      // Files in the box are not sent; they wait for the next normal turn.
      if (mode === "interrupt") setMode("steer");
      void Promise.resolve(onSend(sent, [], mode)).then(restore, () => restore(false));
      return;
    }
    setAttachments([]);
    setJustSent(true);
    handoffRef.current = true;
    void Promise.resolve(onSend(sent, sentAttachments))
      .then(restore, () => restore(false))
      .finally(() => {
        handoffRef.current = false;
        setJustSent(false);
      });
  }

  // Enter and the Send button share one lock, so a double Enter (or Enter
  // then a click) before the cleared box renders cannot send the text twice.
  const { run: sendOnce } = useAction(submit);

  async function pickFiles(files: File[]) {
    setUploadError(null);
    if (files.some((f) => f.size > MIN_LIMIT_BYTES)) {
      const limit = await uploadLimitBytes();
      const tooBig = limit === null ? [] : files.filter((f) => f.size > limit);
      if (limit !== null && tooBig.length > 0) {
        setUploadError(
          `${tooBig.map((f) => f.name).join(", ")}: over the ${formatUploadLimit(limit)} upload limit.`,
        );
        if (fileRef.current) fileRef.current.value = "";
        return;
      }
    }
    const oversize = files.filter((f) => f.size > UPLOAD_WARN_BYTES);
    if (oversize.length > 0) {
      // Advisory gate: the user confirms oversized files rather than being
      // refused — the server enforces whatever real cap the backend has.
      setOversizeFiles(files);
      return;
    }
    void upload(files);
  }

  async function upload(files: File[]) {
    setUploadError(null);
    setOversizeFiles(null);
    setUploading(true);
    try {
      for (const file of files) {
        const form = new FormData();
        form.set("file", file);
        if (sessionId) form.set("sessionId", sessionId);
        let res: Response;
        let text: string;
        try {
          res = await fetch("/api/chat/upload", { method: "POST", body: form });
          text = await res.text();
        } catch (err) {
          const why = err instanceof Error && err.message ? ` (${err.message})` : "";
          throw new Error(`${file.name}: Upload failed: the server could not be reached${why}.`);
        }
        const body = res.ok ? parseJsonObject<ChatAttachment>(text) : null;
        if (!res.ok || !body?.path) {
          throw new Error(uploadFailureMessage(file.name, res.status, text));
        }
        setAttachments((prev) => [...prev, body]);
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  const stopButton = (
  <ActionButton
    key="stop"
    onAction={() => onStop?.()}
    busy={stopping}
    busyLabel="Stopping…"
    aria-label={stopping ? "Stopping the agent" : "Stop the agent"}
    title={stopping ? "Stopping the agent" : "Stop the agent"}
    className={`ml-auto flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-red-600 text-sm font-semibold text-white disabled:opacity-60 ${actionHeight} ${
      narrow ? "px-3" : "px-4 max-sm:min-w-11 max-sm:px-3"
    }`}
  >
    <span aria-hidden="true" className="h-3 w-3 rounded-[3px] bg-white" />
    <span className={narrow ? "sr-only" : "max-sm:sr-only"}>Stop</span>
  </ActionButton>
  );

  return (
    <div
      ref={rootRef}
      data-component="Composer"
      // Lift the open mode menu (and its phone backdrop) above the floating launchers.
      className={`${
        narrow ? "relative" : "sticky bottom-0 mt-3 bg-[var(--color-bg)] pt-2"
      }${reserve}${menuShown ? " z-[70]" : ""}`}
      style={{ bottom: "var(--safe-bottom)" }}
    >
      {sending ? <PendingInputs pending={pending} onRemove={onRemovePending} /> : null}
      {attachments.length > 0 ? (
        <div className="mb-2 flex flex-wrap gap-2">
          {attachments.map((a) => (
            <span
              key={a.path}
              className="flex items-center gap-1 rounded-lg bg-[var(--color-surface-2)] px-2 py-1 text-xs"
            >
              {a.name}
              <button
                type="button"
                aria-label={`Remove ${a.name}`}
                onClick={() =>
                  setAttachments((prev) => prev.filter((x) => x.path !== a.path))
                }
                className="text-[var(--color-muted)]"
              >
                ×
              </button>
            </span>
          ))}
        </div>
      ) : null}
      {attachmentsWait ? (
        <p className="mb-2 text-xs text-[var(--color-muted)]">
          Messages sent now go to the running turn as text; attachments go with your next prompt
          once the agent finishes.
        </p>
      ) : null}
      {uploadError ? (
        <p className="mb-2 text-xs text-[var(--color-danger)]">{uploadError}</p>
      ) : null}
      {secretWarning ? (
        <div
          data-component="SecretPasteWarning"
          role="alert"
          className="mb-2 rounded-xl border border-[var(--color-danger)] bg-[var(--color-surface-2)] px-3 py-2 text-xs"
        >
          <p className="flex items-start gap-1.5 text-[var(--color-fg)]">
            <LockIcon className="mt-px text-[var(--color-danger)]" size={14} />
            {ts("composer.detected", { kind: ts(`composer.kind.${secretWarning.kind}`) })}
          </p>
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              onClick={moveSecretToBox}
              className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 font-medium text-[var(--color-accent-fg)]"
            >
              {ts("composer.move")}
            </button>
            <button
              type="button"
              onClick={() => setKeptAsText(secretWarning.value)}
              className="rounded-lg border border-[var(--color-border)] px-3 py-1.5"
            >
              {ts("composer.dismiss")}
            </button>
          </div>
        </div>
      ) : null}
      {secretBox ? (
        <SecretRequestModal
          mode="save"
          initialName={secretBox.name}
          initialValue={secretBox.value}
          onSubmit={async (values, name) => {
            // The modal holds its own copy; drop ours before the network call.
            setSecretBox((cur) => (cur ? { ...cur, value: "" } : cur));
            await saveVolunteeredSecret(name, values.value ?? "");
            const at = secretBox.insertAt;
            setSecretBox(null);
            setText((cur) => insertSecretRef(cur, at, name));
            textRef.current?.focus();
          }}
          onDismiss={() => setSecretBox(null)}
        />
      ) : null}
      {oversizeFiles ? (
        <div
          data-component="OversizeConfirm"
          className="mb-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2 text-xs"
        >
          <p className="text-[var(--color-muted)]">
            {oversizeFiles.filter((f) => f.size > UPLOAD_WARN_BYTES).length === 1
              ? `${oversizeFiles.find((f) => f.size > UPLOAD_WARN_BYTES)?.name} is over 100 MB — it may take a while to upload.`
              : `${oversizeFiles.filter((f) => f.size > UPLOAD_WARN_BYTES).length} files are over 100 MB — they may take a while to upload.`}
          </p>
          <div className="mt-2 flex gap-2">
            <ActionButton
              onAction={() => upload(oversizeFiles)}
              busy={uploading}
              busyLabel="Uploading…"
              className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 font-medium text-[var(--color-accent-fg)]"
            >
              Upload anyway
            </ActionButton>
            <button
              type="button"
              onClick={() => {
                setOversizeFiles(null);
                if (fileRef.current) fileRef.current.value = "";
              }}
              className="rounded-lg border border-[var(--color-border)] px-3 py-1.5"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {/*
        One card: the input spans the full width on its own row (three lines,
        growing to about eight before it scrolls), and every action sits on
        one row below it — the same layout idle and working, so the box never
        jumps when the agent starts or stops.
      */}
      {minimized ? (
        <div
          data-component="ComposerCard"
          data-panel-card={narrow || undefined}
          data-minimized="true"
          className={`${narrow ? PANEL_CARD : CARD} flex items-center gap-2 !rounded-full !py-1 pl-3`}
        >
          {sending ? (
            <span aria-hidden="true" className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-[var(--color-accent)]" />
          ) : null}
          <button
            type="button"
            data-action="composer-bar"
            title="Open the message box"
            onClick={() => expand()}
            onKeyDown={(e) => {
              if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
                e.preventDefault();
                expand(e.key);
              }
            }}
            className={`min-w-0 flex-1 truncate py-1.5 text-left text-sm ${text.trim() ? "text-[var(--color-fg)]" : "text-[var(--color-muted)]"}`}
          >
            {text.trim()
              ? text
              : sending
                ? narrow
                  ? "Replying… tap to steer"
                  : "Agent is replying… · tap to steer or queue a follow-up"
                : "Message your agent…"}
          </button>
          {sending ? stopButton : null}
          <button
            type="button"
            data-action="composer-restore"
            aria-label="Expand the message box"
            title="Show the full message box"
            onClick={() => expand()}
            className={`flex shrink-0 items-center gap-1 rounded-full border border-[var(--color-border)] px-2.5 text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] ${narrow ? "h-9" : "h-9 max-sm:h-11 max-sm:min-w-11 max-sm:justify-center"}`}
          >
            <ChevronUpIcon size={14} />
            <span className={narrow ? "sr-only" : "max-sm:sr-only"}>Expand</span>
          </button>
        </div>
      ) : (
      <div
        data-component="ComposerCard"
        data-panel-card={narrow || undefined}
        className={narrow ? PANEL_CARD : CARD}
      >
        <textarea
          ref={textRef}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void sendOnce();
            }
          }}
          rows={3}
          placeholder={
            sending
              ? "Steer the agent, or queue a follow-up…"
              : "Message your agent… (Shift+Enter for a new line)"
          }
          data-tall={tall || undefined}
          className={`${TEXTAREA} ${narrow ? "pr-10" : "pr-28 max-sm:pr-12"}`}
        />
        <div data-component="ComposerActions" className="mt-1 flex items-center gap-2">
          {storageEnabled ? (
            <>
              <input
                ref={fileRef}
                type="file"
                multiple
                className="hidden"
                onChange={(e) => {
                  const files = Array.from(e.target.files ?? []);
                  if (files.length > 0) void pickFiles(files);
                }}
              />
              <button
                type="button"
                aria-label="Attach file"
                title="Attach a file (image, PDF, DOC, XLS, …)"
                disabled={uploading}
                onClick={() => fileRef.current?.click()}
                className={`${iconButton} text-lg disabled:opacity-60${actionReserve}`}
              >
                {uploading ? "…" : "+"}
              </button>
            </>
          ) : null}
          <button
            type="button"
            data-component="SecretLockButton"
            aria-label={ts("composer.lock")}
            title={ts("composer.lock")}
            onClick={openSecretBox}
            className={`${iconButton}${!storageEnabled ? actionReserve : ""}`}
          >
            <LockIcon />
          </button>
          <span
            data-component="ComposerHint"
            className={narrow ? "hidden" : "min-w-0 truncate text-xs text-[var(--color-muted)] max-sm:hidden"}
          >
            {sending
              ? `Agent is working · ${modeInfo(mode).enter}`
              : "Enter to send · Shift+Enter for a new line"}
          </span>
          {sending ? (
            <>
              {stopButton}
              <div ref={splitRef} data-component="SendSplit" className="relative flex shrink-0">
                <ActionButton
                  key="send-mode"
                  onAction={sendOnce}
                  disabled={!canSend}
                  busyLabel="Sending…"
                  title={modeInfo(mode).hint}
                  className={`rounded-l-lg bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] disabled:opacity-60 ${actionHeight}`}
                >
                  {modeInfo(mode).label}
                </ActionButton>
                <button
                  type="button"
                  aria-label="Choose how to send"
                  aria-haspopup="menu"
                  aria-expanded={menuOpen}
                  onClick={() => setMenuOpen((cur) => !cur)}
                  className={`border-l border-[color-mix(in_srgb,var(--color-accent-fg)_30%,transparent)] bg-[var(--color-accent)] rounded-r-lg px-2 text-xs text-[var(--color-accent-fg)] ${actionHeight}${narrow ? "" : " max-sm:min-w-11"}`}
                >
                  ▾
                </button>
                {menuOpen ? (
                  <>
                    <div
                      aria-hidden="true"
                      data-component="SendModeBackdrop"
                      className="fixed inset-0 z-40 bg-black/40 sm:hidden"
                      onClick={() => setMenuOpen(false)}
                    />
                    <div
                      role="menu"
                      aria-label="Send mode"
                      data-component="SendModeMenu"
                      className="z-50 flex flex-col gap-1 border border-[var(--color-border)] bg-[var(--color-surface)] p-1.5 shadow-lg max-sm:fixed max-sm:inset-x-0 max-sm:bottom-0 max-sm:rounded-t-2xl max-sm:pb-[calc(var(--safe-bottom)+0.75rem)] sm:absolute sm:bottom-full sm:right-0 sm:mb-2 sm:w-80 sm:rounded-xl"
                    >
                      {INPUT_MODES.map((m) => (
                        <button
                          key={m.mode}
                          type="button"
                          role="menuitemradio"
                          aria-checked={mode === m.mode}
                          onClick={() => {
                            setMode(m.mode);
                            setMenuOpen(false);
                            textRef.current?.focus();
                          }}
                          className={`flex flex-col items-start rounded-lg px-3 py-2 text-left max-sm:py-3 ${
                            mode === m.mode ? "bg-[var(--color-surface-2)]" : ""
                          }`}
                        >
                          <span className="flex items-center gap-1.5 text-sm font-semibold">
                            <ModeIcon mode={m.mode} />
                            {m.label}
                          </span>
                          <span className="text-xs text-[var(--color-muted)]">{m.hint}</span>
                        </button>
                      ))}
                    </div>
                  </>
                ) : null}
              </div>
            </>
          ) : (
            <ActionButton
              key="send"
              onAction={sendOnce}
              disabled={!canSend}
              busyLabel="Sending…"
              className={`ml-auto flex shrink-0 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] text-sm font-semibold text-[var(--color-accent-fg)] disabled:opacity-60 ${actionHeight} ${
                narrow ? "px-3" : "px-4"
              }`}
            >
              Send
              {narrow ? <SendArrowIcon /> : null}
            </ActionButton>
          )}
        </div>
        <button
          type="button"
          data-action="composer-minimize"
          aria-label="Minimize the message box"
          title="Shrink the message box to read more — your text is kept"
          onClick={minimize}
          className="absolute right-1.5 top-1.5 flex h-7 items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] px-2 text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] max-sm:h-8 max-sm:w-8 max-sm:justify-center max-sm:px-0"
        >
          <ChevronDownIcon size={14} />
          <span className={narrow ? "sr-only" : "max-sm:sr-only"}>Minimize</span>
        </button>
      </div>
      )}
    </div>
  );
}
