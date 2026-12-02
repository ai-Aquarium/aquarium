"use client";

import { memo, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { ChatFile } from "@/components/chat/ChatFile";
import { ChatMedia } from "@/components/chat/ChatMedia";
import { DataAnswerFooter } from "@/components/chat/DataAnswerFooter";
import { OptionCards } from "@/components/chat/OptionCards";
import { ProjectCard } from "@/components/chat/ProjectCard";
import { RichText } from "@/components/chat/RichText";
import { ChevronLeftIcon, ChevronRightIcon, CopyIcon, MaximizeIcon } from "@/components/ui/icons";
import { handOffMaximized, Maximizable, MaximizeToggle, useMaximizable } from "@/components/ui/Maximizable";
import { splitDataAnswer } from "@/lib/chat/data-answer";
import { splitOptionCards } from "@/lib/chat/option-cards";
import { splitProjectCards } from "@/lib/chat/project-card";
import { mediaRefPath, unescapeLinkLabel } from "@/lib/chat/media-ref";
import {
  splitCompactionContent,
  stripInjectedContext,
  stripRefMentions,
} from "@/lib/chat/transcript";
import type { ChatMessage } from "@/types";

interface Segment {
  kind: "text" | "image" | "file";
  value: string;
  alt?: string;
}

/**
 * Split content into text, inline `![alt](url)` image segments, and
 * `[name](ref)` file-attachment links that point at a private-bucket media ref
 * (other links stay literal text — user turns aren't full Markdown).
 */
// Names are escaped on send (`\[Q4\].pdf`); turns stored before that may
// hold one bracketed part (`draft [v2].pdf`) or end in a lone backslash, which
// the second pass reads in the text the first left.
const LINK = /(!?)\[((?:\\.|[^[\]\\]|\[[^[\]]*\])*)\]\((\S+?)\)/g;
const OLD_LINK = /(!?)\[((?:[^[\]]|\[[^[\]]*\])*)\]\((\S+?)\)/g;

function segment(content: string): Segment[] {
  return segmentWith(content, LINK).flatMap((s) =>
    s.kind === "text" ? segmentWith(s.value, OLD_LINK) : [s],
  );
}

function segmentWith(content: string, pattern: RegExp): Segment[] {
  const out: Segment[] = [];
  const re = new RegExp(pattern.source, "g");
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(content)) !== null) {
    const isImage = m[1] === "!";
    const isFileRef = !isImage && mediaRefPath(m[3]) !== null;
    if (!isImage && !isFileRef) continue; // leave plain links as text
    if (m.index > last) {
      out.push({ kind: "text", value: content.slice(last, m.index) });
    }
    out.push({ kind: isImage ? "image" : "file", value: m[3], alt: unescapeLinkLabel(m[2]) });
    last = re.lastIndex;
  }
  if (last < content.length) {
    out.push({ kind: "text", value: content.slice(last) });
  }
  return out;
}

/**
 * A user turn: literal text plus any inline media they sent — images preview
 * via `![alt](ref)`, other files (PDF/DOC/XLS/…) render as `[name](ref)`
 * download chips.
 */
function UserContent({
  content,
  highlightTerm,
  remoteImages = true,
}: {
  content: string;
  highlightTerm?: string;
  /** Off for another person's message: an outside image becomes a link, so
   * opening the chat never calls a host they chose. */
  remoteImages?: boolean;
}) {
  return (
    <>
      {segment(content).map((s, i) => {
        if (s.kind === "text") return <span key={i}>{highlightText(s.value, highlightTerm ?? "")}</span>;
        if (s.kind === "file") {
          const filePath = mediaRefPath(s.value);
          return filePath ? (
            <ChatFile key={i} path={filePath} name={s.alt || "attachment"} />
          ) : (
            <span key={i}>{s.alt || s.value}</span>
          );
        }
        const path = mediaRefPath(s.value);
        if (!path && !remoteImages) {
          return (
            <a key={i} href={s.value} target="_blank" rel="noopener noreferrer" className="underline">
              {s.alt || s.value}
            </a>
          );
        }
        return path ? (
          <ChatMedia key={i} path={path} alt={s.alt || "attachment"} />
        ) : (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={i}
            src={s.value}
            alt={s.alt || "attachment"}
            className="mt-1 max-h-64 rounded-lg"
          />
        );
      })}
    </>
  );
}

