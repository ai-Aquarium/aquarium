"use client";

import Link from "next/link";
import { useId, useMemo, useState } from "react";

import {
  boardTasks,
  groupIntoLanes,
  type LaneKey,
} from "@/components/projects/board/model";
import { openRun, runProgressFromBoard } from "@/components/projects/dashboard/derive";
import { stepDeps, stepLevels } from "@/components/projects/cards/stepCards";
import type { ProjectTabProps } from "@/components/projects/tabs/types";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { ActionError } from "@/components/projects/ActionError";
import { QueueChip } from "@/components/queue/QueueChip";
import {
  matchCardQueuePosition,
  useMyQueuePositions,
} from "@/components/queue/useMyQueuePositions";
import { useT } from "@/i18n";
import { Pill } from "@/components/ui/Pill";
import type { PlaybookStep, ProjectBoardTask, WorkQueueMyPosition } from "@/types";

/**
 * The Cards step (redesign, frames "Cards step (Kanban)" and "(Graph)"): a
 * Kanban⇄Graph workspace over the project board. Kanban folds the board's
 * eight stages into Ready / Running / Needs you / Done; Graph lays cards
 * out by their plan-step dependency level with arrows for `depends_on`.
 * Clicking a card opens the 300px detail panel on the right.
 *
 * Approximations vs the mockup (documented in the plan file): cards don't
 * carry per-card In:/Out: specs or input/output chips, so tiles and the
 * panel omit them; "Regenerate" asks the agent to re-draft the plan
 * (`POST /playbook/draft`); the approval row is read-only.
 */
