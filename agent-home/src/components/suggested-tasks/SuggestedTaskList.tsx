"use client";

import { useState } from "react";

import { InlineAlert } from "@/components/ui/InlineAlert";
import { withTargetProfileQuery } from "@/lib/chat/profile";
import { post } from "@/lib/post";
import { useAction } from "@/lib/use-action";
import { snoozeUntil, type SnoozeOption } from "@/lib/suggested-tasks/channels";
import type { SuggestedTask } from "@/types";

import { StartTaskSheet } from "./StartTaskSheet";
import { SuggestedTaskCard } from "./SuggestedTaskCard";
import { announceSuggestedTasksChanged } from "./useSuggestedTasks";

/**
 * Suggested-task cards plus what their buttons open: the Start task sheet,
 * and Snooze / Dismiss with a one-line result. `onRemoved` lets the owner
 * drop the row before its re-read lands.
 */
export function SuggestedTaskList({
  tasks,
  compact = false,
  canStart = true,
  profile,
  onRemoved,
  layout = "list",
  onDetails,
}: {
  tasks: SuggestedTask[];
  compact?: boolean;
  canStart?: boolean;
  /** Profile the tasks belong to; scopes Snooze / Dismiss / Start task when set. */
  profile?: string;
  onRemoved?: (todoId: string) => void;
  /** `grid`: up to three across on wide screens (Projects strip). */
  layout?: "list" | "grid";
  onDetails?: (task: SuggestedTask) => void;
}) {
  const [starting, setStarting] = useState<SuggestedTask | null>(null);
  const [notice, setNotice] = useState<{ tone: "success" | "danger"; text: string } | null>(null);
  const { run } = useAction(async (task: SuggestedTask, verb: "snooze" | "dismiss", option?: SnoozeOption) => {
    const id = encodeURIComponent(task.todo.id);
    const label = task.todo.ref ?? task.todo.title;
    const scope = (path: string) => (profile ? withTargetProfileQuery(path, profile) : path);
    const error =
      verb === "snooze"
        ? await post(scope(`/api/suggested-tasks/${id}/snooze`), { until: snoozeUntil(option?.ms ?? 0).toISOString() })
        : await post(scope(`/api/suggested-tasks/${id}/dismiss`));
    if (error) {
      setNotice({ tone: "danger", text: error });
      return;
    }
    setNotice({
      tone: "success",
      text: verb === "snooze" ? `Snoozed ${label} for ${option?.label ?? "a while"}.` : `Dismissed ${label}.`,
    });
    onRemoved?.(task.todo.id);
    announceSuggestedTasksChanged();
  });

  return (
    <div data-component="SuggestedTaskList" className="flex flex-col gap-2">
      {notice ? <InlineAlert tone={notice.tone}>{notice.text}</InlineAlert> : null}
      <div
        className={
          layout === "grid"
            ? "grid gap-2 md:grid-cols-2 xl:grid-cols-3"
            : "flex flex-col gap-2"
        }
      >
        {tasks.map((task) => (
          <SuggestedTaskCard
            key={task.todo.id}
            task={task}
            compact={compact}
            canStart={canStart}
            onWork={setStarting}
            onSnooze={(t, o) => run(t, "snooze", o)}
            onDismiss={(t) => run(t, "dismiss")}
            onDetails={onDetails}
          />
        ))}
      </div>
      {starting ? <StartTaskSheet task={starting} profile={profile} onClose={() => setStarting(null)} /> : null}
    </div>
  );
}