/**
 * One chat turn rendered as a mobile bubble — user turns align right, the
 * agent's align left. The agent's reply is rendered as sanitized Markdown/HTML
 * (tables, lists, headings, code, links, inline media). User turns stay literal
 * text (their input is never interpreted as markup) plus any media they sent.
 */
/** Highlight *term* inside *text*, returning React nodes. */
function highlightText(text: string, term: string): ReactNode {
  if (!term) return text;
  const lower = text.toLowerCase();
  const needle = term.toLowerCase();
  const parts: ReactNode[] = [];
  let i = 0;
  let key = 0;
  while (i < text.length) {
    const idx = lower.indexOf(needle, i);
    if (idx < 0) {
      parts.push(text.slice(i));
      break;
    }
    if (idx > i) parts.push(text.slice(i, idx));
    parts.push(
      <mark
        key={key++}
        className="rounded bg-[var(--color-warn)] px-0.5 text-[var(--color-bg)]"
      >
        {text.slice(idx, idx + term.length)}
      </mark>,
    );
    i = idx + term.length;
  }
  return parts.length > 1 ? parts : text;
}

/** Off-screen history rows skip layout/paint; the estimate keeps the scrollbar sane. */
const ROW_STYLE: CSSProperties = {
  contentVisibility: "auto",
  containIntrinsicSize: "auto 120px",
};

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

/** The agent's other replies in the same thread, nearest first in each direction. */
function neighbourReply(from: Element | null, step: -1 | 1): HTMLButtonElement | null {
  const list = from?.parentElement;
  if (!from || !list) return null;
  const rows = Array.from(list.querySelectorAll<HTMLElement>(':scope > [data-reply-reader="true"]'));
  const at = rows.indexOf(from as HTMLElement);
  const next = at < 0 ? null : rows[at + step];
  return next?.querySelector<HTMLButtonElement>(':scope [data-action="maximize"][data-reply-toggle]') ?? null;
}

/** Previous / Next / Copy above a maximized reply (below it on a phone). */
function ReaderToolbar({ text }: { text: string }) {
  const { setMaximized } = useMaximizable();
  const barRef = useRef<HTMLDivElement | null>(null);
  const [has, setHas] = useState({ prev: false, next: false });
  const row = () => barRef.current?.closest('[data-reply-reader="true"]') ?? null;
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
      {text !== "" ? <CopyButton text={text} inReader /> : null}
    </div>
  );
}

/** Dims the chat behind a maximized reply on wide screens; a click restores. */
function ReaderScrim({ onClose }: { onClose(): void }) {
  return createPortal(
    <div
      aria-hidden="true"
      data-component="ReplyReaderScrim"
      onClick={onClose}
      className="fixed inset-0 z-[64] hidden bg-black/50 lg:block"
    />,
    document.body,
  );
}

/** Centred card with a margin on wide screens; full screen on phones and tablets. */
const READER_FRAME =
  "lg:inset-x-[max(2rem,calc((100vw-72rem)/2))] lg:inset-y-6 lg:h-auto lg:rounded-2xl lg:border lg:border-t-[3px] lg:border-[var(--color-border)] lg:border-t-[var(--color-accent)] lg:shadow-2xl";

function CompactionDivider() {
  return (
    <div data-component="CompactionDivider" className="flex justify-center">
      <span className="text-xs italic text-[var(--color-muted)]">
        Context compacted
      </span>
    </div>
  );
}

/**
 * Memoized so a streaming turn — which re-renders `ChatPane` on every delta
 * and once a second while a turn is in flight — only re-parses Markdown and
 * re-runs the media-segment regex for the bubble whose `message` object
 * actually changed. `setLastAssistantContent` (lib/chat/messages.ts)
 * preserves identity for every other message, so this is a real skip, not
 * just a re-render with the same output: without it, a long conversation
 * re-parses every bubble's Markdown on every token.
 */