export function CardsStep({
  project,
  board,
  playbook,
  canLead,
  onDiscussInChat,
  compact = false,
  onMaximize,
}: ProjectTabProps) {
  const t = useT("projects");
  const action = useProjectAction();
  const regen = useProjectAction();
  const [view, setView] = useState<"kanban" | "graph">("kanban");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [cardTitle, setCardTitle] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const myQueuePositions = useMyQueuePositions({ enabled: Boolean(board) });
  const queuePositionFor = (taskId: string): WorkQueueMyPosition | null =>
    matchCardQueuePosition(myQueuePositions, taskId, project.id);

  const tasks = useMemo(() => boardTasks(board), [board]);
  const lanes = useMemo(() => groupIntoLanes(tasks), [tasks]);
  const steps = useMemo(
    () => playbook?.active?.steps ?? [],
    [playbook],
  );
  const stepIndex = useMemo(
    () => new Map(steps.map((s, i) => [s.key, i])),
    [steps],
  );
  const stepOf = (task: ProjectBoardTask): PlaybookStep | null => {
    const key = task.current_step_key ?? task.run_step_key;
    return steps.find((s) => s.key === key) ?? null;
  };

  const selected = tasks.find((tk) => tk.id === selectedId) ?? null;
  const canEdit = canLead && !project.archived;
  const liveRun = openRun(project);
  const liveProgress = useMemo(
    () => (liveRun ? runProgressFromBoard(liveRun.run_no, board, true) : null),
    [liveRun, board],
  );
  const latestRun = project.runs.length
    ? project.runs.reduce((a, b) => (b.run_no > a.run_no ? b : a))
    : null;

  async function addCard() {
    const title = draft.trim();
    if (!title) return;
    const result = await action.run(
      `/api/projects/${encodeURIComponent(project.slug)}/cards`,
      { method: "POST", body: { title } },
    );
    if (result?.ok) {
      setDraft("");
      setCardTitle(null);
    }
  }

  if (compact) {
    return (
      <div data-component="CardsStep" data-compact="true" className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <h2 className="text-sm font-semibold">{t("cardsStep.title")}</h2>
          {tasks.length > 0 ? <Pill tone="muted">{tasks.length}</Pill> : null}
          <span className="ml-auto flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setCardTitle((v) => (v === null ? "" : null))}
              disabled={!canEdit}
              data-appmcp-hint="Add a card by hand"
              className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-2.5 py-1 text-xs font-semibold disabled:opacity-50"
            >
              {t("cardsStep.addCard")}
            </button>
          </span>
        </div>

        {cardTitle !== null ? (
          <form
            className="flex gap-1.5"
            onSubmit={(e) => {
              e.preventDefault();
              void addCard();
            }}
          >
            <input
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder={t("cardsStep.cardTitle")}
              data-appmcp-hint="Title for the new card"
              className="min-w-0 flex-1 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-transparent px-2.5 py-1.5 text-xs outline-none focus:border-[var(--color-accent)]"
            />
            <button
              type="submit"
              disabled={action.busy || !draft.trim()}
              data-appmcp-hint="Create the card"
              className="rounded-[var(--radius-md)] bg-[var(--color-accent)] px-2.5 py-1.5 text-xs font-semibold text-[var(--color-accent-fg)] disabled:opacity-50"
            >
              {t("cardsStep.create")}
            </button>
          </form>
        ) : null}
        <ActionError action={action} className="text-xs text-[var(--color-danger)]" />

        {liveProgress && liveProgress.total > 0 ? (
          <p data-component="CardsRunProgress" className="text-xs text-[var(--color-muted)] tabular-nums">
            {t("cardsStep.runProgress", {
              run: liveProgress.runNo,
              done: liveProgress.done,
              total: liveProgress.total,
            })}
          </p>
        ) : null}

        {tasks.length === 0 ? (
          <p className="rounded-[var(--radius-md)] border border-dashed border-[var(--color-border)] px-3 py-4 text-center text-xs text-[var(--color-muted)]">
            {t("cardsStep.empty")}
          </p>
        ) : (
          <ul data-testid="cards-compact-list" className="flex flex-col gap-2">
            {LANE_ORDER.flatMap((lane) =>
              lanes[lane].map((task) => {
                const stepKey = task.current_step_key ?? task.run_step_key;
                const stepNo =
                  stepKey != null
                    ? (stepIndex.get(stepKey) ?? null)
                    : null;
                const waiting = (task.pending_approvals?.length ?? 0) > 0;
                const isSelected = task.id === selectedId;
                return (
                  <li key={task.id}>
                    <button
                      type="button"
                      onClick={() => setSelectedId(isSelected ? null : task.id)}
                      data-card={task.id}
                      data-appmcp-hint="Open this card's details"
                      className={`flex w-full min-w-0 flex-col gap-1 rounded-[var(--radius-md)] border px-2.5 py-2 text-left ${
                        isSelected
                          ? "border-[var(--color-accent)] bg-[var(--color-surface-2)]"
                          : waiting
                            ? "border-[var(--color-warn)] bg-[var(--color-surface)]"
                            : "border-[var(--color-border)] bg-[var(--color-surface)]"
                      }`}
                    >
                      <span className="flex items-center gap-1.5 text-[11px] text-[var(--color-muted)]">
                        <span
                          aria-hidden
                          className={`inline-block h-2 w-2 shrink-0 rounded-full ${
                            lane === "done"
                              ? "bg-[var(--color-success)]"
                              : lane === "working"
                                ? "bg-[var(--color-accent)]"
                                : lane === "waiting"
                                  ? "bg-[var(--color-warn)]"
                                  : "bg-[var(--color-muted)]"
                          }`}
                        />
                        <span>{t(`cardsStep.${lane}`)}</span>
                        {stepNo != null ? <span>· #{stepNo + 1}</span> : task.ref ? <span>· {task.ref}</span> : null}
                        {waiting ? <Pill tone="warning">{t("cardsStep.approval")}</Pill> : null}
                      </span>
                      <span className="truncate text-xs font-medium text-[var(--color-fg)]">
                        {task.title}
                      </span>
                      {task.assignee ? (
                        <span className="text-[11px] text-[var(--color-muted)]">{task.assignee}</span>
                      ) : null}
                    </button>
                    {(() => {
                      const qPos = queuePositionFor(task.id);
                      return qPos ? (
                        <div className="mt-1">
                          <QueueChip
                            position={qPos.position}
                            resource={qPos.resource}
                            resourceLabel={qPos.resource_label}
                            resourceLabelKey={qPos.resource_label_key}
                            size="sm"
                          />
                        </div>
                      ) : null;
                    })()}
                  </li>
                );
              }),
            )}
          </ul>
        )}

        {selected ? (
          <CardPanel
            task={selected}
            step={stepOf(selected)}
            stepNo={
              selected.current_step_key != null
                ? (stepIndex.get(selected.current_step_key) ?? null)
                : null
            }
            planRev={playbook?.active?.rev ?? null}
            slug={project.slug}
            onClose={() => setSelectedId(null)}
            onAsk={() =>
              onDiscussInChat?.(
                `Card ${selected.ref ?? selected.id}: ${selected.title}`,
              )
            }
            t={t}
          />
        ) : null}

        {onMaximize ? (
          <button
            type="button"
            onClick={onMaximize}
            data-action="maximize-cards"
            data-appmcp-hint="Maximize the left panel to view Kanban and Graph"
            className="rounded-[var(--radius-md)] border border-dashed border-[var(--color-border)] px-3 py-2 text-center text-xs font-medium text-[var(--color-muted)] hover:border-[var(--color-accent)] hover:text-[var(--color-fg)]"
          >
            {t("cardsStep.maximizeForBoard")}
          </button>
        ) : null}
      </div>
    );
  }

  return (
    <div
      data-component="CardsStep"
      className="grid min-w-0 gap-4 xl:grid-cols-[minmax(0,1fr)_300px]"
    >
      <div className="flex min-w-0 flex-col gap-3 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
        {/* Toolbar */}
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold">{t("cardsStep.title")}</h2>
          <span
            role="tablist"
            aria-label={t("cardsStep.viewToggle")}
            className="flex rounded-[var(--radius-md)] border border-[var(--color-border)] p-0.5"
          >
            {(["kanban", "graph"] as const).map((v) => (
              <button
                key={v}
                type="button"
                role="tab"
                aria-selected={view === v}
                onClick={() => setView(v)}
                data-appmcp-hint={`Show the cards as a ${v}`}
                className={`rounded-[var(--radius-sm)] px-2.5 py-1 text-xs font-semibold ${
                  view === v
                    ? "bg-[var(--color-surface-2)] text-[var(--color-fg)]"
                    : "text-[var(--color-muted)]"
                }`}
              >
                {t(`cardsStep.${v}`)}
              </button>
            ))}
          </span>
          <span className="text-xs text-[var(--color-muted)]">
            {playbook?.active ? `From Plan v${playbook.active.rev}` : ""}
            {latestRun ? ` · status from R${latestRun.run_no}` : ""}
          </span>
          <span className="ml-auto flex items-center gap-1.5">
            <button
              type="button"
              onClick={() =>
                void regen.run(
                  `/api/projects/${encodeURIComponent(project.slug)}/playbook/draft`,
                  { method: "POST" },
                )
              }
              disabled={!canEdit || regen.busy}
              data-appmcp-hint="Ask the agent to re-draft the plan and its cards"
              className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-1.5 text-xs font-semibold disabled:opacity-50"
            >
              {t("cardsStep.regenerate")}
            </button>
            <button
              type="button"
              onClick={() => setCardTitle((v) => (v === null ? "" : null))}
              disabled={!canEdit}
              data-appmcp-hint="Add a card by hand"
              className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-1.5 text-xs font-semibold disabled:opacity-50"
            >
              {t("cardsStep.addCard")}
            </button>
          </span>
        </div>

        {cardTitle !== null ? (
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              void addCard();
            }}
          >
            <input
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder={t("cardsStep.cardTitle")}
              data-appmcp-hint="Title for the new card"
              className="min-w-0 flex-1 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-transparent px-3 py-1.5 text-sm outline-none focus:border-[var(--color-accent)]"
            />
            <button
              type="submit"
              disabled={action.busy || !draft.trim()}
              data-appmcp-hint="Create the card"
              className="rounded-[var(--radius-md)] bg-[var(--color-accent)] px-3 py-1.5 text-xs font-semibold text-[var(--color-accent-fg)] disabled:opacity-50"
            >
              {t("cardsStep.create")}
            </button>
          </form>
        ) : null}
        <ActionError
          action={action}
          className="text-xs text-[var(--color-danger)]"
        />
        <ActionError
          action={regen}
          className="text-xs text-[var(--color-danger)]"
        />

        {view === "kanban" ? (
          <Kanban
            lanes={lanes}
            stepIndex={stepIndex}
            selectedId={selectedId}
            onSelect={setSelectedId}
            queuePositionFor={queuePositionFor}
            t={t}
          />
        ) : (
          <Graph
            tasks={tasks}
            steps={steps}
            stepIndex={stepIndex}
            selectedId={selectedId}
            onSelect={setSelectedId}
            t={t}
          />
        )}
      </div>

      {selected ? (
        <CardPanel
          task={selected}
          step={stepOf(selected)}
          stepNo={
            selected.current_step_key != null
              ? (stepIndex.get(selected.current_step_key) ?? null)
              : null
          }
          planRev={playbook?.active?.rev ?? null}
          slug={project.slug}
          queuePosition={queuePositionFor(selected.id)}
          onClose={() => setSelectedId(null)}
          onAsk={() =>
            onDiscussInChat?.(
              `Card ${selected.ref ?? selected.id}: ${selected.title}`,
            )
          }
          t={t}
        />
      ) : null}
    </div>
  );
}

