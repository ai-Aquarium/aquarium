"use client";

import { useEffect, useRef, useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import {
  activeRunLimit,
  DEFAULT_MAX_ACTIVE_RUNS,
} from "@/components/projects/live/liveState";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { Pill } from "@/components/ui/Pill";
import { AlertIcon, PauseCircleIcon, PlayIcon, XIcon } from "@/components/ui/icons";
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
  cron_job_id?: string | null;
  next_run_at?: number | null;
  scheduled?: boolean;
  paused?: boolean;
  paused_at?: number | null;
  paused_reason?: string | null;
  schedule_paused?: boolean;
  schedule_paused_at?: number | null;
  schedule_paused_reason?: string | null;
}

const MIN_PAUSE_REASON = 3;
const MAX_PAUSE_REASON = 200;

function formatPauseDate(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
  });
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
  const pauseAction = useProjectAction<ScheduleAnswer>();
  const resumeAction = useProjectAction<ScheduleAnswer>();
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
    scheduleAction.busy ||
    clearAction.busy ||
    pauseAction.busy ||
    resumeAction.busy ||
    autonomyAction.busy ||
    limitsAction.busy;
  const [invalid, setInvalid] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [pausingOpen, setPausingOpen] = useState(false);
  const [pauseReason, setPauseReason] = useState("");
  const [pauseInvalid, setPauseInvalid] = useState<string | null>(null);
  const pauseTriggerRef = useRef<HTMLButtonElement>(null);
  const pauseInputRef = useRef<HTMLTextAreaElement>(null);
  const wasPausingOpen = useRef(false);
  // The write answers with the new schedule (or its removal); showing it
  // straight away means the summary never contradicts the "saved" note
  // while the server read catches up.
  const [current, setCurrent] = useState<{
    schedule: string | null;
    cronJobId: string | null;
    pendingSchedule: string | null;
    next_run_at: number | null;
    supportsPause: boolean;
    paused: boolean;
    pausedAt: number | null;
    pausedReason: string | null;
  }>({
    schedule: project.schedule ?? null,
    cronJobId: project.cron_job_id ?? null,
    pendingSchedule: project.pending_schedule ?? null,
    next_run_at: project.next_run_at ?? null,
    supportsPause: typeof project.schedule_paused === "boolean",
    paused: Boolean(project.schedule_paused),
    pausedAt: project.schedule_paused_at ?? null,
    pausedReason: project.schedule_paused_reason ?? null,
  });

  useEffect(() => {
    if (pausingOpen) {
      pauseInputRef.current?.focus();
    } else if (wasPausingOpen.current) {
      pauseTriggerRef.current?.focus();
    }
    wasPausingOpen.current = pausingOpen;
  }, [pausingOpen]);

  const showSchedule = (data: ScheduleAnswer) =>
    setCurrent((prev) => {
      if (data.scheduled === false) {
        return {
          schedule: null,
          cronJobId: null,
          pendingSchedule: null,
          next_run_at: null,
          supportsPause: prev.supportsPause,
          paused: false,
          pausedAt: null,
          pausedReason: null,
        };
      }
      const hasPauseField =
        typeof data.paused === "boolean" || typeof data.schedule_paused === "boolean";
      const nextPaused =
        typeof data.paused === "boolean"
          ? data.paused
          : typeof data.schedule_paused === "boolean"
            ? data.schedule_paused
            : prev.paused;
      const nextPausedAt = nextPaused
        ? (data.paused_at ?? data.schedule_paused_at ?? prev.pausedAt)
        : null;
      const nextPausedReason = nextPaused
        ? (data.paused_reason ?? data.schedule_paused_reason ?? prev.pausedReason)
        : null;
      const nextCronJobId =
        data.cron_job_id !== undefined ? data.cron_job_id : prev.cronJobId;
      return {
        schedule: typeof data.schedule === "string" ? data.schedule : prev.schedule,
        cronJobId: nextCronJobId,
        pendingSchedule: null,
        next_run_at: typeof data.next_run_at === "number" ? data.next_run_at : null,
        supportsPause: prev.supportsPause || hasPauseField,
        paused: nextPaused,
        pausedAt: nextPausedAt,
        pausedReason: nextPausedReason,
      };
    });

  const submitPause = () => {
    const trimmed = pauseReason.trim();
    setSaved(null);
    if (trimmed.length < MIN_PAUSE_REASON || trimmed.length > MAX_PAUSE_REASON) {
      setPauseInvalid(t("schedulePause.reasonRequired"));
      return;
    }
    setPauseInvalid(null);
    void pauseAction.run(`${slugPath}/schedule/pause`, {
      method: "POST",
      body: { reason: trimmed },
      onSuccess: (data) => {
        showSchedule({
          ...data,
          paused: true,
          paused_at: data.paused_at ?? data.schedule_paused_at ?? Math.floor(Date.now() / 1000),
          paused_reason: data.paused_reason ?? data.schedule_paused_reason ?? trimmed,
        });
        setPausingOpen(false);
        setPauseReason("");
        setSaved(t("schedulePause.pausedSaved"));
      },
    });
  };

  const handlePauseForm = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    submitPause();
  };

  const resumeSchedule = () => {
    setSaved(null);
    setPauseInvalid(null);
    void resumeAction.run(`${slugPath}/schedule/resume`, {
      method: "POST",
      body: {},
      onSuccess: (data) => {
        showSchedule({ ...data, paused: false, paused_at: null, paused_reason: null });
        setSaved(t("schedulePause.resumedSaved"));
      },
    });
  };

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

      <div
        className={`mt-2 flex flex-col gap-1.5 ${
          current.schedule && current.paused
            ? "rounded-xl border border-[var(--color-warn-text)]/60 bg-[var(--color-surface)] p-3"
            : ""
        }`}
        data-component="ScheduleEditor"
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-sm font-medium">Schedule</span>
          {current.schedule && current.paused ? (
            <Pill small tone="warning">
              {t("schedulePause.badge")}
            </Pill>
          ) : null}
        </div>
        {repeatable ? (
          <>
            {current.schedule && current.paused ? (
              <div
                data-component="SchedulePausedBanner"
                role="status"
                className="flex flex-col gap-2 rounded-xl border border-[var(--color-warn-text)]/40 bg-[var(--color-attention-bg)] p-3"
              >
                <p
                  data-testid="schedule-paused-reason"
                  className="text-xs font-medium leading-relaxed text-[var(--color-warn-text)]"
                >
                  {current.pausedAt != null
                    ? t("schedulePause.pausedSince", { date: formatPauseDate(current.pausedAt) })
                    : t("schedulePause.pausedLabel")}
                  {current.pausedReason ? ` — ${current.pausedReason}` : ""}
                </p>
              </div>
            ) : (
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
            )}
            {readOnly ? null : (
              <>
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
                  {current.schedule && current.paused ? (
                    <ActionButton
                      data-action="resume-schedule"
                      data-appmcp-hint="Resumes this project's paused schedule"
                      busy={resumeAction.busy}
                      pendingLabel={t("schedulePause.resuming")}
                      onClick={resumeSchedule}
                      disabled={busy}
                      className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-3 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
                    >
                      <PlayIcon size={12} />
                      {t("schedulePause.resumeButton")}
                    </ActionButton>
                  ) : null}
                  <div className="flex flex-wrap items-center gap-2">
                    <ActionButton
                      type="submit"
                      data-appmcp-hint="Saves the project schedule"
                      busy={scheduleAction.busy}
                      pendingLabel="Saving…"
                      disabled={busy}
                      className={
                        current.schedule && current.paused
                          ? "rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-sm disabled:opacity-50"
                          : "rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
                      }
                    >
                      {current.schedule && current.paused ? "Save" : "Save schedule"}
                    </ActionButton>
                    {current.schedule && current.cronJobId && current.supportsPause && !current.paused && !pausingOpen ? (
                      <button
                        ref={pauseTriggerRef}
                        type="button"
                        data-action="pause-schedule-open"
                        data-appmcp-hint="Opens a dialog to pause this project's schedule with a required reason"
                        disabled={busy}
                        onClick={() => {
                          setPauseInvalid(null);
                          setPausingOpen(true);
                        }}
                        className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-sm disabled:opacity-50"
                      >
                        {t("schedulePause.pauseButton")}
                      </button>
                    ) : null}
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
                {pausingOpen && current.schedule && current.cronJobId && current.supportsPause && !current.paused ? (
                  <div
                    className="fixed inset-0 z-[70] flex items-center justify-center bg-black/60 p-4"
                    onClick={(e) => {
                      if (e.target === e.currentTarget && !pauseAction.busy) {
                        setPausingOpen(false);
                        setPauseInvalid(null);
                      }
                    }}
                  >
                    <form
                      role="dialog"
                      aria-modal="true"
                      aria-labelledby="pause-schedule-dialog-title"
                      data-component="PauseScheduleForm"
                      onSubmit={handlePauseForm}
                      onKeyDown={(e) => {
                        if (e.key === "Escape") {
                          e.stopPropagation();
                          setPausingOpen(false);
                          setPauseInvalid(null);
                          return;
                        }
                        if (e.key === "Tab") {
                          const focusable = Array.from(
                            e.currentTarget.querySelectorAll<HTMLElement>(
                              'button:not([disabled]), textarea:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])',
                            ),
                          );
                          if (focusable.length === 0) return;
                          const first = focusable[0];
                          const last = focusable[focusable.length - 1];
                          if (e.shiftKey && document.activeElement === first) {
                            e.preventDefault();
                            last.focus();
                          } else if (!e.shiftKey && document.activeElement === last) {
                            e.preventDefault();
                            first.focus();
                          }
                        }
                      }}
                      className={`flex w-full max-w-md flex-col gap-3 rounded-2xl border bg-[var(--color-surface)] p-5 shadow-2xl ${
                        pauseInvalid
                          ? "border-[var(--color-danger)]/70"
                          : "border-[var(--color-border)]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-2">
                          <PauseCircleIcon
                            size={16}
                            className="shrink-0 text-[var(--color-warn-text)]"
                          />
                          <h3
                            id="pause-schedule-dialog-title"
                            className="text-sm font-semibold text-[var(--color-fg)]"
                          >
                            {t("schedulePause.pauseButton")}
                          </h3>
                          <span className="rounded-md bg-[var(--color-surface-2)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-muted)]">
                            {t("schedulePause.reasonRequiredBadge")}
                          </span>
                        </div>
                        <button
                          type="button"
                          aria-label={t("schedulePause.close")}
                          title={t("schedulePause.close")}
                          data-appmcp-hint="Closes the pause schedule dialog"
                          disabled={pauseAction.busy}
                          onClick={() => {
                            setPausingOpen(false);
                            setPauseInvalid(null);
                          }}
                          className="inline-flex h-7 w-7 items-center justify-center rounded-full text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] disabled:opacity-50"
                        >
                          <XIcon size={14} />
                        </button>
                      </div>
                      <p className="text-xs leading-relaxed text-[var(--color-muted)]">
                        {t("schedulePause.dialogIntro", {
                          name: project.name,
                          schedule: current.schedule,
                        })}
                      </p>
                      <div className="flex flex-col gap-1.5">
                        <label
                          htmlFor="schedule-pause-reason"
                          className="text-xs font-medium text-[var(--color-fg)]"
                        >
                          {t("schedulePause.reasonLabel")} *
                        </label>
                        <textarea
                          ref={pauseInputRef}
                          id="schedule-pause-reason"
                          rows={3}
                          value={pauseReason}
                          onChange={(e) => {
                            setPauseReason(e.target.value);
                            if (pauseInvalid) setPauseInvalid(null);
                            if (pauseAction.error) pauseAction.clearError();
                          }}
                          maxLength={MAX_PAUSE_REASON}
                          placeholder={t("schedulePause.reasonPlaceholder")}
                          aria-invalid={pauseInvalid ? "true" : undefined}
                          data-appmcp-hint="Reason for pausing the project schedule (3–200 characters)"
                          className={`rounded-lg border bg-[var(--color-bg)] px-3 py-2 text-sm text-[var(--color-fg)] placeholder:text-[var(--color-muted)] focus:outline-none ${
                            pauseInvalid
                              ? "border-[var(--color-danger)] focus:border-[var(--color-danger)]"
                              : "border-[var(--color-border)] focus:border-[var(--color-accent)]"
                          }`}
                        />
                        {pauseInvalid ? (
                          <p
                            role="alert"
                            className="flex items-center gap-1.5 text-xs text-[var(--color-danger)]"
                          >
                            <AlertIcon size={13} className="shrink-0" />
                            <span>{pauseInvalid}</span>
                          </p>
                        ) : (
                          <p className="text-xs text-[var(--color-muted)]">
                            {t("schedulePause.reasonHint")}
                          </p>
                        )}
                      </div>
                      <ActionError action={pauseAction} />
                      <div className="flex items-center justify-end gap-2 pt-1">
                        <button
                          type="button"
                          data-action="pause-schedule-cancel"
                          data-appmcp-hint="Cancels pausing the schedule"
                          disabled={pauseAction.busy}
                          onClick={() => {
                            setPausingOpen(false);
                            setPauseInvalid(null);
                          }}
                          className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] disabled:opacity-50"
                        >
                          {t("schedulePause.cancel")}
                        </button>
                        <ActionButton
                          type="submit"
                          data-action="pause-schedule-confirm"
                          data-appmcp-hint="Pauses the project schedule with the entered reason"
                          busy={pauseAction.busy}
                          pendingLabel={t("schedulePause.pausing")}
                          disabled={busy}
                          className="rounded-lg bg-[var(--color-warn-text)] px-3.5 py-1.5 text-xs font-semibold text-[var(--color-bg)] hover:opacity-90 disabled:opacity-50"
                        >
                          {t("schedulePause.pauseButton")}
                        </ActionButton>
                      </div>
                    </form>
                  </div>
                ) : null}
              </>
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
      {!pausingOpen ? <ActionError action={pauseAction} /> : null}
      <ActionError action={resumeAction} />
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
