"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type HTMLAttributes,
  type ReactNode,
  type RefObject,
} from "react";

import { useT } from "@/i18n";
import { lockBodyScroll } from "@/lib/body-scroll-lock";
import { isEditable, keyboardOpen } from "@/lib/use-keyboard-viewport";

/**
 * A panel that can be maximized to fill the screen and minimized back in place.
 *
 * The panel never remounts: maximizing only swaps its classes to `fixed
 * inset-0`, so state, typed text and scroll positions inside survive the round
 * trip. Put `<MaximizeToggle />` at the top right of the panel's own header;
 * while maximized a header strip with the title and "⤡ Minimize" takes its
 * place. Esc minimizes, unless a dialog (e.g. a `Sheet`) is open above it or an
 * inner widget handled the key (`preventDefault()`).
 *
 * Don't place it under an ancestor with `transform`, `filter` or
 * `backdrop-filter`: those trap `position: fixed` inside the ancestor.
 */

type MaximizableState = {
  maximized: boolean;
  setMaximized(next: boolean): void;
  toggle(): void;
  title: string;
};

const MaximizableContext = createContext<MaximizableState | null>(null);
const ToggleRefContext =
  createContext<RefObject<HTMLButtonElement | null> | null>(null);

/** `{ maximized, setMaximized, toggle }` of the nearest `Maximizable`. */
export function useMaximizable(): Pick<
  MaximizableState,
  "maximized" | "setMaximized" | "toggle"
> {
  const ctx = useContext(MaximizableContext);
  if (!ctx) throw new Error("useMaximizable must be used inside <Maximizable>");
  return ctx;
}

/** Small header button (same look as the other panel controls). */
export const maximizeButtonClass =
  "shrink-0 whitespace-nowrap rounded-md border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-0.5 text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] lg:!min-h-0";

const MAXIMIZED_CLASS =
  "fixed inset-0 z-[65] flex h-[100dvh] flex-col overflow-hidden rounded-none border-0 border-t-[3px] border-[var(--color-accent)] bg-[var(--color-surface)] px-4 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] lg:px-8 lg:pb-5";

const FOCUSABLE =
  'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

/** Maximized panels, oldest first: only the last one answers Esc and Tab. */
const openStack: string[] = [];

/** Set by `handOffMaximized`: the next panel takes over the open one's Back entry. */
let backHandoff = false;

/**
 * Call just before closing one `closeOnBack` panel and opening another (e.g.
 * Previous/Next reply): the new panel reuses the history entry instead of the
 * first one going Back and the second pushing a fresh one.
 */
export function handOffMaximized() {
  backHandoff = true;
}

/** The panel meant to take over never opened: drop its Back entry. */
export function cancelHandOff() {
  if (!backHandoff) return;
  backHandoff = false;
  if (window.history.state?.aquariumMaximized) window.history.back();
}

/** Scroll offsets of scrolled elements inside `root`, to restore after a layout change. */
function scrollOffsets(root: HTMLElement | null): Map<HTMLElement, number> {
  const saved = new Map<HTMLElement, number>();
  root?.querySelectorAll<HTMLElement>("*").forEach((el) => {
    if (el.scrollTop > 0) saved.set(el, el.scrollTop);
  });
  return saved;
}

/** Another modal (not a maximized panel) sits above `own`, e.g. a Sheet. */
function modalAbove(own: HTMLElement | null): boolean {
  return Array.from(
    document.querySelectorAll<HTMLElement>('[aria-modal="true"]'),
  ).some(
    (el) =>
      el !== own && !el.hasAttribute("data-maximizable") && !el.contains(own),
  );
}