export const MessageBubble = memo(function MessageBubble({
  message,
  msgIndex,
  highlightTerm,
  fromOther = false,
}: {
  message: ChatMessage;
  msgIndex?: number;
  highlightTerm?: string;
  /** Another person's message in a group chat: on the left, not in the accent. */
  fromOther?: boolean;
}) {
  // A maximized panel inside the row must escape it: content-visibility
  // containment would make the row its containing block and clip it.
  const [sqlMaximized, setSqlMaximized] = useState(false);
  const [readerOpen, setReaderOpen] = useState(false);
  const maximized = sqlMaximized || readerOpen;
  const isUser = message.role === "user";
  const split = splitCompactionContent(message.content ?? "");
  const data = isUser ? null : splitDataAnswer(split.display);
  const cardsSplit = isUser ? null : splitProjectCards(data?.text ?? split.display);
  const reply = cardsSplit ? splitOptionCards(cardsSplit.text) : null;
  const content = reply ? reply.text : stripRefMentions(stripInjectedContext(split.display));
  const projectCards = cardsSplit?.cards ?? [];
  const options = reply?.options ?? [];
  const dataAnswer = data?.answer ?? null;
  const reasoning = isUser ? "" : (message.reasoning ?? "").trim();

  if (content === "" && reasoning === "" && !dataAnswer && projectCards.length === 0 && options.length === 0) {
    // Summary-only row (or a user turn that was just the context line): no
    // bubble at all — at most the compaction divider.
    return split.hadCompaction ? <CompactionDivider /> : null;
  }

  const assistantBody = (big: boolean) => (
    <>
      {reasoning !== "" ? (
        <details className="mb-2 text-xs text-[var(--color-muted)]">
          <summary className="cursor-pointer select-none">Reasoning</summary>
          <div className="mt-1 whitespace-pre-wrap">{reasoning}</div>
        </details>
      ) : null}
      {content !== "" ? <RichText content={content} /> : null}
      {options.length > 0 ? <OptionCards options={options} /> : null}
      {projectCards.map((card) => (
        <ProjectCard key={card.slug} card={card} />
      ))}
      {dataAnswer && !big ? <DataAnswerFooter answer={dataAnswer} onMaximizedChange={setSqlMaximized} /> : null}
    </>
  );

  const bubbleClass = `max-w-[85%] break-words rounded-2xl px-3 py-2 text-sm ${
    isUser && fromOther
      ? "whitespace-pre-wrap border border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-fg)]"
      : isUser
        ? "whitespace-pre-wrap bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
        : "bg-[var(--color-surface-2)] text-[var(--color-fg)]"
  }`;

  if (isUser) {
    return (
      <>
        {split.hadCompaction ? <CompactionDivider /> : null}
        <div
          data-component="MessageBubble"
          data-msg-index={msgIndex}
          data-role={message.role}
          data-sent-while-working={message.sentWhileWorking ? "true" : undefined}
          data-from-other={fromOther ? "true" : undefined}
          style={ROW_STYLE}
          className={`group flex gap-1 ${fromOther ? "justify-start" : "justify-end"}`}
        >
          <div data-bubble="" className={bubbleClass}>
            {message.sentWhileWorking ? (
              <div className="mb-0.5 text-[11px] font-medium opacity-80">Sent while working</div>
            ) : null}
            <UserContent content={content} highlightTerm={highlightTerm} remoteImages={!fromOther} />
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      {split.hadCompaction ? <CompactionDivider /> : null}
      {readerOpen ? <ReaderScrim onClose={() => setReaderOpen(false)} /> : null}
      <Maximizable
        title="Agent reply"
        component="MessageBubble"
        data-msg-index={msgIndex}
        data-role={message.role}
        data-reply-reader="true"
        style={maximized ? undefined : ROW_STYLE}
        maximized={readerOpen}
        onMaximizedChange={setReaderOpen}
        closeOnBack
        minimizeLabel="⤡ Restore"
        minimizeTitle="Back to the chat (Esc)"
        className="group flex justify-start gap-1"
        maximizedClassName={READER_FRAME}
        bodyClassName="w-full"
      >
        {({ maximized: open }) =>
          open ? (
            <>
              <ReaderToolbar text={content} />
              <div
                data-component="ReplyReaderBody"
                tabIndex={0}
                aria-label="Agent reply"
                className="min-h-0 flex-1 overflow-y-auto"
              >
                <div className="mx-auto w-full max-w-[760px] break-words py-2 text-base leading-7 [&_td]:align-top">
                  {assistantBody(true)}
                </div>
              </div>
            </>
          ) : (
            <>
              <div data-bubble="" className={bubbleClass}>{assistantBody(false)}</div>
              <div data-component="ReplyTools" className="sticky top-1 flex shrink-0 flex-col items-center gap-0.5 self-start">
                <MaximizeToggle
                  data-reply-toggle=""
                  aria-label="Maximize reply"
                  title="Maximize this reply to read it (Esc to restore)"
                  className={TOOL}
                >
                  <MaximizeIcon size={14} />
                </MaximizeToggle>
                {content !== "" ? <CopyButton text={content} /> : null}
              </div>
            </>
          )
        }
      </Maximizable>
    </>
  );
});
