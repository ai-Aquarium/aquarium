"use client";

import { useMemo, useState, type ReactNode } from "react";

import type { ProjectTemplate } from "@/types";

import { UseTemplateForm } from "./UseTemplateForm";
import { inputClass, templateFacts } from "./templateCopy";

/**
 * New project, first choice (screen C): a blank project (the existing
 * four-step form, passed as `blank`) or one started from a template. The
 * template list filters by agent and text; picking one shows its preview
 * and the short form that creates the project.
 */
export function NewProjectStart({
  templates,
  initialTemplate,
  blank,
  error,
}: {
  templates: ProjectTemplate[];
  /** `?template=` — open straight on that template. */
  initialTemplate?: string | null;
  blank: ReactNode;
  error?: string | null;
}) {
  const preset = templates.find((t) => t.slug === initialTemplate) ?? null;
  const [mode, setMode] = useState<"blank" | "template">(preset ? "template" : "blank");
  const [picked, setPicked] = useState<ProjectTemplate | null>(preset);
  const [query, setQuery] = useState("");
  const [agent, setAgent] = useState("");
  const agents = useMemo(
    () => [...new Set(templates.flatMap((t) => t.profiles))].sort(),
    [templates],
  );
  const shown = templates.filter(
    (t) =>
      (!agent || t.profiles.includes(agent)) &&
      (!query.trim() ||
        `${t.name} ${t.description ?? ""} ${t.goal ?? ""}`
          .toLowerCase()
          .includes(query.trim().toLowerCase())),
  );

  const choice = (value: "blank" | "template", title: string, hint: string) => (
    <button data-appmcp-hint="Choose a blank project or start from a template"
      type="button"
      role="radio"
      aria-checked={mode === value}
      onClick={() => setMode(value)}
      className={`flex flex-1 flex-col items-start gap-0.5 rounded-xl border p-3 text-left ${
        mode === value
          ? "border-[var(--color-accent)] bg-[var(--color-surface-2)]"
          : "border-[var(--color-border)] bg-[var(--color-surface)]"
      }`}
    >
      <span className="text-sm font-semibold">{title}</span>
      <span className="text-xs text-[var(--color-muted)]">{hint}</span>
    </button>
  );

  return (
    <div data-component="NewProjectStart" className="flex flex-col gap-4">
      <div role="radiogroup" aria-label="How to start" className="flex flex-col gap-2 sm:flex-row">
        {choice("blank", "Blank project", "Write the goal, inputs and plan yourself.")}
        {choice(
          "template",
          "From a template",
          templates.length
            ? `Start from one of ${templates.length} ready-made methods.`
            : "No templates you can use yet.",
        )}
      </div>
      {mode === "blank" ? (
        blank
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
          <div className="flex flex-col gap-2">
            <div className="flex gap-2">
              <input data-appmcp-hint="Filters templates by text"
                type="search"
                aria-label="Search templates"
                placeholder="Search templates"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                className={inputClass}
              />
              {agents.length > 1 ? (
                <select data-appmcp-hint="Filters templates by agent"
                  aria-label="Agent"
                  value={agent}
                  onChange={(e) => setAgent(e.target.value)}
                  className={`${inputClass} w-40`}
                >
                  <option value="">All agents</option>
                  {agents.map((a) => (
                    <option key={a} value={a}>
                      {a}
                    </option>
                  ))}
                </select>
              ) : null}
            </div>
            {error ? <p className="text-sm text-[var(--color-danger)]">{error}</p> : null}
            {!error && shown.length === 0 ? (
              <p className="rounded-xl border border-dashed border-[var(--color-border)] p-4 text-sm text-[var(--color-muted)]">
                {templates.length
                  ? "No template matches."
                  : "No templates yet. An owner or admin can save a project as a template from its ⋯ menu."}
              </p>
            ) : null}
            <ul className="flex flex-col gap-2" aria-label="Templates">
              {shown.map((t) => (
                <li key={t.id}>
                  <button data-appmcp-hint="Shows this template and its create form"
                    type="button"
                    aria-pressed={picked?.id === t.id}
                    onClick={() => setPicked(t)}
                    className={`flex w-full flex-col gap-0.5 rounded-xl border p-3 text-left ${
                      picked?.id === t.id
                        ? "border-[var(--color-accent)]"
                        : "border-[var(--color-border)]"
                    } bg-[var(--color-surface)]`}
                  >
                    <span className="text-sm font-semibold">
                      {t.icon ? `${t.icon} ` : ""}
                      {t.name}
                    </span>
                    <span className="text-xs text-[var(--color-muted)]">
                      {t.owner_profile} · {templateFacts(t)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
          <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
            {picked ? (
              <div className="flex flex-col gap-3">
                <div>
                  <h2 className="text-base font-semibold">{picked.name}</h2>
                  {picked.goal ? <p className="text-sm">{picked.goal}</p> : null}
                  {picked.description ? (
                    <p className="mt-1 whitespace-pre-line text-sm text-[var(--color-muted)]">
                      {picked.description}
                    </p>
                  ) : null}
                </div>
                <UseTemplateForm key={picked.id} template={picked} />
              </div>
            ) : (
              <p className="text-sm text-[var(--color-muted)]">Pick a template to see what it does.</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
