"use client";

import { QueueChip } from "@/components/queue/QueueChip";
import type { QueuePositionRef } from "@/types";

/**
 * Thin adapter over the shared `QueueChip` for surfaces that carry a
 * `QueuePositionRef` (`{ position, resource, resource_label }`).
 */
export function QueuePositionChip({
  queue,
}: {
  queue: QueuePositionRef;
  href?: string;
}) {
  return (
    <span data-component="QueuePositionChip" className="inline-flex">
      <QueueChip
        position={queue.position}
        resource={queue.resource}
        resourceLabel={queue.resource_label}
        size="sm"
      />
    </span>
  );
}
