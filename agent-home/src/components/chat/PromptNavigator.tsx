"use client";

/**
 * "Your prompts": a pill that steps (▲ ▼) through the prompts the reader sent
 * and opens a searchable list of them, newest first. It reads the user bubbles
 * inside `scrollRef`; older prompts come in through that window's own paging.
 * `inline` renders it in a header row above the transcript, clear of each
 * reply's pinned Maximize/Copy buttons; otherwise it is pinned to the top right
 * as the first child of the scroll container.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";

import { ChevronDownIcon, ChevronUpIcon, MessageIcon } from "@/components/ui/icons";
import { useT } from "@/i18n/client";

/** The reader's own prompts (another member's, in a project chat, are not). */
const PROMPT_SELECTOR =
  '[data-component="MessageBubble"][data-role="user"]:not([data-from-other="true"])';
/** A jumped-to prompt stays outlined this long. */
const FOCUS_MS = 1600;
/** Room left above a prompt scrolled to the top, under the pinned pill. */
const JUMP_GAP_PX = 48;
/** The same room when the pill sits above the transcript. */
const INLINE_JUMP_GAP_PX = 12;
/** Within this distance of the view's top, a prompt counts as "at the top". */
const EDGE_PX = 4;

export interface PromptNavigatorOlder {
  hasMore: boolean;
  loading: boolean;
  onLoad: () => void;
}

interface Prompt {
  el: HTMLElement;
  text: string;
}

function readPrompts(root: HTMLElement): Prompt[] {
  return [...root.querySelectorAll<HTMLElement>(PROMPT_SELECTOR)]
    .map((el) => ({
      el,
      text: (el.querySelector("[data-bubble]")?.textContent ?? el.textContent ?? "")
        .replace(/\s+/g, " ")
        .trim(),
    }))
    .filter((p) => p.text !== "");
}

/** The prompt's top edge relative to the top of the visible transcript. */
function topOf(el: HTMLElement, root: HTMLElement): number {
  return el.getBoundingClientRect().top - root.getBoundingClientRect().top;
}

function sameElements(a: Prompt[], b: Prompt[]): boolean {
  return a.length === b.length && a.every((p, i) => p.el === b[i].el && p.text === b[i].text);
}

