"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { useT } from "@/i18n";
import type { PinnedProject } from "@/types";

type TileState = "running" | "needsYou" | "idle";

function tileState(project: PinnedProject): TileState {
  const run = project.latest_run?.status;
  if (run === "running" || run === "waiting") return "running";
  if (
    project.health !== "ok" ||
    run === "blocked" ||
    (project.output_rollup?.awaiting_acceptance ?? 0) > 0
  ) {
    return "needsYou";
  }
  return "idle";
}

const DOT: Record<TileState, string> = {
  running: "bg-[var(--color-accent)]",
  needsYou: "bg-[var(--color-warn)]",
  idle: "bg-[var(--color-border)]",
};

/**
 * Landing-page pinned projects bar, directly above the pinned Tools bar and
 * built the same way: the signed-in user's pinned projects in pin order (the
 * project number in a badge, the name under it on 2 lines max, a status dot),
 * ‹ › scroll when overflowing, and an "Edit pins" link to `/projects`.
 * Hidden entirely when nothing is pinned.
 */
export function ProjectsView({
  projects,
  className = "flex",
  editPins = true,
}: {
  projects: PinnedProject[];
  className?: string;
  /** Show "Edit pins"; off for roles whose Projects page is hidden. */
  editPins?: boolean;
}) {
  const t = useT("landing");
  const scroller = useRef<HTMLDivElement | null>(null);
  const [edges, setEdges] = useState({ left: false, right: false });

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
  }, [measure, projects]);

  const page = (dir: -1 | 1) => {
    const el = scroller.current;
    if (!el) return;
    el.scrollBy({ left: dir * Math.max(120, el.clientWidth * 0.8), behavior: "smooth" });
  };

  if (projects.length === 0) return null;

  const arrow =
    "hidden lg:inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)] disabled:invisible";
  const tileCls =
    "flex w-[4.75rem] shrink-0 snap-start flex-col items-center gap-1.5 rounded-[var(--radius-md)] px-1 py-1 text-center hover:bg-[var(--color-surface-2)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-accent)]";

  return (
    <div
      data-component="ProjectsView"
      className={`items-center gap-2 border-b border-[var(--color-border)] bg-[var(--color-bg)] py-2 pl-4 pr-3 lg:gap-3 ${className}`}
    >
      <span className="shrink-0 whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-[var(--color-muted)]">
        {t("projectsBar.label")}
      </span>
      <button
        type="button"
        aria-label={t("projectsBar.scrollLeft")}
        data-action="projects-scroll-left"
        data-appmcp-hint="Scroll pinned projects left"
        disabled={!edges.left}
        onClick={() => page(-1)}
        className={arrow}
      >
        <span aria-hidden>‹</span>
      </button>
      <div
        ref={scroller}
        role="list"
        aria-label={t("projectsBar.listLabel")}
        onScroll={measure}
        className="flex min-w-0 flex-1 snap-x snap-mandatory items-start gap-2 overflow-x-auto overscroll-x-contain [scrollbar-width:none] [&::-webkit-scrollbar]:hidden lg:gap-3"
      >
        {projects.map((project) => {
          const state = tileState(project);
          const label = project.ref ? `${project.ref} · ${project.name}` : project.name;
          return (
            <div
              key={project.id}
              role="listitem"
              data-component="PinnedProjectTile"
              data-project-id={project.id}
              data-state={state}
              className="contents"
            >
              <Link
                href={`/projects/${encodeURIComponent(project.slug)}`}
                title={`${label} — ${t(`projectsBar.state.${state}`)}`}
                data-appmcp-hint="Open pinned project"
                className={tileCls}
              >
                <span className="relative inline-flex h-10 min-w-10 items-center justify-center rounded-[var(--radius-md)] bg-[var(--color-surface-2)] px-1.5 font-mono text-sm font-semibold text-[var(--color-fg)]">
                  <span data-testid="projects-bar-ref">{project.ref ?? project.name.slice(0, 1).toUpperCase()}</span>
                  <span
                    aria-hidden
                    className={`absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full ring-2 ring-[var(--color-bg)] ${DOT[state]}`}
                  />
                </span>
                <span
                  data-testid="projects-bar-title"
                  className="line-clamp-2 w-full break-words text-center text-[11.5px] leading-tight text-[var(--color-fg)]"
                >
                  {project.name}
                </span>
              </Link>
            </div>
          );
        })}
      </div>
      <button
        type="button"
        aria-label={t("projectsBar.scrollRight")}
        data-action="projects-scroll-right"
        data-appmcp-hint="Scroll pinned projects right"
        disabled={!edges.right}
        onClick={() => page(1)}
        className={arrow}
      >
        <span aria-hidden>›</span>
      </button>
      {editPins ? (
      <Link
        href="/projects"
        data-action="edit-project-pins"
        data-appmcp-hint="Open Projects page to edit pinned projects"
        className="shrink-0 whitespace-nowrap rounded-[var(--radius-md)] px-1.5 py-1 text-xs font-medium text-[var(--color-accent)] hover:bg-[var(--color-surface-2)]"
      >
        {t("projectsBar.editPins")}
      </Link>
      ) : null}
    </div>
  );
}
