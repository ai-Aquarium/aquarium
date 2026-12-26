"use client";

import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type HTMLAttributes,
  type ReactNode,
} from "react";

import { ChevronLeftIcon, ChevronRightIcon, CopyIcon, MaximizeIcon } from "@/components/ui/icons";
import { SaveReplyDialog } from "@/components/chat/SaveReplyDialog";
import {
  cancelHandOff,
  handOffMaximized,
  Maximizable,
  MaximizeToggle,
  useMaximizable,
} from "@/components/ui/Maximizable";

/** Hover/focus-only reply tools (always shown, subtly, on touch screens). */
const TOOL =
  "flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[var(--color-muted)] opacity-0 transition-opacity hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] focus-visible:opacity-100 group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:none)]:opacity-60";
/** Buttons in the maximized reply's toolbar. */
const READER_BUTTON =
  "inline-flex min-h-8 shrink-0 items-center gap-1.5 rounded-md border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] disabled:opacity-40 disabled:hover:text-[var(--color-muted)]";

/** Copies the reply's text. */
function CopyButton({ text, inReader = false }: { text: string; inReader?: boolean }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      return;
    }
    setCopied(true);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopied(false), 1500);
  };
  return (
    <button
      type="button"
      data-component="CopyReply"
      aria-label="Copy reply"
      title={copied ? "Copied" : "Copy reply"}
      onClick={copy}
      className={inReader ? READER_BUTTON : `${TOOL} w-auto px-1.5 text-xs`}
    >
      {inReader ? <CopyIcon size={14} /> : null}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

/** 1-click Save reply to a Project File (.md) or Kanban Plan Card. */
function SaveReplyButton({ text, inReader = false }: { text: string; inReader?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        data-component="SaveReply"
        aria-label="Save reply to project"
        title="Save reply to a project file or plan card"
        onClick={() => setOpen(true)}
        className={inReader ? READER_BUTTON : `${TOOL} w-auto px-1.5 text-xs`}
      >
        Save
      </button>
      {open ? <SaveReplyDialog text={text} onClose={() => setOpen(false)} /> : null}
    </>
  );
}

/** The agent's other replies in the same thread (the live one included), nearest first. */
function neighbourReply(from: Element | null, step: -1 | 1): HTMLButtonElement | null {
  const thread = threadOf(from);
  if (!from || !thread) return null;
  const rows = Array.from(thread.querySelectorAll<HTMLElement>("[data-reply-reader]"));
  const at = rows.indexOf(from as HTMLElement);
  const next = at < 0 ? null : rows[at + step];
  return next?.querySelector<HTMLButtonElement>(':scope [data-action="maximize"][data-reply-toggle]') ?? null;
}

/** Previous / Next / Copy above a maximized reply (below it on a phone). */
function ReaderToolbar({ text }: { text: string }) {
  const { setMaximized } = useMaximizable();
  const barRef = useRef<HTMLDivElement | null>(null);
  const [has, setHas] = useState({ prev: false, next: false });
  const row = () => barRef.current?.closest("[data-reply-reader]") ?? null;
  useEffect(() => {
    queueMicrotask(() =>
      setHas({ prev: neighbourReply(row(), -1) !== null, next: neighbourReply(row(), 1) !== null }),
    );
  }, []);
  const go = (step: -1 | 1) => {
    const target = neighbourReply(row(), step);
    if (!target) return;
    handOffMaximized();
    setMaximized(false);
    requestAnimationFrame(() => target.click());
  };
  return (
    <div
      ref={barRef}
      data-component="ReplyReaderToolbar"
      className="mx-auto flex w-full max-w-[760px] shrink-0 items-center gap-2 pb-2 max-sm:order-last max-sm:border-t max-sm:border-[var(--color-border)] max-sm:pt-2 max-sm:pb-0"
    >
      <button type="button" disabled={!has.prev} onClick={() => go(-1)} title="Read the agent's previous reply" className={READER_BUTTON}>
        <ChevronLeftIcon size={14} />
        Previous reply
      </button>
      <button type="button" disabled={!has.next} onClick={() => go(1)} title="Read the agent's next reply" className={READER_BUTTON}>
        Next reply
        <ChevronRightIcon size={14} />
      </button>
      <span className="flex-1" />
      {text !== "" ? <SaveReplyButton text={text} inReader /> : null}
      {text !== "" ? <CopyButton text={text} inReader /> : null}
    </div>
  );
}

/** Centred card with a margin on wide screens; full screen on phones and tablets. */
const READER_FRAME =
  "lg:inset-x-[max(2rem,calc((100vw-72rem)/2))] lg:inset-y-6 lg:h-auto lg:rounded-2xl lg:border lg:border-t-[3px] lg:border-[var(--color-border)] lg:border-t-[var(--color-accent)] lg:shadow-2xl";

/** The thread around a reply: the nearest ancestor that also holds messages. */
function threadOf(from: Element | null): Element | null {
  let el = from?.parentElement ?? null;
  for (let hops = 0; el && hops < 4; hops++, el = el.parentElement) {
    if (el.querySelector('[data-component="MessageBubble"]')) return el;
  }
  return null;
}

/** When a live reply ends while it is maximized, open the finished reply in its place. */
function reopenFinishedReply(thread: Element, before: number) {
  const until = Date.now() + 3000;
  const look = () => {
    const rows = thread.querySelectorAll('[data-reply-reader="true"]');
    const toggle =
      rows.length > before
        ? rows[rows.length - 1].querySelector<HTMLButtonElement>('[data-action="maximize"][data-reply-toggle]')
        : null;
    if (toggle) toggle.click();
    else if (Date.now() < until) requestAnimationFrame(look);
    else cancelHandOff();
  };
  requestAnimationFrame(look);
}

/**
 * An agent reply with a Maximize control that opens it in a reader: a centred
 * column over a dimmed chat on wide screens, full screen on phones. Restore,
 * Esc, a click outside it or the browser's Back closes it. `live` is a reply
 * still streaming: if it finishes while open, the finished reply takes over.
 */
export function ReplyReader({
  text,
  bubble,
  body,
  live = false,
  interrupt = false,
  rowStyle,
  component,
  className = "group flex justify-start gap-1",
  ...rest
}: {
  text: string;
  bubble: ReactNode;
  body: ReactNode;
  live?: boolean;
  /** The turn needs the person (an approval or secret prompt): restore so it shows. */
  interrupt?: boolean;
  rowStyle?: CSSProperties;
  component: string;
  className?: string;
} & Omit<HTMLAttributes<HTMLElement>, "className" | "children" | "style">) {
  const [open, setOpen] = useState(false);
  const toolsRef = useRef<HTMLDivElement | null>(null);
  const liveOpen = useRef<{ thread: Element; before: number } | null>(null);
  const onOpenChange = (next: boolean) => {
    if (next && interrupt) return;
    if (live) {
      const thread = next ? threadOf(toolsRef.current?.closest("[data-maximizable]") ?? null) : null;
      liveOpen.current = thread
        ? { thread, before: thread.querySelectorAll('[data-reply-reader="true"]').length }
        : null;
    }
    setOpen(next);
  };
  if (interrupt && open) setOpen(false);
  useLayoutEffect(() => {
    if (!open) liveOpen.current = null;
  }, [open]);
  // Layout cleanup runs before Maximizable's own, so it sees the handoff.
  useLayoutEffect(
    () => () => {
      const was = liveOpen.current;
      if (!was) return;
      handOffMaximized();
      reopenFinishedReply(was.thread, was.before);
    },
    [],
  );
  return (
    <>
      {open ? (
        <div
          aria-hidden="true"
          data-component="ReplyReaderScrim"
          onClick={(e) => {
            e.stopPropagation();
            onOpenChange(false);
          }}
          className="fixed inset-0 z-[64] hidden bg-black/50 lg:block"
        />
      ) : null}
      <Maximizable
        {...rest}
        title="Agent reply"
        component={component}
        data-reply-reader={live ? "live" : "true"}
        style={open ? undefined : rowStyle}
        maximized={open}
        onMaximizedChange={onOpenChange}
        closeOnBack
        minimizeLabel="⤡ Restore"
        minimizeTitle="Back to the chat (Esc)"
        className={className}
        maximizedClassName={READER_FRAME}
        bodyClassName="w-full"
      >
        {({ maximized }) =>
          maximized ? (
            <>
              <ReaderToolbar text={text} />
              <div
                data-component="ReplyReaderBody"
                tabIndex={0}
                aria-label="Agent reply"
                className="min-h-0 flex-1 overflow-y-auto"
              >
                <div className="mx-auto w-full max-w-[760px] break-words py-2 text-base leading-7 [&_td]:align-top">
                  {body}
                </div>
              </div>
            </>
          ) : (
            <>
              {bubble}
              <div
                ref={toolsRef}
                data-component="ReplyTools"
                className="sticky top-1 flex shrink-0 flex-col items-center gap-0.5 self-start"
              >
                <MaximizeToggle
                  data-reply-toggle=""
                  aria-label="Maximize reply"
                  title="Maximize this reply to read it (Esc to restore)"
                  className={TOOL}
                >
                  <MaximizeIcon size={14} />
                </MaximizeToggle>
                {text !== "" ? <CopyButton text={text} /> : null}
                {text !== "" ? <SaveReplyButton text={text} /> : null}
              </div>
            </>
          )
        }
      </Maximizable>
    </>
  );
}