const LANE_ORDER: LaneKey[] = ["up_next", "working", "waiting", "done"];

function Kanban({
  lanes,
  stepIndex,
  selectedId,
  onSelect,
  queuePositionFor,
  t,
}: {
  lanes: Record<LaneKey, ProjectBoardTask[]>;
  stepIndex: Map<string, number>;
  selectedId: string | null;
  onSelect: (id: string) => void;
  queuePositionFor: (taskId: string) => WorkQueueMyPosition | null;
  t: (k: string) => string;
}) {
  return (
    <div className="grid gap-3 md:grid-cols-4" data-testid="cards-kanban">
      {LANE_ORDER.map((lane) => (
        <div key={lane} className="flex min-w-0 flex-col gap-2">
          <p className="text-xs font-semibold">
            <span
              className={`mr-1.5 inline-block h-2 w-2 rounded-full ${
                lane === "done"
                  ? "bg-[var(--color-success)]"
                  : lane === "working"
                    ? "bg-[var(--color-accent)]"
                    : lane === "waiting"
                      ? "bg-[var(--color-warn)]"
                      : "bg-[var(--color-muted)]"
              }`}
            />
            {t(`cardsStep.${lane}`)} {lanes[lane].length}
          </p>
          {lanes[lane].length === 0 ? (
            <p className="rounded-[var(--radius-md)] border border-dashed border-[var(--color-border)] px-3 py-4 text-center text-xs text-[var(--color-muted)]">
              {t("cardsStep.laneEmpty")}
            </p>
          ) : (
            lanes[lane].map((task) => (
              <CardTile
                key={task.id}
                task={task}
                stepNo={
                  task.current_step_key != null
                    ? (stepIndex.get(task.current_step_key) ?? null)
                    : null
                }
                selected={task.id === selectedId}
                queuePosition={queuePositionFor(task.id)}
                onSelect={onSelect}
                t={t}
              />
            ))
          )}
        </div>
      ))}
    </div>
  );
}

