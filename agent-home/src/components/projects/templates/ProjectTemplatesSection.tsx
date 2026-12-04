"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { Section } from "@/components/profiles/page/Section";
import type { Project, ProjectTemplate } from "@/types";

import { TemplateCard } from "./TemplateCard";
import { inputClass, primaryButton, secondaryButton, templateHref } from "./templateCopy";

type NewMode = null | "menu" | "project" | "blank";

/**
 * "Project templates" on an agent's profile page (screen A): the methods
 * this agent can start a project from — its own and those shared with it.
 * Owners and admins add one blank or from one of the agent's projects.
 */
export function ProjectTemplatesSection({
  profile,
  templates,
  canManage,
  projects,
  allProfiles,
  error,
}: {
  profile: string;
  templates: ProjectTemplate[];
  canManage: boolean;
  /** This agent's projects, for "From a project…". */
  projects: Project[];
  allProfiles: string[];
  error?: string | null;
}) {
  const router = useRouter();
  const [mode, setMode] = useState<NewMode>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [fromProject, setFromProject] = useState("");
  const [name, setName] = useState("");
  const [goal, setGoal] = useState("");
  const [description, setDescription] = useState("");
  const [outputs, setOutputs] = useState("");
  const create = useProjectAction<{ slug: string }>();
  const [navigating, startNavigation] = useTransition();
  const busy = create.busy || navigating;

  const live = templates.filter((t) => !t.archived);
  const archived = templates.filter((t) => t.archived);
  const shown = showArchived ? templates : live;

  const close = () => {
    setMode(null);
    setName("");
    setFromProject("");
    setGoal("");
    setDescription("");
    setOutputs("");
    create.clearError();
  };

  const open = (data: { slug: string }) =>
    startNavigation(() => router.push(templateHref(data)));

  const submit = () => {
    if (mode === "project") {
      return create.run("/api/project-templates", {
        body: { from_project: fromProject, name: name.trim() || undefined, owner_profile: profile },
        skipRefresh: true,
        onSuccess: open,
      });
    }
    return create.run("/api/project-templates", {
      body: {
        name: name.trim(),
        owner_profile: profile,
        method: {
          goal: goal.trim(),
          description: description.trim(),
          outputs: outputs.split("\n").map((o) => o.trim()).filter(Boolean),
        },
      },
      skipRefresh: true,
      onSuccess: open,
    });
  };

  const canSubmit =
    mode === "project"
      ? Boolean(fromProject)
      : Boolean(name.trim() && goal.trim() && description.trim() && outputs.trim());

  return (
    <Section
      title="Project templates"
      hint={`Ready-made projects ${profile} can start in one step: the plan, guidance and outputs, with fresh data each time.`}
      action={
        canManage ? (
          <div className="relative">
            <button data-appmcp-hint="Opens the menu to add a project template"
              type="button"
              aria-haspopup="menu"
              aria-expanded={mode === "menu"}
              onClick={() => setMode((m) => (m === "menu" ? null : "menu"))}
              className="rounded-xl border border-[var(--color-border)] px-3 py-1.5 text-sm font-medium text-[var(--color-accent)]"
            >
              + New template
            </button>
            {mode === "menu" ? (
              <div
                role="menu"
                className="absolute right-0 top-10 z-20 flex w-56 flex-col rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] py-1 text-sm shadow-lg"
                onKeyDown={(e) => {
                  if (e.key === "Escape") setMode(null);
                }}
              >
                <button data-appmcp-hint="Creates a template from one of this agent’s projects"
                  role="menuitem"
                  type="button"
                  className="px-3 py-1.5 text-left hover:bg-[var(--color-surface-2)] disabled:opacity-50"
                  disabled={projects.length === 0}
                  onClick={() => setMode("project")}
                >
                  From one of its projects…
                </button>
                <button data-appmcp-hint="Creates a blank template"
                  role="menuitem"
                  type="button"
                  className="px-3 py-1.5 text-left hover:bg-[var(--color-surface-2)]"
                  onClick={() => setMode("blank")}
                >
                  Blank template…
                </button>
              </div>
            ) : null}
          </div>
        ) : undefined
      }
    >
      <div data-component="ProjectTemplatesSection" className="flex flex-col gap-3">
        {error ? <p className="text-sm text-[var(--color-danger)]">{error}</p> : null}
        {!error && shown.length === 0 ? (
          <p className="rounded-[var(--radius-lg)] border border-dashed border-[var(--color-border)] p-4 text-sm text-[var(--color-muted)]">
            No templates yet.{" "}
            {canManage
              ? "Save a finished project as a template, or start a blank one with “+ New template”."
              : "An owner or admin can add one."}
          </p>
        ) : null}
        {shown.length ? (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {shown.map((t) => (
              <TemplateCard key={t.id} template={t} canManage={canManage} allProfiles={allProfiles} />
            ))}
          </div>
        ) : null}
        {canManage && archived.length ? (
          <button data-appmcp-hint="Shows or hides archived templates"
            type="button"
            onClick={() => setShowArchived((s) => !s)}
            className="self-start text-xs text-[var(--color-muted)] underline"
          >
            {showArchived ? "Hide archived" : `Show archived (${archived.length})`}
          </button>
        ) : null}
      </div>
      {mode === "project" || mode === "blank" ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="New template"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
        >
          <form
            className="flex w-full max-w-md flex-col gap-3 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (!busy && canSubmit) void submit();
            }}
          >
            <h2 className="text-base font-semibold">
              {mode === "project" ? "New template from a project" : "New blank template"}
            </h2>
            {mode === "project" ? (
              <label className="flex flex-col gap-1 text-sm">
                <span className="font-medium">Project</span>
                <select data-appmcp-hint="Project to make the template from"
                  value={fromProject}
                  onChange={(e) => {
                    setFromProject(e.target.value);
                    const p = projects.find((x) => x.slug === e.target.value);
                    if (p && !name.trim()) setName(p.name);
                  }}
                  required
                  className={inputClass}
                >
                  <option value="">Pick a project…</option>
                  {projects.map((p) => (
                    <option key={p.slug} value={p.slug}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Template name</span>
              <input data-appmcp-hint="Name for the new template" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} className={inputClass} />
            </label>
            {mode === "blank" ? (
              <>
                <label className="flex flex-col gap-1 text-sm">
                  <span className="font-medium">Goal</span>
                  <input data-appmcp-hint="Goal of the new template" value={goal} onChange={(e) => setGoal(e.target.value)} className={inputClass} />
                </label>
                <label className="flex flex-col gap-1 text-sm">
                  <span className="font-medium">Brief</span>
                  <textarea data-appmcp-hint="Brief of the new template, with {field} placeholders"
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    rows={4}
                    className={inputClass}
                  />
                  <span className="text-xs text-[var(--color-muted)]">
                    Write {"{auction date}"}-style fields for what changes each time.
                  </span>
                </label>
                <label className="flex flex-col gap-1 text-sm">
                  <span className="font-medium">Outputs (one per line)</span>
                  <textarea data-appmcp-hint="Outputs of the new template, one per line" value={outputs} onChange={(e) => setOutputs(e.target.value)} rows={3} className={inputClass} />
                </label>
              </>
            ) : (
              <p className="text-xs text-[var(--color-muted)]">
                Takes the project’s brief, plan, guidance, outputs and settings — none of its runs,
                chat, deliveries, input files or memory.
              </p>
            )}
            <ActionError action={create} />
            <div className="flex justify-end gap-2">
              <button data-appmcp-hint="Closes the new template dialog" type="button" onClick={close} disabled={busy} className={secondaryButton}>
                Cancel
              </button>
              <ActionButton data-appmcp-hint="Creates the template"
                type="submit"
                busy={busy}
                pendingLabel="Creating…"
                disabled={!canSubmit}
                className={primaryButton}
              >
                Create template
              </ActionButton>
            </div>
          </form>
        </div>
      ) : null}
    </Section>
  );
}
