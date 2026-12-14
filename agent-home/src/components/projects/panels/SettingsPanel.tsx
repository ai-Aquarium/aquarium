"use client";

import { useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import {
  activeRunLimit,
  DEFAULT_MAX_ACTIVE_RUNS,
} from "@/components/projects/live/liveState";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { useT } from "@/i18n";
import type { ProjectAutonomy, ProjectDetail } from "@/types";
import { useTimeLabel } from "@/components/projects/useTimeLabel";

export const AUTONOMY_OPTIONS: {
  value: ProjectAutonomy;
  label: string;
  detail: string;
}[] = [
  {
    value: "manual",
    label: "Manual",
    detail: "Never runs by itself — you start every run; cards wait for you.",
  },
  {
    value: "supervised",
    label: "Supervised",
    detail: "Runs on its schedule, pauses at checkpoints, reports back.",
  },
  {
    value: "autonomous",
    label: "Autonomous",
    detail: "Runs and decides on its own; you review outputs after.",
  },
];

interface ScheduleAnswer {
  schedule?: string | null;
  next_run_at?: number | null;
  scheduled?: boolean;
}

const SCHEDULE_EXAMPLES = ["every 60m", "every 1d", "0 9 * * 1"];

const LIMIT_OPTIONS = [1, 2, 3, 4, 5, 6, 8, 10];

/**
 * How and when the project runs: the schedule (repeatable projects only —
 * `PUT/DELETE /schedule`) and the autonomy level (`PATCH /autonomy`). Both
 * are chosen at creation and were frozen afterwards; a restore drops the
 * schedule on purpose, so this is also where it comes back.
 */
export function SettingsPanel({
  project,
  canLead,
  hasActivePlan,
}: {
  project: ProjectDetail;
  canLead: boolean;
  hasActivePlan: boolean;
}) {
  const t = useT("projects");
  const timeLabel = useTimeLabel();
  const slugPath = `/api/projects/${encodeURIComponent(project.slug)}`;
  const [schedule, setSchedule] = useState(
    project.schedule ?? project.pending_schedule ?? "",
  );
  const [autonomy, setAutonomy] = useState<ProjectAutonomy>(project.autonomy);
  const scheduleAction = useProjectAction<ScheduleAnswer>();
  const clearAction = useProjectAction<ScheduleAnswer>();
  const autonomyAction = useProjectAction();
  const limitsAction = useProjectAction();
  const savedLimits = {
    runs: activeRunLimit(project),
    cards: project.max_in_progress ?? 1,
  };
  const [limits, setLimits] = useState(savedLimits);
  const limitsChanged =
    limits.runs !== savedLimits.runs || limits.cards !== savedLimits.cards;
  const busy =
    scheduleAction.busy || clearAction.busy || autonomyAction.busy || limitsAction.busy;
  const [invalid, setInvalid] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  // The write answers with the new schedule (or its removal); showing it
  // straight away means the summary never contradicts the "saved" note
  // while the server read catches up.
  const [current, setCurrent] = useState<{
    schedule: string | null;
    pendingSchedule: string | null;
    next_run_at: number | null;
  }>({
    schedule: project.schedule ?? null,
    pendingSchedule: project.pending_schedule ?? null,
    next_run_at: project.next_run_at ?? null,
  });

  const showSchedule = (data: ScheduleAnswer) =>
    setCurrent((prev) =>
      data.scheduled === false
        ? { schedule: null, pendingSchedule: null, next_run_at: null }
        : {
            schedule: typeof data.schedule === "string" ? data.schedule : prev.schedule,
            pendingSchedule: null,
            next_run_at: typeof data.next_run_at === "number" ? data.next_run_at : null,
          },
    );

  const saveSchedule = () => {
    const value = schedule.trim();
    setSaved(null);
    if (!value) {
      setInvalid("Type a schedule — e.g. “every 60m” or a cron line.");
      return;
    }
    setInvalid(null);
    void scheduleAction.run(`${slugPath}/schedule`, {
      method: "PUT",
      body: { schedule: value },
      onSuccess: (data) => {
        showSchedule(data);
        setSaved("Schedule saved.");
      },
    });
  };

  const clearSchedule = () => {
    setSaved(null);
    setInvalid(null);
    void clearAction.run(`${slugPath}/schedule`, {
      method: "DELETE",
      onSuccess: (data) => {
        showSchedule({ ...data, scheduled: false });
        setSaved("Schedule removed — the project only runs when you start it.");
      },
    });
  };

  const saveAutonomy = () => {
    setSaved(null);
    void autonomyAction.run(`${slugPath}/autonomy`, {
      method: "PATCH",
      body: { autonomy },
      onSuccess: () => setSaved("Autonomy updated."),
    });
  };

  const saveLimits = () => {
    setSaved(null);
    void limitsAction.run(slugPath, {
      method: "PATCH",
      body: { max_active_runs: limits.runs, max_in_progress: limits.cards },
      onSuccess: () => setSaved("Run limits saved."),
    });
  };

  const readOnly = !canLead || project.archived;
  const repeatable = project.cadence === "repeatable";
  const inputClass =
    "w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-1.5 text-sm outline-none focus:border-[var(--color-accent)]";

  return (
    <section
      id="panel-settings"
      data-component="SettingsPanel"
      className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
    >
      <h2 className="text-xs uppercase tracking-wide text-[var(--color-muted)]">
        Settings
      </h2>

      <div className="mt-2 flex flex-col gap-1" data-component="ScheduleEditor">
        <span className="text-sm font-medium">Schedule</span>
        {repeatable ? (
          <>
            <p className="text-xs text-[var(--color-muted)]">
              {current.schedule
                ? current.next_run_at != null
                  ? `Runs ${current.schedule} · next ${timeLabel(current.next_run_at)}`
                  : `Runs ${current.schedule}`
                : current.pendingSchedule
                  ? t("pendingScheduleStartsOnActivate", { schedule: current.pendingSchedule })
                  : "No schedule yet — a repeatable project needs one to fire on its own."}
              {current.schedule && !hasActivePlan
                ? " Scheduled runs will fail until a plan is active."
                : ""}
            </p>
            {readOnly ? null : (
              <form
                className="mt-1 flex flex-col gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void saveSchedule();
                }}
              >
                <input
                  value={schedule}
                  onChange={(e) => setSchedule(e.target.value)}
                  placeholder="every 60m"
                  aria-label="Schedule"
                  className={inputClass}
                  list="schedule-examples"
                />
                <datalist id="schedule-examples">
                  {SCHEDULE_EXAMPLES.map((example) => (
                    <option key={example} value={example} />
                  ))}
                </datalist>
                <p className="text-xs text-[var(--color-muted)]">
                  “every 30m”, “every 2h”, “every 1d”, or a 5-field cron line
                  like “0 9 * * 1” (Mondays at 09:00).
                </p>
                <div className="flex items-center gap-2">
                  <ActionButton
                    type="submit"
                    busy={scheduleAction.busy}
                    pendingLabel="Saving…"
                    disabled={busy}
                    className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
                  >
                    Save schedule
                  </ActionButton>
                  {current.schedule || current.pendingSchedule ? (
                    <ActionButton
                      busy={clearAction.busy}
                      pendingLabel="Removing…"
                      onClick={clearSchedule}
                      disabled={busy}
                      className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-sm disabled:opacity-50"
                    >
                      Remove
                    </ActionButton>
                  ) : null}
                </div>
              </form>
            )}
          </>
        ) : (
          <p className="text-xs text-[var(--color-muted)]">
            {project.cadence === "one_off"
              ? "A one-off project runs when you start it from the header."
              : "A standing project runs when you start it or a review comes due."}
          </p>
        )}
      </div>

      <div className="mt-4 flex flex-col gap-1" data-component="AutonomyControl">
        <span className="text-sm font-medium">Autonomy</span>
        {readOnly ? (
          <p className="text-xs text-[var(--color-muted)]">
            {AUTONOMY_OPTIONS.find((o) => o.value === project.autonomy)?.label ??
              project.autonomy}{" "}
            —{" "}
            {AUTONOMY_OPTIONS.find((o) => o.value === project.autonomy)?.detail}
          </p>
        ) : (
          <>
            <div role="radiogroup" className="flex flex-col gap-1.5">
              {AUTONOMY_OPTIONS.map((option) => (
                <label
                  key={option.value}
                  className={`flex cursor-pointer items-start gap-2 rounded-lg border px-3 py-2 text-sm ${
                    autonomy === option.value
                      ? "border-[var(--color-accent)]"
                      : "border-[var(--color-border)]"
                  }`}
                >
                  <input
                    type="radio"
                    name="autonomy"
                    value={option.value}
                    checked={autonomy === option.value}
                    onChange={() => setAutonomy(option.value)}
                    className="mt-1"
                  />
                  <span>
                    <span className="font-medium">{option.label}</span>
                    <span className="block text-xs text-[var(--color-muted)]">
                      {option.detail}
                    </span>
                  </span>
                </label>
              ))}
            </div>
            {autonomy !== project.autonomy ? (
              <ActionButton
                busy={autonomyAction.busy}
                pendingLabel="Saving…"
                onClick={saveAutonomy}
                disabled={busy}
                className="mt-1 self-start rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
              >
                Save autonomy
              </ActionButton>
            ) : null}
          </>
        )}
      </div>

      <div className="mt-4 flex flex-col gap-1" data-component="RunLimitsControl">
        <span className="text-sm font-medium">Runs at the same time</span>
        <p className="text-xs text-[var(--color-muted)]">
          Several runs can work at once, each with its own cards and plan
          version. A run counts while it is running or waiting for you; a
          blocked run doesn&apos;t use a slot. A scheduled run that finds every
          slot taken waits for a free one, then starts.
        </p>
        <div className="mt-1 grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs text-[var(--color-muted)]">
            Active runs at the same time
            <select
              value={limits.runs}
              disabled={readOnly || busy}
              onChange={(e) => setLimits((l) => ({ ...l, runs: Number(e.target.value) }))}
              aria-label="Active runs at the same time"
              className={inputClass}
            >
              {LIMIT_OPTIONS.map((n) => (
                <option key={n} value={n}>
                  {n === 1 ? "1 — one run at a time" : n === DEFAULT_MAX_ACTIVE_RUNS ? `${n} (default)` : n}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-[var(--color-muted)]">
            Cards working at the same time, per run
            <select
              value={limits.cards}
              disabled={readOnly || busy}
              onChange={(e) => setLimits((l) => ({ ...l, cards: Number(e.target.value) }))}
              aria-label="Cards working at the same time, per run"
              className={inputClass}
            >
              {LIMIT_OPTIONS.map((n) => (
                <option key={n} value={n}>
                  {n === 1 ? "1 — one card after another" : n}
                </option>
              ))}
            </select>
          </label>
        </div>
        {project.schedule_pending_at ? (
          <p className="text-xs text-[var(--color-warn-text)]">
            A scheduled run is waiting for a free slot.
          </p>
        ) : null}
        {!readOnly && limitsChanged ? (
          <ActionButton
            busy={limitsAction.busy}
            pendingLabel="Saving…"
            onClick={saveLimits}
            disabled={busy}
            className="mt-1 self-start rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
          >
            Save run limits
          </ActionButton>
        ) : null}
      </div>

      {invalid ? (
        <p role="alert" className="mt-2 text-sm text-[var(--color-danger)]">
          {invalid}
        </p>
      ) : null}
      <ActionError action={scheduleAction} />
      <ActionError action={clearAction} />
      <ActionError action={autonomyAction} />
      <ActionError action={limitsAction} />
      {saved ? (
        <p role="status" className="mt-2 text-sm text-emerald-400">
          {saved}
        </p>
      ) : null}
    </section>
  );
}