function CardTile({
  task,
  stepNo,
  selected,
  queuePosition,
  onSelect,
  t,
}: {
  task: ProjectBoardTask;
  stepNo: number | null;
  selected: boolean;
  queuePosition?: WorkQueueMyPosition | null;
  onSelect: (id: string) => void;
  t: (k: string) => string;
}) {
  const waiting = (task.pending_approvals?.length ?? 0) > 0;
  return (
    <div
      className={`flex min-w-0 flex-col gap-1 rounded-[var(--radius-md)] border px-3 py-2 ${
        selected
          ? "border-[var(--color-accent)]"
          : waiting
            ? "border-[var(--color-warn)]"
            : "border-[var(--color-border)]"
      } bg-[var(--color-surface)]`}
    >
      <button
        type="button"
        onClick={() => onSelect(task.id)}
        data-card={task.id}
        data-appmcp-hint="Open this card's details"
        className="flex min-w-0 flex-col gap-1 text-left"
      >
        <span className="flex items-center gap-2 text-xs text-[var(--color-muted)]">
          {stepNo != null ? stepNo + 1 : task.ref ?? ""}
          {waiting ? <Pill tone="warning">{t("cardsStep.approval")}</Pill> : null}
        </span>
        <span className="truncate text-sm font-medium">{task.title}</span>
        <span className="flex items-center gap-1.5 text-xs">
          {task.assignee ? <Pill tone="muted">{task.assignee}</Pill> : null}
          <Pill tone="muted">
            {task.assignment?.assigned_by === "manual"
              ? t("cardsStep.edited")
              : t("cardsStep.auto")}
          </Pill>
        </span>
      </button>
      {queuePosition ? (
        <div className="pt-0.5">
          <QueueChip
            position={queuePosition.position}
            resource={queuePosition.resource}
            resourceLabel={queuePosition.resource_label}
            resourceLabelKey={queuePosition.resource_label_key}
            size="sm"
          />
        </div>
      ) : null}
    </div>
  );
}

