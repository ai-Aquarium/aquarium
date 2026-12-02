"use client";

import { useEffect, useState } from "react";

import { MemoryMap } from "@/components/memory/MemoryMap";
import type { MemoryProjection } from "@/types";

/**
 * FG-39: the memories filed under this project, on the same map coordinates
 * as the Memory page, filtered to the project. New memories appear after the
 * nightly map refresh.
 */
export function ProjectMemoryMap({
  projectId,
  fetchImpl,
}: {
  projectId: string;
  fetchImpl?: typeof fetch;
}) {
  const [open, setOpen] = useState(false);
  const [projection, setProjection] = useState<MemoryProjection | null>(null);
  const [unavailable, setUnavailable] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    const doFetch = fetchImpl ?? globalThis.fetch;
    (async () => {
      try {
        const res = await doFetch(
          `/api/memory/projection?scope=${encodeURIComponent(`project:${projectId}`)}`,
        );
        if (!res.ok) {
          if (!cancelled) {
            setUnavailable(
              res.status === 403
                ? "Your role can't open memory maps."
                : "The memory map couldn't be loaded. Try again later.",
            );
          }
          return;
        }
        const data: MemoryProjection = await res.json();
        if (!cancelled) setProjection(data);
      } catch {
        if (!cancelled) setUnavailable("The memory map couldn't be loaded. Try again later.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, projectId, fetchImpl]);

  if (!open) {
    return (
      <button
        type="button"
        data-component="ProjectMemoryMapOpen"
        data-appmcp-hint="Show the map of memories filed under this project"
        onClick={() => setOpen(true)}
        className="self-start text-xs text-[var(--color-accent)] underline"
      >
        Show this project&apos;s memory map
      </button>
    );
  }
  if (unavailable) {
    return (
      <p data-component="ProjectMemoryMapUnavailable" className="text-xs text-[var(--color-muted)]">
        {unavailable}
      </p>
    );
  }
  if (!projection) return null;
  if (projection.points.length === 0) {
    return (
      <p data-component="ProjectMemoryMapEmpty" className="text-xs text-[var(--color-muted)]">
        Nothing is filed under this project&apos;s memory yet. What the agent
        learns in this project&apos;s chats, runs and cards appears here after
        the nightly map refresh.
      </p>
    );
  }
  return (
    <div data-component="ProjectMemoryMap" className="flex flex-col gap-1">
      <p className="text-xs font-medium">
        Filed under this project ({projection.total_points ?? projection.points.length})
      </p>
      <MemoryMap projection={projection} queryResult={null} />
    </div>
  );
}
