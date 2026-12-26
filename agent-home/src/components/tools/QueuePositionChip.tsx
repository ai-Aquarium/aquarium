"use client";

import Link from "next/link";

import { useT } from "@/i18n/client";
import type { QueuePositionRef } from "@/types";

function ClockIcon() {
  return (
    <svg
      width="12"
      height="12"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="10" />
      <polyline points="12 6 12 12 16 14" />
    </svg>
  );
}

/**
 * Minimal local `Waiting · #N in <resource>` amber queue chip (Figma 272-483).
 * Links to `/queue#<resource>`. Can be replaced by the shared chip component
 * from PR #1461's UI once merged.
 */
export function QueuePositionChip({
  queue,
  href,
}: {
  queue: QueuePositionRef;
  href?: string;
}) {
  const t = useT("tools");
  const label = t("clone.queueWaiting", {
    position: queue.position,
    resource: queue.resource_label,
  });
  const target = href ?? `/queue#${encodeURIComponent(queue.resource)}`;

  return (
    <Link
      href={target}
      data-component="QueuePositionChip"
      data-resource={queue.resource}
      data-position={queue.position}
      data-appmcp-hint={`View queue position #${queue.position} in ${queue.resource_label}`}
      className="inline-flex items-center gap-1.5 rounded-full border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-2.5 py-0.5 text-xs font-medium text-[var(--color-warn-text)] transition-opacity hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"
    >
      <ClockIcon />
      <span>{label}</span>
    </Link>
  );
}