const GRAPH_NODE_W = 150;
const GRAPH_NODE_H = 68;
const GRAPH_GAP_X = 56;
const GRAPH_GAP_Y = 16;
const GRAPH_ROW_LABEL = 22;
const GRAPH_PAD = 20;

export interface CardGraphNode {
  task: ProjectBoardTask;
  x: number;
  y: number;
}

export interface CardGraphLayout {
  nodes: CardGraphNode[];
  edges: { from: string; to: string }[];
  rows: { runNo: number | null; y: number }[];
  width: number;
  height: number;
}

/**
 * Cards laid out left→right by their plan step's dependency level, one row
 * per run (newest first, cards outside any run last), with an edge for every
 * `depends_on` between two cards of the same run. A card's step is its
 * `current_step_key`, else the step its run made it for (`run_step_key`) —
 * run cards usually leave `current_step_key` empty.
 */
export function cardGraphLayout(
  tasks: ProjectBoardTask[],
  steps: PlaybookStep[],
): CardGraphLayout {
  const stepOf = (task: ProjectBoardTask) =>
    task.current_step_key ?? task.run_step_key ?? null;
  const runOf = (task: ProjectBoardTask) => task.run_no ?? null;
  const levels = stepLevels(steps);
  const order = new Map(steps.map((s, i) => [s.key, i]));
  const byKey = new Map(steps.map((s) => [s.key, s]));

  const rowKeys = [...new Set(tasks.map(runOf))].sort((a, b) =>
    a == null ? 1 : b == null ? -1 : b - a,
  );
  const labelled = rowKeys.length > 1 || rowKeys[0] != null;
  const nodes: CardGraphNode[] = [];
  const edges: { from: string; to: string }[] = [];
  const rows: { runNo: number | null; y: number }[] = [];
  let y = GRAPH_PAD;
  let maxLevel = 0;
  for (const runNo of rowKeys) {
    const rowTasks = tasks
      .filter((task) => runOf(task) === runNo)
      .sort((a, b) => {
        const ka = stepOf(a);
        const kb = stepOf(b);
        return (
          (ka != null ? (order.get(ka) ?? 999) : 999) -
            (kb != null ? (order.get(kb) ?? 999) : 999) || a.created_at - b.created_at
        );
      });
    rows.push({ runNo, y });
    const top = y + (labelled ? GRAPH_ROW_LABEL : 0);
    const perLevel = new Map<number, number>();
    const cardOfStep = new Map<string, ProjectBoardTask>();
    for (const task of rowTasks) {
      const key = stepOf(task);
      const level = key != null ? (levels.get(key) ?? 0) : 0;
      maxLevel = Math.max(maxLevel, level);
      const slot = perLevel.get(level) ?? 0;
      perLevel.set(level, slot + 1);
      nodes.push({
        task,
        x: GRAPH_PAD + level * (GRAPH_NODE_W + GRAPH_GAP_X),
        y: top + slot * (GRAPH_NODE_H + GRAPH_GAP_Y),
      });
      if (key != null) cardOfStep.set(key, task);
    }
    for (const task of rowTasks) {
      const step = byKey.get(stepOf(task) ?? "");
      if (!step) continue;
      for (const dep of stepDeps(step)) {
        const src = cardOfStep.get(dep);
        if (src && src.id !== task.id) edges.push({ from: src.id, to: task.id });
      }
    }
    const tallest = Math.max(1, ...perLevel.values());
    y = top + tallest * (GRAPH_NODE_H + GRAPH_GAP_Y);
  }
  return {
    nodes,
    edges,
    rows: labelled ? rows : [],
    width: Math.max(320, GRAPH_PAD * 2 + (maxLevel + 1) * GRAPH_NODE_W + maxLevel * GRAPH_GAP_X),
    height: Math.max(160, y - GRAPH_GAP_Y + GRAPH_PAD),
  };
}

