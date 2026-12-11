"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { AppIcon } from "@/components/tools/AppIcon";
import {
  deriveHealth,
  displayName,
  healthByName,
  isReady,
  openUrl,
  providerOf,
  sectionOf,
  type AppHealth,
  type ToolsHealthResponse,
} from "@/components/tools/toolsModel";
import { useT } from "@/i18n";
import type { Tool } from "@/types";

/**
 * Landing-page-only pinned tools bar, directly below FinishedView. Shows the
 * signed-in user's pinned internal apps in pin order (icon with title under
 * the icon, 2 lines max), ‹ › scroll when overflowing, and an "Edit pins"
 * link to `/tools`. Hidden entirely when nothing is pinned.
 */
export function ToolsView({
  tools,
  health,
  pins,
  className = "flex",
}: {
  tools: Tool[];
  health?: ToolsHealthResponse["health"] | Map<string, AppHealth>;
  pins: string[];
  className?: string;
}) {
  const t = useT("landing");
  const scroller = useRef<HTMLDivElement | null>(null);
  const [edges, setEdges] = useState({ left: false, right: false });

  const pinnedTools = useMemo(() => {
    if (!pins.length || !tools.length) return [];
    const localById = new Map<string, Tool>();
    for (const tool of tools) {
      if (sectionOf(tool) === "local") localById.set(tool.id, tool);
    }
    const seen = new Set<string>();
    const out: Tool[] = [];
    for (const id of pins) {
      if (seen.has(id)) continue;
      const tool = localById.get(id);
      if (!tool) continue;
      seen.add(id);
      out.push(tool);
    }
    return out;
  }, [tools, pins]);

  const healthMap = useMemo(() => {
    if (health instanceof Map) return health;
    return healthByName({ tools, health });
  }, [tools, health]);

  const measure = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    const left = el.scrollLeft > 1;
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
    setEdges((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
  }, []);

  useEffect(() => {
    measure();
    const el = scroller.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [measure, pinnedTools]);

  const page = (dir: -1 | 1) => {
    const el = scroller.current;
    if (!el) return;
    el.scrollBy({ left: dir * Math.max(120, el.clientWidth * 0.8), behavior: "smooth" });
  };

  if (pinnedTools.length === 0) return null;

  const arrow =
    "hidden lg:inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] disabled:invisible";

  return (
    <div
      data-component="ToolsView"
      className={`items-center gap-2 border-b border-[var(--color-border)] bg-[var(--color-bg)] py-2 pl-4 pr-3 lg:gap-3 ${className}`}
    >
      <span className="shrink-0 whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-[var(--color-muted)]">
        {t("toolsBar.label")}
      </span>
      <button
        type="button"
        aria-label={t("toolsBar.scrollLeft")}
        data-action="tools-scroll-left"
        data-appmcp-hint="Scroll pinned tools left"
        disabled={!edges.left}
        onClick={() => page(-1)}
        className={arrow}
      >
        <span aria-hidden>‹</span>
      </button>
      <div
        ref={scroller}
        role="list"
        aria-label={t("toolsBar.listLabel")}
        onScroll={measure}
        className="flex min-w-0 flex-1 snap-x snap-mandatory items-start gap-2 overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden lg:gap-3"
      >
        {pinnedTools.map((tool) => {
          const rawHealth = healthMap.get(tool.name);
          const appHealth = deriveHealth(tool, rawHealth);
          const provider = providerOf(tool, rawHealth);
          const name = displayName(tool);
          const url = openUrl(tool);
          const ready =
            isReady(tool, appHealth) ||
            (appHealth === "unknown" && tool.enabled && tool.build_state === "ready" && url !== null);
          const tileCls =
            "flex w-[4.75rem] shrink-0 snap-start flex-col items-center gap-1.5 rounded-[var(--radius-md)] px-1 py-1 text-center hover:bg-[var(--color-surface-2)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-accent)]";
          const content = (
            <>
              <AppIcon tool={tool} kind="local" provider={provider} health={appHealth} size={40} />
              <span
                data-testid="tools-bar-title"
                className="line-clamp-2 w-full break-words text-center text-[11.5px] leading-tight text-[var(--color-fg)]"
              >
                {name}
              </span>
            </>
          );
          return (
            <div
              key={tool.id}
              role="listitem"
              data-component="PinnedToolTile"
              data-tool-id={tool.id}
              className="contents"
            >
              {ready && url ? (
                <a
                  href={url}
                  target="_blank"
                  rel="noopener noreferrer"
                  title={name}
                  data-appmcp-hint="Open pinned internal app"
                  className={tileCls}
                >
                  {content}
                </a>
              ) : (
                <Link
                  href={`/tools/${encodeURIComponent(tool.name)}?mode=${tool.mode}`}
                  title={name}
                  data-appmcp-hint="Open pinned app details"
                  className={tileCls}
                >
                  {content}
                </Link>
              )}
            </div>
          );
        })}
      </div>
      <button
        type="button"
        aria-label={t("toolsBar.scrollRight")}
        data-action="tools-scroll-right"
        data-appmcp-hint="Scroll pinned tools right"
        disabled={!edges.right}
        onClick={() => page(1)}
        className={arrow}
      >
        <span aria-hidden>›</span>
      </button>
      <Link
        href="/tools"
        data-action="edit-tool-pins"
        data-appmcp-hint="Open Tools page to edit pinned apps"
        className="shrink-0 whitespace-nowrap rounded-[var(--radius-md)] px-1.5 py-1 text-xs font-medium text-[var(--color-accent)] hover:bg-[var(--color-surface-2)]"
      >
        {t("toolsBar.editPins")}
      </Link>
    </div>
  );
}
