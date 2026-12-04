"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import { useProjectAction } from "@/components/projects/useProjectAction";
import type { ProjectTemplate } from "@/types";

import { NOT_COPIED, fieldLabel, inputClass, primaryButton, secondaryButton } from "./templateCopy";

/**
 * Start a project from a template: its name, the brief's `{fields}` and the
 * agent that hosts it. The files the template asks for are listed — they are
 * added on the new project, since a project's inputs are its own data.
 */
export function UseTemplateForm({
  template,
  onCancel,
}: {
  template: ProjectTemplate;
  onCancel?: () => void;
}) {
  const router = useRouter();
  const [name, setName] = useState(template.name);
  const [values, setValues] = useState<Record<string, string>>({});
  const [host, setHost] = useState(template.owner_profile);
  const action = useProjectAction<{ slug: string }>();
  const [navigating, startNavigation] = useTransition();
  const busy = action.busy || navigating;
  const missing = template.fields.filter((f) => !(values[f] ?? "").trim());

  const submit = () =>
    action.run(`/api/project-templates/${encodeURIComponent(template.slug)}/use`, {
      body: { name: name.trim(), host_profile: host, values },
      skipRefresh: true,
      onSuccess: (data) =>
        startNavigation(() => router.push(`/projects/${encodeURIComponent(data.slug)}`)),
    });

  return (
    <form
      data-component="UseTemplateForm"
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (!busy && name.trim() && missing.length === 0) void submit();
      }}
    >
      <label className="flex flex-col gap-1 text-sm">
        <span className="font-medium">Project name</span>
        <input data-appmcp-hint="Name of the new project"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={60}
          required
          className={inputClass}
        />
      </label>
      {template.fields.map((field) => (
        <label key={field} className="flex flex-col gap-1 text-sm">
          <span className="font-medium">{fieldLabel(field)}</span>
          <input data-appmcp-hint="Fills in this field of the template brief"
            value={values[field] ?? ""}
            onChange={(e) => setValues((v) => ({ ...v, [field]: e.target.value }))}
            required
            className={inputClass}
          />
        </label>
      ))}
      {template.profiles.length > 1 ? (
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium">Agent</span>
          <select data-appmcp-hint="Agent that hosts the new project" value={host} onChange={(e) => setHost(e.target.value)} className={inputClass}>
            {template.profiles.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {template.inputs.length ? (
        <div className="text-sm">
          <p className="font-medium">Files you add after it is created</p>
          <ul className="mt-1 flex flex-col gap-1">
            {template.inputs.map((input) => (
              <li key={input.title} className="flex items-center gap-2 text-[var(--color-muted)]">
                <span aria-hidden>📄</span>
                <span>
                  {input.title}
                  {input.required ? "" : " (optional)"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <p className="text-xs text-[var(--color-muted)]">{NOT_COPIED}</p>
      <ActionError action={action} />
      <div className="flex justify-end gap-2">
        {onCancel ? (
          <button data-appmcp-hint="Cancels starting a project" type="button" onClick={onCancel} disabled={busy} className={secondaryButton}>
            Cancel
          </button>
        ) : null}
        <ActionButton data-appmcp-hint="Creates the project from this template"
          type="submit"
          busy={busy}
          pendingLabel="Creating the project…"
          disabled={busy || !name.trim() || missing.length > 0}
          className={primaryButton}
        >
          Create project
        </ActionButton>
      </div>
    </form>
  );
}