export function Maximizable({
  title,
  status,
  children,
  className = "",
  maximizedClassName = "",
  bodyClassName = "mx-auto w-full max-w-4xl gap-2",
  maximized: controlled,
  defaultMaximized = false,
  onMaximizedChange,
  component = "Maximizable",
  minimizeLabel,
  minimizeTitle,
  closeOnBack = false,
  ...rest
}: {
  /** Shown in the maximized header strip; also the dialog's accessible name. */
  title: string;
  /** Extra context in the strip next to the title (e.g. a live status line). */
  status?: ReactNode;
  children: ReactNode | ((state: { maximized: boolean }) => ReactNode);
  /** Panel classes while minimized. */
  className?: string;
  /** Extra panel classes while maximized (added to the full-screen frame). */
  maximizedClassName?: string;
  /** Classes for the column that holds `children` while maximized. It is
   *  `display: contents` while minimized, so `className`'s layout applies. */
  bodyClassName?: string;
  maximized?: boolean;
  defaultMaximized?: boolean;
  onMaximizedChange?(maximized: boolean): void;
  component?: string;
  /** The strip's button text (default "⤡ Minimize"), e.g. "⤡ Restore". */
  minimizeLabel?: string;
  /** The strip button's tooltip (default "Minimize (Esc)"). */
  minimizeTitle?: string;
  /** Maximizing adds a history entry, so the browser's Back button minimizes. */
  closeOnBack?: boolean;
} & Omit<HTMLAttributes<HTMLElement>, "title" | "children" | "className">) {
  const t = useT("common");
  const id = useId();
  const [uncontrolled, setUncontrolled] = useState(defaultMaximized);
  const maximized = controlled ?? uncontrolled;
  const panelRef = useRef<HTMLElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const minimizeRef = useRef<HTMLButtonElement>(null);
  const moveFocus = useRef(false);
  const minimizedScroll = useRef<Map<HTMLElement, number> | null>(null);
  const onChangeRef = useRef(onMaximizedChange);
  useEffect(() => {
    onChangeRef.current = onMaximizedChange;
  }, [onMaximizedChange]);

  const setMaximized = useCallback(
    (next: boolean) => {
      if (next === maximized) return;
      const active = document.activeElement;
      // Focus follows the control (Maximize ↔ Minimize); a textarea keeps it.
      moveFocus.current =
        !active ||
        active === document.body ||
        active === toggleRef.current ||
        active === minimizeRef.current ||
        !panelRef.current?.contains(active);
      // Full-screen height can clamp a capped list's offset; put it back on minimize.
      if (next) minimizedScroll.current = scrollOffsets(panelRef.current);
      if (controlled === undefined) setUncontrolled(next);
      onChangeRef.current?.(next);
    },
    [controlled, maximized],
  );
  const toggle = useCallback(
    () => setMaximized(!maximized),
    [maximized, setMaximized],
  );

  useLayoutEffect(() => {
    if (maximized || !minimizedScroll.current) return;
    minimizedScroll.current.forEach((top, el) => {
      el.scrollTop = top;
    });
    minimizedScroll.current = null;
  }, [maximized]);

  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    (maximized ? minimizeRef : toggleRef).current?.focus();
  }, [maximized]);

  useEffect(() => {
    if (!maximized) return;
    const frame = panelRef.current;
    openStack.push(id);
    const unlock = lockBodyScroll();
    let blocked = false;
    const isTop = () => openStack[openStack.length - 1] === id;
    // Capture runs before any other window listener, so a Sheet that is about
    // to close on this same Esc is still in the DOM when we look.
    function onCapture() {
      blocked = !isTop() || modalAbove(panelRef.current);
    }
    function onKey(e: KeyboardEvent) {
      if (blocked || e.defaultPrevented) return;
      if (e.key === "Escape") {
        if (e.isComposing || e.keyCode === 229) return;
        e.preventDefault();
        setMaximized(false);
        return;
      }
      const panel = panelRef.current;
      if (e.key !== "Tab" || !panel) return;
      const items = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (!panel.contains(active)) {
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      } else if (e.shiftKey && active === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault();
        first.focus();
      }
    }
    // iOS keeps the layout viewport full height under the keyboard, and the
    // page cannot scroll: fit the frame to the visible area instead.
    const vv = window.visualViewport;
    function fitViewport() {
      const panel = panelRef.current;
      if (!panel || !vv) return;
      const covered = keyboardOpen(
        window.innerHeight,
        vv.height,
        isEditable(document.activeElement),
      );
      panel.style.height = covered ? `${Math.round(vv.height)}px` : "";
      panel.style.top = covered ? `${Math.round(vv.offsetTop)}px` : "";
    }
    const fitLater = () => requestAnimationFrame(fitViewport);
    window.addEventListener("keydown", onCapture, true);
    window.addEventListener("keydown", onKey);
    vv?.addEventListener("resize", fitViewport);
    vv?.addEventListener("scroll", fitViewport);
    document.addEventListener("focusin", fitLater);
    document.addEventListener("focusout", fitLater);
    return () => {
      window.removeEventListener("keydown", onCapture, true);
      window.removeEventListener("keydown", onKey);
      vv?.removeEventListener("resize", fitViewport);
      vv?.removeEventListener("scroll", fitViewport);
      document.removeEventListener("focusin", fitLater);
      document.removeEventListener("focusout", fitLater);
      frame?.style.removeProperty("height");
      frame?.style.removeProperty("top");
      unlock();
      const at = openStack.lastIndexOf(id);
      if (at >= 0) openStack.splice(at, 1);
    };
  }, [id, maximized, setMaximized]);

  const setMaximizedRef = useRef(setMaximized);
  useEffect(() => {
    setMaximizedRef.current = setMaximized;
  }, [setMaximized]);

  useEffect(() => {
    if (!maximized || !closeOnBack) return;
    const entry = { ...(window.history.state ?? {}), aquariumMaximized: id };
    if (backHandoff) {
      backHandoff = false;
      window.history.replaceState(entry, "");
    } else {
      window.history.pushState(entry, "");
    }
    let popped = false;
    const onPop = () => {
      popped = true;
      setMaximizedRef.current(false);
    };
    window.addEventListener("popstate", onPop);
    return () => {
      window.removeEventListener("popstate", onPop);
      if (popped || backHandoff) return;
      if (window.history.state?.aquariumMaximized === id) window.history.back();
    };
  }, [closeOnBack, id, maximized]);

  const ctx = useMemo(
    () => ({ maximized, setMaximized, toggle, title }),
    [maximized, setMaximized, toggle, title],
  );

  return (
    <MaximizableContext.Provider value={ctx}>
      <ToggleRefContext.Provider value={toggleRef}>
        <section
          {...rest}
          ref={panelRef}
          data-component={component}
          data-maximizable=""
          data-maximized={maximized ? "true" : "false"}
          role={maximized ? "dialog" : rest.role}
          aria-modal={maximized ? true : undefined}
          aria-label={maximized ? title : rest["aria-label"]}
          className={
            maximized ? `${MAXIMIZED_CLASS} ${maximizedClassName}` : className
          }
        >
          {maximized ? (
            <div
              data-maximized-strip
              className="mx-auto mb-2 flex w-full shrink-0 items-center gap-2 border-b border-[var(--color-border)] pb-2"
            >
              <h2 className="max-w-[70%] shrink-0 truncate text-sm font-semibold">
                {title}
              </h2>
              {status ? (
                <div className="min-w-0 flex-1 truncate text-xs text-[var(--color-muted)]">
                  {status}
                </div>
              ) : (
                <span className="flex-1" />
              )}
              <button
                ref={minimizeRef}
                type="button"
                data-action="minimize"
                aria-label={t("minimizeNamed", { name: title })}
                title={minimizeTitle ?? t("minimizeHint")}
                onClick={() => setMaximized(false)}
                className={maximizeButtonClass}
              >
                {minimizeLabel ?? t("minimize")}
              </button>
            </div>
          ) : null}
          <div
            data-maximizable-body
            className={
              maximized
                ? `flex min-h-0 flex-1 flex-col ${bodyClassName}`
                : "contents"
            }
          >
            {typeof children === "function"
              ? children({ maximized })
              : children}
          </div>
        </section>
      </ToggleRefContext.Provider>
    </MaximizableContext.Provider>
  );
}

/** "⤢ Maximize" for the panel's header; renders nothing while maximized
 *  (the strip's "⤡ Minimize" replaces it). */
export function MaximizeToggle({
  className = maximizeButtonClass,
  children,
  ...rest
}: {
  className?: string;
  /** Replaces the "⤢ Maximize" text (e.g. an icon); the accessible name stays. */
  children?: ReactNode;
} & Omit<HTMLAttributes<HTMLButtonElement>, "className" | "children" | "onClick">) {
  const t = useT("common");
  const ctx = useContext(MaximizableContext);
  const toggleRef = useContext(ToggleRefContext);
  if (!ctx) throw new Error("MaximizeToggle must be used inside <Maximizable>");
  if (ctx.maximized) return null;
  return (
    <button
      {...rest}
      ref={toggleRef}
      type="button"
      data-action="maximize"
      aria-label={rest["aria-label"] ?? t("maximizeNamed", { name: ctx.title })}
      title={rest.title ?? t("maximizeHint")}
      onClick={() => ctx.setMaximized(true)}
      className={className}
    >
      {children ?? t("maximize")}
    </button>
  );
}
