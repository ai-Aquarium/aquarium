"use client";

import Link from "next/link";

import { resolveResourceLabel } from "@/components/queue/queue-helpers";
import { useT } from "@/i18n/client";

export interface QueueChipProps {
  /** 1-based position in the waiting line for this resource. */
  position: number;
  /** Machine resource name (e.g. `"model"`, `"app-build"`, `"web-capture"`). */
  resource: string;
  /** Optional i18n key from backend (e.g. `"queue.resource.appBuild"`). */
  resourceLabelKey?: string | null;
  /** Fallback human label from backend (e.g. `"App builds"`). */
  resourceLabel?: string | null;
  /** Visual size: `"md"` (default, 12px) or `"sm"` (compact, 11px). */
  size?: "sm" | "md";
  className?: string;
}

/**
 * Reusable shared queue chip: `Waiting · #<position> in <resource.label> →`.
 *
 * Used wherever work waits for a box-wide resource (Chat, Project steps, App
 * cards, Clone progress). Clicking opens `/queue#<resource>` scrolled to that
 * resource section.
 */
export function QueueChip({
  position,
  resource,
  resourceLabelKey,
  resourceLabel,
  size = "md",
  className = "",
}: QueueChipProps) {
  const t = useT("queue");
  const label = resolveResourceLabel(
    { name: resource, label_key: resourceLabelKey ?? undefined, label: resourceLabel ?? undefined },
    t,
  );
  const text = t("chip.waitingIn", { position, resource: label });
  const href = `/queue#${encodeURIComponent(resource)}`;
  const sizeClass =
    size === "sm" ? "px-2.5 py-0.5 text-[11px]" : "px-3 py-1 text-[12px]";

  return (
    <Link
      href={href}
      data-component="QueueChip"
      data-resource={resource}
      data-position={position}
      data-appmcp-hint={`Open work queue at ${label}`}
      title={t("chip.openQueueTitle", { resource: label })}
      className={`inline-flex max-w-full items-center gap-1.5 rounded-full border border-[var(--color-warn)]/45 bg-[var(--color-attention-bg)] font-medium leading-tight text-[var(--color-warn-text)] transition hover:border-[var(--color-warn)]/75 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent)] ${sizeClass} ${className}`}
    >
      <svg
        width={size === "sm" ? 12 : 13}
        height={size === "sm" ? 12 : 13}
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className="shrink-0"
      >
        <circle cx="8" cy="8" r="6" />
        <path d="M8 4.8V8l2.2 1.4" />
      </svg>
      <span className="truncate">{text}</span>
      <span aria-hidden="true" className="shrink-0">
        →
      </span>
    </Link>
  );
}
