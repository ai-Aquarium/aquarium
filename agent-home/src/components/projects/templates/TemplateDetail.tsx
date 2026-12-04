"use client";

import Link from "next/link";
import { useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { timeAgo } from "@/lib/skills/versions";
import type { ProjectTemplateDetail } from "@/types";

import { UseTemplateForm } from "./UseTemplateForm";
import { NOT_COPIED, fieldLabel, inputClass, primaryButton, secondaryButton } from "./templateCopy";

const card =
  "rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4";

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className={card}>
      <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">{title}</h2>
      <div className="mt-2 text-sm">{children}</div>
    </section>
  );
}

const lines = (text: string) => text.split("\n").map((l) => l.trim()).filter(Boolean);

/**
 * A template's page (screen B): the brief and its fill-in fields, the files
 * asked for each time, outputs, plan, guidance and settings, the projects
 * started from it, and its versions. Owners and admins edit it here — a
 * changed method becomes a new version; started projects keep theirs.
 */
export function TemplateDetail({ template }: { template: ProjectTemplateDetail }) {
  const m = template.method;
  const [using, setUsing] = useState(false);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(template.name);
  const [goal, setGoal] = useState(m.goal);
  const [description, setDescription] = useState(m.description);
  const [outputs, setOutputs] = useState(m.outputs.join("\n"));
  const [guidance, setGuidance] = useState(m.guidance.join("\n"));
  const [note, setNote] = useState("");
  const save = useProjectAction();
  const archive = useProjectAction();
  const base = `/api/project-templates/${encodeURIComponent(template.slug)}`;
  const busy = save.busy || archive.busy;
  const steps = m.playbook?.steps ?? [];
  const settings = Object.entries(m.settings ?? {}).filter(
    ([, v]) => v !== null && v !== undefined && v !== "",
  );

  const submitEdit = () =>
    save.run(base, {
      method: "PATCH",
      body: {
        name: name.trim(),
        note: note.trim() || undefined,
        method: {
          ...m,
          goal: goal.trim(),
          description: description.trim(),
          outputs: lines(outputs),
          guidance: lines(guidance),
        },
      },
      onSuccess: () => {
        setEditing(false);
        setNote("");
      },
    });

  return (
    <div data-component="TemplateDetail" className="flex flex-col gap-4">
      <header className={`${card} flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between`}>
        <div className="min-w-0">
          <p className="text-xs text-[var(--color-muted)]">
            Template · v{template.rev} · belongs to{" "}
            <Link data-appmcp-hint="Opens the agent this template belongs to" className="underline" href={`/profiles/${encodeURIComponent(template.owner_profile)}`}>
              {template.owner_profile}
            </Link>
            {template.shared_with.length ? ` · shared with ${template.shared_with.join(", ")}` : ""}
            {template.archived ? " · archived" : ""}
          </p>
          <h1 className="mt-1 text-lg font-semibold">
            {template.icon ? `${template.icon} ` : ""}
            {template.name}
          </h1>
          {m.goal ? <p className="text-sm">{m.goal}</p> : null}
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          {template.can_manage ? (
            <>
              <button data-appmcp-hint="Edits this template" type="button" className={secondaryButton} disabled={busy} onClick={() => setEditing(true)}>
                Edit
              </button>
              <ActionButton data-appmcp-hint="Archives or restores this template"
                busy={archive.busy}
                pendingLabel={template.archived ? "Restoring…" : "Archiving…"}
                className={secondaryButton}
                onClick={() =>
                  void archive.run(`${base}/${template.archived ? "restore" : "archive"}`, { body: {} })
                }
              >
                {template.archived ? "Restore" : "Archive"}
              </ActionButton>
            </>
          ) : null}
          {template.archived ? null : (
            <button data-appmcp-hint="Starts a new project from this template" type="button" className={primaryButton} onClick={() => setUsing(true)}>
              Use template
            </button>
          )}
        </div>
      </header>
      <ActionError action={archive} />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="flex flex-col gap-4">
          <Block title="Brief">
            <p className="whitespace-pre-line">{m.description}</p>
            {template.fields.length ? (
              <p className="mt-2 text-xs text-[var(--color-muted)]">
                Filled in each time: {template.fields.map(fieldLabel).join(", ")}
              </p>
            ) : null}
          </Block>
          <Block title={`Plan · ${steps.length} ${steps.length === 1 ? "step" : "steps"}`}>
            {steps.length ? (
              <ol className="flex list-decimal flex-col gap-1 pl-5">
                {steps.map((s) => (
                  <li key={s.key}>
                    <span className="font-medium">{s.title}</span>
                    {s.detail ? <span className="text-[var(--color-muted)]"> — {s.detail}</span> : null}
                  </li>
                ))}
              </ol>
            ) : (
              <p className="text-[var(--color-muted)]">No plan yet — the agent drafts one in the new project.</p>
            )}
          </Block>
          <Block title="Guidance">
            {m.guidance.length ? (
              <ul className="flex list-disc flex-col gap-1 pl-5">
                {m.guidance.map((g) => (
                  <li key={g}>{g}</li>
                ))}
              </ul>
            ) : (
              <p className="text-[var(--color-muted)]">None.</p>
            )}
          </Block>
        </div>
        <div className="flex flex-col gap-4">
          <Block title="Files you provide each time">
            {m.inputs.length ? (
              <ul className="flex flex-col gap-1">
                {m.inputs.map((i) => (
                  <li key={i.title}>
                    📄 {i.title}
                    {i.required ? "" : " (optional)"}
                    {i.accept ? <span className="text-[var(--color-muted)]"> · {i.accept}</span> : null}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-[var(--color-muted)]">None.</p>
            )}
          </Block>
          <Block title="Outputs">
            <ul className="flex list-disc flex-col gap-1 pl-5">
              {m.outputs.map((o) => (
                <li key={o}>{o}</li>
              ))}
            </ul>
          </Block>
          {settings.length ? (
            <Block title="Settings">
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
                {settings.map(([k, v]) => (
                  <div key={k} className="contents">
                    <dt className="text-[var(--color-muted)]">{k.replace(/_/g, " ")}</dt>
                    <dd className="break-words">{String(v)}</dd>
                  </div>
                ))}
              </dl>
            </Block>
          ) : null}
          <Block title={`Projects started from it · ${template.used_count}`}>
            {template.projects.length ? (
              <ul className="flex flex-col gap-1">
                {template.projects.map((p) => (
                  <li key={p.id} className="flex justify-between gap-2">
                    <Link data-appmcp-hint="Opens a project started from this template" className="truncate underline" href={`/projects/${encodeURIComponent(p.slug)}`}>
                      {p.name}
                    </Link>
                    <span className="shrink-0 text-xs text-[var(--color-muted)]">
                      v{p.template_rev ?? "?"} · {p.archived ? "archived" : p.status}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-[var(--color-muted)]">None you can see yet.</p>
            )}
          </Block>
          <Block title="Versions">
            <ul className="flex flex-col gap-1">
              {template.revs.map((r) => (
                <li key={r.rev} className="flex justify-between gap-2">
                  <span>
                    v{r.rev}
                    {r.rev === template.rev ? " (current)" : ""}
                    {r.note ? <span className="text-[var(--color-muted)]"> — {r.note}</span> : null}
                  </span>
                  <span className="shrink-0 text-xs text-[var(--color-muted)]">{timeAgo(r.created_at)}</span>
                </li>
              ))}
            </ul>
          </Block>
        </div>
      </div>

      {using ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Use template"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
        >
          <div className="w-full max-w-md rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
            <h2 className="mb-3 text-base font-semibold">Start a project from “{template.name}”</h2>
            <UseTemplateForm template={template} onCancel={() => setUsing(false)} />
          </div>
        </div>
      ) : null}

      {editing ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Edit template"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
        >
          <form
            className="flex max-h-[90vh] w-full max-w-lg flex-col gap-3 overflow-y-auto rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (!busy) void submitEdit();
            }}
          >
            <h2 className="text-base font-semibold">Edit template</h2>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Name</span>
              <input data-appmcp-hint="Template name" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} className={inputClass} />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Goal</span>
              <input data-appmcp-hint="Template goal" value={goal} onChange={(e) => setGoal(e.target.value)} className={inputClass} />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Brief</span>
              <textarea data-appmcp-hint="Template brief" value={description} onChange={(e) => setDescription(e.target.value)} rows={5} className={inputClass} />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Outputs (one per line)</span>
              <textarea data-appmcp-hint="Template outputs, one per line" value={outputs} onChange={(e) => setOutputs(e.target.value)} rows={3} className={inputClass} />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">Guidance (one per line)</span>
              <textarea data-appmcp-hint="Template guidance, one per line" value={guidance} onChange={(e) => setGuidance(e.target.value)} rows={4} className={inputClass} />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">What changed (optional)</span>
              <input data-appmcp-hint="What changed in this version" value={note} onChange={(e) => setNote(e.target.value)} className={inputClass} />
            </label>
            <p className="text-xs text-[var(--color-muted)]">
              A changed method saves as v{template.rev + 1}. Projects already started keep their version.
              {" "}{NOT_COPIED}
            </p>
            <ActionError action={save} />
            <div className="flex justify-end gap-2">
              <button data-appmcp-hint="Closes the edit dialog" type="button" onClick={() => setEditing(false)} disabled={busy} className={secondaryButton}>
                Cancel
              </button>
              <ActionButton data-appmcp-hint="Saves the template as a new version"
                type="submit"
                busy={save.busy}
                pendingLabel="Saving…"
                disabled={!name.trim() || !goal.trim() || !description.trim() || !lines(outputs).length}
                className={primaryButton}
              >
                Save
              </ActionButton>
            </div>
          </form>
        </div>
      ) : null}
    </div>
  );
}
