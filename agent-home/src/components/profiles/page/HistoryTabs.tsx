"use client";

import Link from "next/link";
import { useState } from "react";

import { Section, ListBox, EmptyNote } from "@/components/profiles/page/Section";
import { fmtNextRun, toEpochSeconds } from "@/components/landing/topbar/scheduledItems";
import { Pill } from "@/components/ui/Pill";
import { useT } from "@/i18n";
import { timeAgo } from "@/lib/skills/versions";
import type { SkillUsageRow } from "@/lib/skills/usage";
import type { CronJob, Project, SessionSummary } from "@/types";

const TABS = [
  { id: "chats", label: "Chats" },
  { id: "projects", label: "Projects" },
  { id: "cron", label: "Scheduled jobs" },
  { id: "skills", label: "Skill uses" },
] as const;

type TabId = (typeof TABS)[number]["id"];

/**
 * "What it's been doing" — the history: recent chats, the projects it ran or
 * is running, its scheduled jobs, and every skill it has fired lately.
 */
export function HistoryTabs({
  sessions,
  projects,
  cronJobs,
  skillUses,
}: {
  sessions: SessionSummary[];
  projects: Project[];
  cronJobs: CronJob[];
  skillUses: SkillUsageRow[];
}) {
  const [tab, setTab] = useState<TabId>("chats");

  return (
    <Section
      title="What it's been doing"
      action={
        <div role="tablist" aria-label="History" className="flex gap-1">
          {TABS.map((t) => (
            <button
              key={t.id}
              role="tab"
              aria-selected={tab === t.id}
              data-appmcp-hint={`Shows the ${t.label} history`}
              className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors ${
                tab === t.id
                  ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)]"
                  : "text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
              }`}
              onClick={() => setTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
      }
    >
      {tab === "chats" ? <ChatsTab sessions={sessions} /> : null}
      {tab === "projects" ? <ProjectsTab projects={projects} /> : null}
      {tab === "cron" ? <CronTab jobs={cronJobs} /> : null}
      {tab === "skills" ? <SkillUsesTab rows={skillUses} /> : null}
    </Section>
  );
}

function ChatsTab({ sessions }: { sessions: SessionSummary[] }) {
  if (!sessions.length) {
    return <EmptyNote>No chats yet — say hi on the home page.</EmptyNote>;
  }
  return (
    <ListBox>
      {sessions.map((s) => (
        <li key={s.id}>
          <Link
            href={`/chat?session=${encodeURIComponent(s.id)}`}
            className="flex items-center gap-2 px-3 py-2 hover:bg-[var(--color-surface)]"
          >
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">
                {s.title || s.preview || s.ref || s.id}
              </p>
              <p className="truncate text-xs text-[var(--color-muted)]">
                {s.message_count} messages{s.source ? ` · ${s.source}` : ""}
              </p>
            </div>
            {s.is_active ? <Pill tone="accent">live</Pill> : null}
            <span className="shrink-0 text-xs text-[var(--color-muted)]">
              {s.last_active ? timeAgo(s.last_active) : ""}
            </span>
          </Link>
        </li>
      ))}
    </ListBox>
  );
}

const PROJECT_TONE: Record<string, "success" | "accent" | "muted" | "warning" | "danger"> = {
  done: "success",
  active: "accent",
  running: "accent",
  paused: "warning",
};

function ProjectsTab({ projects }: { projects: Project[] }) {
  if (!projects.length) {
    return <EmptyNote>No projects run on this agent yet.</EmptyNote>;
  }
  return (
    <ListBox>
      {projects.map((p) => (
        <li key={p.slug}>
          <Link
            data-appmcp-hint="Opens this project"
            href={`/projects/${encodeURIComponent(p.slug)}`}
            className="flex items-center gap-2 px-3 py-2 hover:bg-[var(--color-surface)]"
          >
            <span className="min-w-0 flex-1 truncate text-sm font-medium">{p.name}</span>
            <Pill tone={PROJECT_TONE[p.status] ?? "muted"}>{p.status}</Pill>
          </Link>
        </li>
      ))}
    </ListBox>
  );
}

/** Profiles › name › Scheduled jobs: each job, its next run and how often. */
export function CronTab({ jobs }: { jobs: CronJob[] }) {
  const t = useT("landing");
  const [now] = useState(() => Date.now());
  if (!jobs.length) {
    return <EmptyNote>{t("scheduled.tab.empty")}</EmptyNote>;
  }
  return (
    <ListBox>
      {jobs.map((j, i) => {
        const next = toEpochSeconds(j.next_run_at);
        const schedule = typeof j.schedule_display === "string" && j.schedule_display ? j.schedule_display : null;
        return (
          <li key={j.id ?? j.name ?? i} data-job={j.id ?? j.name ?? i} className="flex items-center gap-2 px-3 py-2">
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">{j.name || j.id || t("scheduled.tab.fallbackName")}</p>
              {next !== null || schedule ? (
                <p className="truncate text-xs text-[var(--color-muted)]">
                  {schedule ? <span data-field="schedule">{schedule}</span> : null}
                  {next !== null && schedule ? <span aria-hidden="true"> · </span> : null}
                  {next !== null ? <span data-field="next-run">{t("scheduled.tab.nextRun", { when: fmtNextRun(next, now, t) })}</span> : null}
                </p>
              ) : null}
            </div>
            {j.last_status === "error" ? (
              <Pill small tone="danger">
                {t("scheduled.tab.lastRunError")}
              </Pill>
            ) : null}
            <Pill small tone={j.enabled === false ? "muted" : "success"}>
              {j.enabled === false ? t("scheduled.tab.off") : t("scheduled.tab.on")}
            </Pill>
          </li>
        );
      })}
    </ListBox>
  );
}

function SkillUsesTab({ rows }: { rows: SkillUsageRow[] }) {
  const used = rows.filter((r) => r.uses > 0);
  if (!used.length) {
    return <EmptyNote>No skill uses recorded in the window.</EmptyNote>;
  }
  return (
    <ListBox>
      {used.map((r) => (
        <li key={r.name} className="flex items-center gap-2 px-3 py-2">
          <Link
            data-appmcp-hint="Opens this skill's page"
            href={`/skills/${encodeURIComponent(r.name)}`}
            className="min-w-0 flex-1 truncate text-sm font-medium hover:text-[var(--color-accent)]"
          >
            {r.name}
          </Link>
          {r.success_rate !== null ? (
            <Pill tone={r.success_rate >= 0.8 ? "success" : r.success_rate >= 0.5 ? "warning" : "danger"}>
              {Math.round(r.success_rate * 100)}%
            </Pill>
          ) : null}
          <span className="shrink-0 text-xs text-[var(--color-muted)]">
            {r.uses}×{r.last_used_at ? ` · ${timeAgo(r.last_used_at)}` : ""}
          </span>
        </li>
      ))}
    </ListBox>
  );
}
