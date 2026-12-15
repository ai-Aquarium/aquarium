"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { isArchivedProjectPaused } from "@/components/landing/topbar/scheduledItems";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { primaryButtonClass, secondaryButtonClass } from "@/components/ui/Sheet";
import { useT } from "@/i18n";
import type { CronJob, ScheduledItem } from "@/types";

/** BFF URL for a standalone cron job action, bound to the job's profile. */
export function cronJobUrl(
  job: Pick<ScheduledItem, "id" | "profile">,
  action?: "pause" | "resume" | "trigger",
): string {
  const base = `/api/cron/jobs/${encodeURIComponent(job.id)}${action ? `/${action}` : ""}`;
  if (!job.profile) return base;
  const qs = new URLSearchParams({ agent: job.profile });
  return `${base}?${qs.toString()}`;
}

type DetailState =
  | { status: "loading" }
  | { status: "error"; detail: string }
  | { status: "ready"; record: CronJob };

/**
 * Full details for an expanded scheduled job (untruncated title, raw schedule,
 * pause reason + archived projects link, delivery target, prompt/script), plus
 * an inline edit form for owners/admins.
 */
export function JobDetailsPanel({
  job,
  editing,
  onCancelEdit,
  onSaved,
}: {
  job: ScheduledItem;
  editing: boolean;
  onCancelEdit: () => void;
  onSaved: () => void;
}) {
  const t = useT("landing");
  const [state, setState] = useState<DetailState>({ status: "loading" });
  const [name, setName] = useState(job.name);
  const [schedule, setSchedule] = useState(job.schedule ?? "");
  const [loadedSchedule, setLoadedSchedule] = useState(job.schedule ?? "");
  const [prompt, setPrompt] = useState("");
  const [loadedPrompt, setLoadedPrompt] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const jobId = job.id;
  const jobProfile = job.profile;

  useEffect(() => {
    const ctrl = new AbortController();
    (async () => {
      try {
        const res = await fetch(cronJobUrl({ id: jobId, profile: jobProfile }), {
          cache: "no-store",
          signal: ctrl.signal,
        });
        if (!res.ok) {
          const body = (await res.json().catch(() => null)) as { detail?: string } | null;
          setState({ status: "error", detail: body?.detail || String(res.status) });
          return;
        }
        const record = (await res.json()) as CronJob;
        const initialSchedule =
          (typeof record.schedule_display === "string" && record.schedule_display) ||
          job.schedule ||
          "";
        const initialPrompt = typeof record.prompt === "string" ? record.prompt : "";
        setState({ status: "ready", record });
        setName(record.name || job.name);
        setSchedule(initialSchedule);
        setLoadedSchedule(initialSchedule);
        setPrompt(initialPrompt);
        setLoadedPrompt(initialPrompt);
      } catch (err) {
        if (ctrl.signal.aborted) return;
        setState({ status: "error", detail: err instanceof Error ? err.message : String(err) });
      }
    })();
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refetch only when the expanded job identity changes, never on poll object churn
  }, [jobId, jobProfile]);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setSaveError(null);
    try {
      const updates: Record<string, unknown> = {
        name: name.trim() || job.name,
      };
      const trimmedSchedule = schedule.trim();
      if (trimmedSchedule && trimmedSchedule !== loadedSchedule.trim()) {
        updates.schedule = trimmedSchedule;
      }
      if (prompt !== loadedPrompt && prompt.trim()) {
        updates.prompt = prompt;
      }
      const res = await fetch(cronJobUrl({ id: jobId, profile: jobProfile }), {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ updates }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => null)) as { detail?: string } | null;
        setSaveError(body?.detail || String(res.status));
        return;
      }
      const updated = (await res.json()) as CronJob;
      setState({ status: "ready", record: updated });
      const nextSchedule =
        (typeof updated.schedule_display === "string" && updated.schedule_display) ||
        trimmedSchedule;
      const nextPrompt = typeof updated.prompt === "string" ? updated.prompt : prompt;
      setLoadedSchedule(nextSchedule);
      setSchedule(nextSchedule);
      setLoadedPrompt(nextPrompt);
      setPrompt(nextPrompt);
      onSaved();
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  const archivedOrphan = isArchivedProjectPaused(job);

  return (
    <div
      data-component="JobDetailsPanel"
      className="border-b border-[var(--color-border)] px-4 py-3 text-xs"
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="break-words text-sm font-semibold text-[var(--color-fg)]">{job.name}</p>
        {archivedOrphan ? (
          <Link
            href="/projects?archived=1"
            data-action="view-archived-projects"
            data-appmcp-hint="Open the archived projects list to inspect or restore this job's project"
            className="text-xs font-medium text-[var(--color-accent)] underline underline-offset-2 hover:opacity-80"
          >
            {t("scheduled.jobs.viewArchivedProjects")}
          </Link>
        ) : null}
      </div>

      {editing ? (
        <form onSubmit={handleSave} data-component="JobEditForm" className="space-y-2.5">
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="flex flex-col gap-1">
              <span className="text-[11px] font-medium text-[var(--color-muted)]">
                {t("scheduled.jobs.details.fieldName")}
              </span>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                data-appmcp-hint="Edit the scheduled job name"
                className="rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-2.5 py-1.5 text-xs text-[var(--color-fg)]"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-[11px] font-medium text-[var(--color-muted)]">
                {t("scheduled.jobs.details.fieldSchedule")}
              </span>
              <input
                type="text"
                value={schedule}
                onChange={(e) => setSchedule(e.target.value)}
                data-appmcp-hint="Edit the cron expression or interval for this scheduled job"
                className="rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-2.5 py-1.5 font-mono text-xs text-[var(--color-fg)]"
              />
            </label>
          </div>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] font-medium text-[var(--color-muted)]">
              {t("scheduled.jobs.details.fieldPrompt")}
            </span>
            <textarea
              rows={3}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              data-appmcp-hint="Edit the prompt executed when this scheduled job runs"
              className="rounded-md border border-[var(--color-border)] bg-[var(--color-bg)] px-2.5 py-1.5 text-xs text-[var(--color-fg)]"
            />
          </label>
          {saveError ? <InlineAlert tone="danger">{saveError}</InlineAlert> : null}
          <div className="flex items-center gap-2">
            <button
              type="submit"
              disabled={saving}
              data-action="save-job-edit"
              data-appmcp-hint="Save changes to this scheduled job"
              className={primaryButtonClass}
            >
              {saving ? t("scheduled.jobs.details.saving") : t("scheduled.jobs.details.save")}
            </button>
            <button
              type="button"
              disabled={saving}
              onClick={onCancelEdit}
              data-action="cancel-job-edit"
              data-appmcp-hint="Cancel editing this scheduled job"
              className={secondaryButtonClass}
            >
              {t("scheduled.jobs.cancel")}
            </button>
          </div>
        </form>
      ) : (
        <dl className="grid gap-x-6 gap-y-1.5 sm:grid-cols-2">
          {job.schedule ? (
            <div>
              <dt className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--color-muted)]">
                {t("scheduled.jobs.details.scheduleRaw")}
              </dt>
              <dd className="font-mono text-[var(--color-fg)]">{job.schedule}</dd>
            </div>
          ) : null}
          {job.paused_reason ? (
            <div>
              <dt className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--color-muted)]">
                {t("scheduled.jobs.details.pauseReason")}
              </dt>
              <dd className="text-[var(--color-warn-text)]">{job.paused_reason}</dd>
            </div>
          ) : null}
          {state.status === "loading" ? (
            <p className="text-[var(--color-muted)] sm:col-span-2">
              {t("scheduled.jobs.details.loading")}
            </p>
          ) : state.status === "error" ? (
            <p className="text-[var(--color-muted)] sm:col-span-2">
              {t("scheduled.jobs.details.error", { detail: state.detail })}
            </p>
          ) : (
            <>
              {typeof state.record.deliver === "string" && state.record.deliver ? (
                <div>
                  <dt className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--color-muted)]">
                    {t("scheduled.jobs.details.deliver")}
                  </dt>
                  <dd className="text-[var(--color-fg)]">{state.record.deliver}</dd>
                </div>
              ) : null}
              {typeof state.record.prompt === "string" && state.record.prompt ? (
                <div className="sm:col-span-2">
                  <dt className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--color-muted)]">
                    {t("scheduled.jobs.details.prompt")}
                  </dt>
                  <dd className="mt-0.5 max-h-28 overflow-y-auto whitespace-pre-wrap rounded-md bg-[var(--color-bg)] p-2 text-[var(--color-fg)]">
                    {state.record.prompt}
                  </dd>
                </div>
              ) : null}
            </>
          )}
        </dl>
      )}
    </div>
  );
}