/** The cards as a dependency graph: nodes, connecting lines and arrows. */
function Graph({
  tasks,
  steps,
  selectedId,
  onSelect,
  t,
}: {
  tasks: ProjectBoardTask[];
  steps: PlaybookStep[];
  stepIndex: Map<string, number>;
  selectedId: string | null;
  onSelect: (id: string) => void;
  t: (k: string, p?: Record<string, string | number>) => string;
}) {
  const [zoom, setZoom] = useState(1);
  const markerId = `card-graph-arrow-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const { nodes, edges, rows, width, height } = useMemo(
    () => cardGraphLayout(tasks, steps),
    [tasks, steps],
  );
  const pos = new Map(nodes.map((n) => [n.task.id, n]));
  const mid = GRAPH_NODE_H / 2;

  return (
    <div className="flex flex-col gap-2" data-testid="cards-graph">
      <div className="overflow-auto rounded-[var(--radius-md)] border border-[var(--color-border)]">
        <svg
          width={width * zoom}
          height={height * zoom}
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={t("cardsStep.graph")}
        >
          <defs>
            <marker
              id={markerId}
              viewBox="0 0 10 10"
              markerWidth="8"
              markerHeight="8"
              refX="9"
              refY="5"
              orient="auto"
            >
              <path d="M0,0 L10,5 L0,10 z" fill="var(--color-muted)" />
            </marker>
          </defs>
          {rows.map((row) => (
            <text
              key={row.runNo ?? "none"}
              data-graph-row={row.runNo ?? "none"}
              x={GRAPH_PAD}
              y={row.y + 12}
              fontSize="11"
              fontWeight="600"
              fill="var(--color-muted)"
            >
              {row.runNo != null
                ? t("cardsStep.graphRun", { n: row.runNo })
                : t("cardsStep.graphNoRun")}
            </text>
          ))}
          {edges.map((e) => {
            const from = pos.get(e.from)!;
            const to = pos.get(e.to)!;
            const x1 = from.x + GRAPH_NODE_W;
            const y1 = from.y + mid;
            const x2 = to.x - 2;
            const y2 = to.y + mid;
            const bend = Math.max(24, (x2 - x1) / 2);
            return (
              <path
                key={`${e.from}->${e.to}`}
                data-edge={`${e.from}->${e.to}`}
                d={`M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`}
                fill="none"
                stroke="var(--color-muted)"
                strokeWidth="1.5"
                markerEnd={`url(#${markerId})`}
              />
            );
          })}
          {nodes.map(({ task, x, y }) => (
            <g
              key={task.id}
              data-node={task.id}
              transform={`translate(${x},${y})`}
              onClick={() => onSelect(task.id)}
              style={{ cursor: "pointer" }}
            >
              <title>{task.title}</title>
              <rect
                width={GRAPH_NODE_W}
                height={GRAPH_NODE_H}
                rx="8"
                fill="var(--color-surface)"
                stroke={
                  task.id === selectedId
                    ? "var(--color-accent)"
                    : (task.pending_approvals?.length ?? 0) > 0
                      ? "var(--color-warn)"
                      : "var(--color-border)"
                }
                strokeWidth="1.5"
              />
              <circle cx="12" cy="14" r="5" fill={laneDot(groupIntoLanes([task]))} />
              <text x="22" y="18" fontSize="10" fill="var(--color-muted)">
                {task.ref ?? ""}
              </text>
              <text x="12" y="40" fontSize="12" fontWeight="600" fill="var(--color-fg)">
                {task.title.length > 18 ? `${task.title.slice(0, 17)}…` : task.title}
              </text>
              <text x="12" y="58" fontSize="10" fill="var(--color-muted)">
                {task.assignee ?? ""}
              </text>
            </g>
          ))}
        </svg>
      </div>
      <div className="flex items-center gap-3 text-xs text-[var(--color-muted)]">
        {(["done", "working", "waiting", "up_next"] as const).map((l) => (
          <span key={l} className="flex items-center gap-1">
            <span
              className={`inline-block h-2 w-2 rounded-full ${
                l === "done"
                  ? "bg-[var(--color-success)]"
                  : l === "working"
                    ? "bg-[var(--color-accent)]"
                    : l === "waiting"
                      ? "bg-[var(--color-warn)]"
                      : "bg-[var(--color-muted)]"
              }`}
            />
            {t(`cardsStep.${l}`)}
          </span>
        ))}
        <span className="ml-auto flex items-center gap-1">
          <button
            type="button"
            onClick={() => setZoom((z) => Math.max(0.5, z - 0.1))}
            aria-label="Zoom out"
            data-appmcp-hint="Zoom the graph out"
            className="rounded border border-[var(--color-border)] px-2 py-0.5"
          >
            −
          </button>
          <span className="w-9 text-center">{Math.round(zoom * 100)}%</span>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(2, z + 0.1))}
            aria-label="Zoom in"
            data-appmcp-hint="Zoom the graph in"
            className="rounded border border-[var(--color-border)] px-2 py-0.5"
          >
            +
          </button>
          <button
            type="button"
            onClick={() => setZoom(1)}
            data-appmcp-hint="Reset the graph zoom"
            className="rounded border border-[var(--color-border)] px-2 py-0.5"
          >
            Fit
          </button>
        </span>
      </div>
    </div>
  );
}

