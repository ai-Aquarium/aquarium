"use client";

import { useId } from "react";

import { JourneyBar } from "@/components/projects/dashboard/JourneyBar";
import type { NextAction } from "@/components/projects/dashboard/nextAction";
import { LiveStatusBar } from "@/components/projects/live/LiveStatusBar";
import { OlderRunOutputs, RunsStrip } from "@/components/projects/live/RunLines";
import { olderAwaiting, openRunNo } from "@/components/projects/live/runLabels";
import { ReadinessChecklist } from "@/components/projects/ReadinessChecklist";
import type { ReadinessItem } from "@/components/projects/readiness";
import type { ProjectTab } from "@/components/projects/tabs/types";
import { ChevronDownIcon } from "@/components/ui/icons";
import { useT } from "@/i18n";
import { usePersistentState } from "@/lib/use-persistent-state";
import type { ProjectBoardView, ProjectDetail } from "@/types";

type StatusPref = "open" | "closed" | null;

export const STATUS_OPEN_KEY = "aquarium.projects.statusOpen";

function parseStatusPref(raw: string): StatusPref {
  return raw === "open" || raw === "closed" ? raw : null;
}

export interface ProjectStatusHeaderProps {
  project: ProjectDetail;
  board: ProjectBoardView | null;
  action: NextAction;
  readiness: ReadinessItem[];
  runnable: boolean;
  findings: { code: string; severity: string; text: string }[];
  canLead: boolean;
  canAct: boolean;
  onNavigate: (tab: ProjectTab) => void;
  onReveal: (item: ReadinessItem) => void;
  onChangeRequest: (initialText?: string) => void;
  agentWriting?: "questions" | "plan" | null;
}

/**
 * Full-width status band inside the project title card: always shows the
 * Set up → Ready → Running → Review → Done line plus the next step, while
 * the rest (run chips, live status + progress bar, readiness checklist,
 * older run outputs) folds and expands across the full page width. Starts
 * folded and remembers the browser's last choice.
 */
export function ProjectStatusHeader({
  project,
  board,
  action,
  readiness,
  runnable,
  findings,
  canLead,
  canAct,
  onNavigate,
  onReveal,
  onChangeRequest,
  agentWriting = null,
}: ProjectStatusHeaderProps) {
  const t = useT("projects");
  const detailsId = useId();
  const [savedStatus, saveStatus] = usePersistentState<StatusPref>(
    STATUS_OPEN_KEY,
    null,
    parseStatusPref,
    String,
  );
  const statusOpen = savedStatus === "open";

  const showReadiness = !project.archived && (!runnable || findings.length > 0);
  const hasOlderOutputs =
    olderAwaiting(project).length > 0 && openRunNo(project) != null;

  const gridCols =
    showReadiness && hasOlderOutputs
      ? "lg:grid-cols-3"
      : showReadiness || hasOlderOutputs
        ? "lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]"
        : "";

  const toggleButton = (
    <button
      type="button"
      data-action="toggle-project-status"
      data-appmcp-hint="Shows or hides run details, readiness checklist, and earlier outputs"
      aria-expanded={statusOpen}
      aria-controls={detailsId}
      aria-label={
        statusOpen ? t("statusHideDetailsAria") : t("statusDetailsAria")
      }
      onClick={() => saveStatus(statusOpen ? "closed" : "open")}
      className="inline-flex h-8 shrink-0 items-center justify-center gap-1 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 text-xs font-medium text-[var(--color-muted)] hover:text-[var(--color-fg)] sm:px-2.5"
    >
      <span className="hidden sm:inline">
        {statusOpen ? t("statusHideDetails") : t("statusDetails")}
      </span>
      <ChevronDownIcon
        aria-hidden
        className={`h-3.5 w-3.5 shrink-0 transition-transform ${statusOpen ? "rotate-180" : ""}`}
      />
    </button>
  );

  return (
    <aside
      data-component="ProjectStatus"
      aria-label={t("statusAria")}
      data-open={statusOpen ? "true" : "false"}
      className="mt-3 min-w-0 rounded-xl border-2 border-[var(--color-accent)] bg-[var(--color-surface)] px-3 py-2"
    >
      <div data-component="ProjectStickyBars">
        <JourneyBar
          project={project}
          action={action}
          readiness={readiness}
          canLead={canLead}
          canAct={canAct}
          onNavigate={onNavigate}
          onReveal={onReveal}
          onChangeRequest={onChangeRequest}
          flat
          compact
          showRuns={false}
          trailing={toggleButton}
          agentWriting={agentWriting}
        />
      </div>

      <div
        id={detailsId}
        data-component="ProjectStatusDetails"
        hidden={!statusOpen}
        className="mt-2.5 border-t border-[var(--color-border)] pt-2.5"
      >
        <div className={`grid grid-cols-1 gap-3 ${gridCols}`}>
          <div className="min-w-0 rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)]/40 p-3">
            <RunsStrip
              project={project}
              onNavigate={onNavigate}
              className="mt-0"
            />
            <LiveStatusBar
              project={project}
              board={board}
              runnable={runnable}
              ownsNextStep={false}
              flat
              hideWhenIdle={action.key === "outputs"}
            />
          </div>

          {showReadiness ? (
            <section
              data-component="ProjectDetails"
              aria-label="Project details"
              className="min-w-0 rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)]/40 p-3"
            >
              <p className="text-xs font-semibold text-[var(--color-fg)]">
                {t("beforeItCanRun")}
              </p>
              <ReadinessChecklist
                items={readiness}
                findings={findings}
                onItem={onReveal}
                flat
              />
            </section>
          ) : null}

          {hasOlderOutputs ? (
            <div className="min-w-0 rounded-xl border border-[var(--color-border)] bg-[var(--color-bg)]/40 p-3">
              <OlderRunOutputs
                project={project}
                onNavigate={onNavigate}
                onChangeRequest={onChangeRequest}
              />
            </div>
          ) : null}
        </div>
      </div>
    </aside>
  );
}
