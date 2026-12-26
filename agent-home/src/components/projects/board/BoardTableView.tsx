"use client";

import Link from "next/link";
import { useMemo, useState } from "react";

import type { ProjectBoardTask } from "@/types";

type SortKey = "title" | "column" | "assignee";

function taskColumn(task: ProjectBoardTask): string {
  return typeof task.column === "string" ? task.column : task.status;
}

/**
 * Compact scannable table view over the same filtered tasks as BoardView's lanes.
 */
export function BoardTableView({
  slug,
  tasks,
  cardRuns,
}: {
  slug: string;
  tasks: ProjectBoardTask[];
  cardRuns: Record<string, number>;
}) {
  const [sortBy, setSortBy] = useState<SortKey>("column");
  const [asc, setAsc] = useState(true);

  const sorted = useMemo(() => {
    const dir = asc ? 1 : -1;
    return [...tasks].sort((a, b) => {
      const av =
        sortBy === "title"
          ? a.title
          : sortBy === "assignee"
            ? a.assignee ?? ""
            : taskColumn(a);
      const bv =
        sortBy === "title"
          ? b.title
          : sortBy === "assignee"
            ? b.assignee ?? ""
            : taskColumn(b);
      return av.localeCompare(bv) * dir;
    });
  }, [tasks, sortBy, asc]);

  const toggleSort = (key: SortKey) => {
    if (sortBy === key) setAsc((v) => !v);
    else {
      setSortBy(key);
      setAsc(true);
    }
  };

  if (sorted.length === 0) {
    return (
      <p
        data-component="BoardTableView"
        className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 py-6 text-center text-xs text-[var(--color-muted)]"
      >
        No cards match the current filter.
      </p>
    );
  }

  return (
    <div
      data-component="BoardTableView"
      className="overflow-x-auto rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)]"
    >
      <table className="w-full border-collapse text-left text-xs">
        <thead className="border-b border-[var(--color-border)] bg-[var(--color-surface-2)] text-[11px] uppercase tracking-wide text-[var(--color-muted)]">
          <tr>
            <th className="px-3 py-2">
              <button
                type="button"
                data-appmcp-hint="Sort table by card title"
                onClick={() => toggleSort("title")}
                className="font-semibold hover:text-[var(--color-fg)]"
              >
                Card {sortBy === "title" ? (asc ? "↑" : "↓") : ""}
              </button>
            </th>
            <th className="px-3 py-2">
              <button
                type="button"
                data-appmcp-hint="Sort table by board stage"
                onClick={() => toggleSort("column")}
                className="font-semibold hover:text-[var(--color-fg)]"
              >
                Stage {sortBy === "column" ? (asc ? "↑" : "↓") : ""}
              </button>
            </th>
            <th className="px-3 py-2">
              <button
                type="button"
                data-appmcp-hint="Sort table by card assignee"
                onClick={() => toggleSort("assignee")}
                className="font-semibold hover:text-[var(--color-fg)]"
              >
                Assignee {sortBy === "assignee" ? (asc ? "↑" : "↓") : ""}
              </button>
            </th>
            <th className="px-3 py-2 font-semibold">Run</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((task) => {
            const runNo = cardRuns[task.id];
            return (
              <tr
                key={task.id}
                className="border-b border-[var(--color-border)] last:border-b-0 hover:bg-[var(--color-surface-2)]/60"
              >
                <td className="px-3 py-2 font-medium text-[var(--color-fg)]">
                  <Link
                    href={`/projects/${encodeURIComponent(slug)}/cards/${encodeURIComponent(task.id)}`}
                    data-appmcp-hint={`Open card ${task.title}`}
                    className="hover:text-[var(--color-accent)] hover:underline"
                  >
                    {task.title}
                  </Link>
                </td>
                <td className="whitespace-nowrap px-3 py-2">
                  <span className="rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2 py-0.5 text-[11px] text-[var(--color-muted)]">
                    {taskColumn(task).replace(/_/g, " ")}
                  </span>
                </td>
                <td className="whitespace-nowrap px-3 py-2 text-[var(--color-muted)]">
                  {task.assignee || "—"}
                </td>
                <td className="whitespace-nowrap px-3 py-2 text-[var(--color-muted)]">
                  {runNo ? `#${runNo}` : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