function laneDot(lanes: Record<LaneKey, ProjectBoardTask[]>): string {
  if (lanes.done.length) return "var(--color-success)";
  if (lanes.working.length) return "var(--color-accent)";
  if (lanes.waiting.length) return "var(--color-warn)";
  return "var(--color-muted)";
}

function CardPanel({
  task,
  step,
  stepNo,
  planRev,
  slug,
  queuePosition,
  onClose,
  onAsk,
  t,
}: {
  task: ProjectBoardTask;
  step: PlaybookStep | null;
  stepNo: number | null;
  planRev: number | null;
  slug: string;
  queuePosition?: WorkQueueMyPosition | null;
  onClose(): void;
  onAsk(): void;
  t: (k: string, p?: Record<string, string | number>) => string;
}) {
  const waiting = task.pending_approvals?.length ?? 0;
  return (
    <aside
      data-component="CardPanel"
      className="flex min-w-0 flex-col gap-3 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
    >
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs text-[var(--color-muted)]">
          {t("cardsStep.cardMeta", {
            card: task.ref ?? task.id,
            plan: planRev != null ? `v${planRev}` : "—",
            step: stepNo != null ? `step ${stepNo + 1}` : "—",
          })}
        </p>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          data-appmcp-hint="Close the card panel"
          className="text-[var(--color-muted)]"
        >
          ✕
        </button>
      </div>
      <h3 className="text-sm font-semibold">{task.title}</h3>
      <div className="flex flex-wrap gap-1.5">
        {waiting > 0 ? <Pill tone="warning">{t("cardsStep.needsApproval")}</Pill> : null}
        {task.assignment?.assigned_by === "manual" ? (
          <Pill tone="muted">{t("cardsStep.editedBy")}</Pill>
        ) : null}
        {queuePosition ? (
          <QueueChip
            position={queuePosition.position}
            resource={queuePosition.resource}
            resourceLabel={queuePosition.resource_label}
            resourceLabelKey={queuePosition.resource_label_key}
            size="sm"
          />
        ) : null}
      </div>
      {task.body ? (
        <div>
          <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
            {t("cardsStep.instructions")}
          </h4>
          <p className="text-sm">{task.body}</p>
        </div>
      ) : null}
      <div>
        <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
          {t("cardsStep.profile")}
        </h4>
        <p className="flex flex-wrap items-center gap-2 text-sm">
          {task.assignee ? <Pill tone="muted">{task.assignee}</Pill> : null}
          {task.assignment?.assignee_reason ?? step?.assignee_reason ? (
            <span className="text-xs text-[var(--color-muted)]">
              {task.assignment?.assignee_reason ?? step?.assignee_reason}
            </span>
          ) : null}
        </p>
      </div>
      {waiting > 0 ? (
        <div>
          <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
            {t("cardsStep.approval")}
          </h4>
          <p className="text-xs text-[var(--color-muted)]">
            {t("cardsStep.waitingApproval", { count: waiting })}
          </p>
        </div>
      ) : null}
      <div className="mt-auto flex items-center gap-2 border-t border-[var(--color-border)] pt-3">
        <Link
          href={`/projects/${encodeURIComponent(slug)}/cards/${encodeURIComponent(task.id)}`}
          data-appmcp-hint="Open the full card page"
          className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-1.5 text-xs font-semibold"
        >
          {t("cardsStep.openCard")}
        </Link>
        <button
          type="button"
          onClick={onAsk}
          data-appmcp-hint="Ask the agent about this card"
          className="rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 py-1.5 text-xs font-semibold"
        >
          {t("cardsStep.askAgent")}
        </button>
      </div>
    </aside>
  );
}
