"use client";

import { memo, useState, type CSSProperties, type ReactNode } from "react";

import { ChatFile } from "@/components/chat/ChatFile";
import { ChatMedia } from "@/components/chat/ChatMedia";
import { DataAnswerFooter } from "@/components/chat/DataAnswerFooter";
import { OptionCards } from "@/components/chat/OptionCards";
import { ProjectCard } from "@/components/chat/ProjectCard";
import { ReplyReader } from "@/components/chat/ReplyReader";
import { RunCard } from "@/components/chat/RunCard";
import { RichText } from "@/components/chat/RichText";
import { splitDataAnswer } from "@/lib/chat/data-answer";
import { splitOptionCards } from "@/lib/chat/option-cards";
import { splitProjectCards } from "@/lib/chat/project-card";
import { splitRunCards } from "@/lib/chat/run-card";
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
  const isUser = message.role === "user";
  const split = splitCompactionContent(message.content ?? "");
  const data = isUser ? null : splitDataAnswer(split.display);
  const cardsSplit = isUser ? null : splitProjectCards(data?.text ?? split.display);
  const runsSplit = cardsSplit ? splitRunCards(cardsSplit.text) : null;
  const reply = runsSplit ? splitOptionCards(runsSplit.text) : null;
  const content = reply ? reply.text : stripRefMentions(stripInjectedContext(split.display));
  const projectCards = cardsSplit?.cards ?? [];
  const runCards = runsSplit?.cards ?? [];
  const options = reply?.options ?? [];
  const dataAnswer = data?.answer ?? null;
  const reasoning = isUser ? "" : (message.reasoning ?? "").trim();

  if (content === "" && reasoning === "" && !dataAnswer && projectCards.length === 0 && runCards.length === 0 && options.length === 0) {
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
      {runCards.map((card) => (
        <RunCard key={card.ref} card={card} />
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
      <ReplyReader
        component="MessageBubble"
        data-msg-index={msgIndex}
        data-role={message.role}
        text={content}
        rowStyle={sqlMaximized ? undefined : ROW_STYLE}
        bubble={
          <div data-bubble="" className={bubbleClass}>
            {assistantBody(false)}
          </div>
        }
        body={assistantBody(true)}
      />
    </>
  );
});