export function PromptNavigator({
  scrollRef,
  older,
  inline = false,
}: {
  scrollRef: RefObject<HTMLElement | null>;
  older?: PromptNavigatorOlder;
  inline?: boolean;
}) {
  const gap = inline ? INLINE_JUMP_GAP_PX : JUMP_GAP_PX;
  const t = useT("chatPage");
  const [prompts, setPrompts] = useState<Prompt[]>([]);
  const [current, setCurrent] = useState(-1);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const boxRef = useRef<HTMLDivElement>(null);
  /** The first loaded prompt when ▲ asked for an older page: jump above it once it lands. */
  const pendingAbove = useRef<HTMLElement | null>(null);

  const measure = useCallback(() => {
    const root = scrollRef.current;
    if (!root) return;
    const next = readPrompts(root);
    setPrompts((prev) => (sameElements(prev, next) ? prev : next));
    const line = root.clientHeight / 3;
    let idx = -1;
    next.forEach((p, i) => {
      if (topOf(p.el, root) <= line) idx = i;
    });
    setCurrent(idx);
  }, [scrollRef]);

  useEffect(() => {
    const root = scrollRef.current;
    if (!root) return;
    let frame = 0;
    const schedule = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        measure();
      });
    };
    measure();
    const mo = typeof MutationObserver === "undefined" ? null : new MutationObserver(schedule);
    mo?.observe(root, { childList: true, subtree: true, characterData: true });
    root.addEventListener("scroll", schedule, { passive: true });
    return () => {
      mo?.disconnect();
      root.removeEventListener("scroll", schedule);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [scrollRef, measure]);

  const jump = useCallback(
    (el: HTMLElement) => {
      const root = scrollRef.current;
      if (!root) return;
      const reduce =
        typeof window !== "undefined" &&
        window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      root.scrollTo({
        top: Math.max(0, root.scrollTop + topOf(el, root) - gap),
        behavior: reduce ? "auto" : "smooth",
      });
      const bubble = el.querySelector<HTMLElement>("[data-bubble]") ?? el;
      bubble.style.outline = "2px solid var(--color-accent)";
      bubble.style.outlineOffset = "2px";
      window.setTimeout(() => {
        bubble.style.outline = "";
        bubble.style.outlineOffset = "";
      }, FOCUS_MS);
    },
    [scrollRef, gap],
  );

  // An older page landed after ▲ at the first prompt: go to the one above it.
  useEffect(() => {
    const anchor = pendingAbove.current;
    if (!anchor) return;
    const idx = prompts.findIndex((p) => p.el === anchor);
    if (idx > 0) {
      pendingAbove.current = null;
      jump(prompts[idx - 1].el);
    } else if (!older?.loading && idx <= 0 && !older?.hasMore) {
      pendingAbove.current = null;
    }
  }, [prompts, older?.loading, older?.hasMore, jump]);

  const step = (dir: -1 | 1) => {
    const root = scrollRef.current;
    if (!root || prompts.length === 0) {
      if (dir === -1 && older?.hasMore && !older.loading) older.onLoad();
      return;
    }
    if (dir === -1) {
      const above = prompts.filter((p) => topOf(p.el, root) < gap - EDGE_PX);
      const target = above[above.length - 1];
      if (target) return jump(target.el);
      if (older?.hasMore && !older.loading) {
        pendingAbove.current = prompts[0].el;
        older.onLoad();
      }
      return;
    }
    const below = prompts.find((p) => topOf(p.el, root) > gap + EDGE_PX);
    if (below) jump(below.el);
  };

  // Close the list on Escape or a click outside it.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!boxRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const listed = useMemo(() => {
    const q = query.trim().toLowerCase();
    return prompts
      .map((p, i) => ({ ...p, i }))
      .filter((p) => !q || p.text.toLowerCase().includes(q))
      .reverse();
  }, [prompts, query]);

  if (prompts.length === 0 && !older?.hasMore) return null;

  const total = older?.hasMore ? t("promptNav.more", { count: prompts.length }) : String(prompts.length);
  const position = current >= 0 ? t("promptNav.position", { current: current + 1, total }) : total;
  const iconBtn =
    "flex h-6 w-6 items-center justify-center rounded-full bg-[var(--color-surface-2)] text-[var(--color-accent)] hover:brightness-95 disabled:opacity-40";

  return (
    <div
      data-component="PromptNavigator"
      data-placement={inline ? "inline" : "pinned"}
      className={inline ? "relative z-20 flex justify-end" : "pointer-events-none sticky top-0 z-20 flex h-0 justify-end"}
    >
      <div ref={boxRef} className="pointer-events-auto relative">
        <div className="flex items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] py-0.5 pl-2.5 pr-0.5 text-xs shadow-sm">
          <button data-appmcp-hint="Opens the list of your prompts to jump to one"
            type="button"
            data-action="prompt-nav-open"
            aria-expanded={open}
            aria-label={t("promptNav.open")}
            onClick={() => setOpen((v) => !v)}
            className="flex items-center gap-1.5 font-semibold text-[var(--color-accent)]"
          >
            <MessageIcon size={13} />
            <span>{t("promptNav.label")}</span>
            <span data-testid="prompt-nav-position" className="tabular-nums">
              {position}
            </span>
          </button>
          <button
            type="button"
            data-action="prompt-nav-prev"
            aria-label={t("promptNav.prev")}
            title={t("promptNav.prev")}
            onClick={() => step(-1)}
            className={iconBtn}
          >
            <ChevronUpIcon size={14} />
          </button>
          <button
            type="button"
            data-action="prompt-nav-next"
            aria-label={t("promptNav.next")}
            title={t("promptNav.next")}
            onClick={() => step(1)}
            className={iconBtn}
          >
            <ChevronDownIcon size={14} />
          </button>
        </div>
        {open ? (
          <div
            role="dialog"
            aria-label={t("promptNav.list")}
            className="absolute right-0 top-full mt-2 w-80 max-w-[80vw] overflow-hidden rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] text-left shadow-lg"
          >
            <div className="space-y-2 p-3 pb-2">
              <p className="text-sm font-semibold text-[var(--color-fg)]">{t("promptNav.list")}</p>
              <input data-appmcp-hint="Searches your prompts by text"
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t("promptNav.search")}
                aria-label={t("promptNav.search")}
                className="w-full rounded-lg bg-[var(--color-surface-2)] px-2.5 py-1.5 text-xs text-[var(--color-fg)] outline-none placeholder:text-[var(--color-muted)]"
              />
            </div>
            <ul className="max-h-72 overflow-y-auto">
              {listed.length === 0 ? (
                <li className="px-3 py-2 text-xs text-[var(--color-muted)]">{t("promptNav.empty")}</li>
              ) : (
                listed.map((p) => (
                  <li key={p.i}>
                    <button data-appmcp-hint="Jumps to this prompt in the chat"
                      type="button"
                      data-action="prompt-nav-jump"
                      aria-current={p.i === current ? "true" : undefined}
                      onClick={() => {
                        setOpen(false);
                        jump(p.el);
                      }}
                      className={`block w-full px-3 py-2 text-left text-xs hover:bg-[var(--color-surface-2)] ${
                        p.i === current ? "bg-[var(--color-surface-2)] font-semibold text-[var(--color-accent)]" : "text-[var(--color-fg)]"
                      }`}
                    >
                      <span className="line-clamp-2">{p.text}</span>
                    </button>
                  </li>
                ))
              )}
            </ul>
            {older?.hasMore ? (
              <button data-appmcp-hint="Loads earlier prompts from older messages"
                type="button"
                data-action="prompt-nav-load-earlier"
                disabled={older.loading}
                onClick={older.onLoad}
                className="block w-full border-t border-[var(--color-border)] px-3 py-2 text-center text-xs font-medium text-[var(--color-accent)] hover:bg-[var(--color-surface-2)] disabled:opacity-60"
              >
                {older.loading ? t("promptNav.loading") : t("promptNav.loadEarlier")}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
