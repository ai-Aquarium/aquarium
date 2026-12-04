"use client";

import Link from "next/link";
import { useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import { useProjectAction } from "@/components/projects/useProjectAction";
import type { ProjectTemplate } from "@/types";

import { primaryButton, secondaryButton, templateFacts, templateHref, startProjectHref } from "./templateCopy";

/**
 * One template on an agent's profile page (screen A): what it is for, its
 * size, the files it asks for, who it belongs to, and "Use template". The ⋯
 * menu (owners and admins) opens, shares, archives or restores it.
 */
export function TemplateCard({
  template,
  canManage,
  allProfiles,
}: {
  template: ProjectTemplate;
  canManage: boolean;
  /** Every agent profile on the box, for "Share with…". */
  allProfiles: string[];
}) {
  const [menu, setMenu] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [shared, setShared] = useState<string[]>(template.shared_with);
  const archive = useProjectAction();
  const share = useProjectAction();
  const base = `/api/project-templates/${encodeURIComponent(template.slug)}`;
  const busy = archive.busy || share.busy;
  const others = allProfiles.filter((p) => p !== template.owner_profile);

  return (
    <article
      data-component="TemplateCard"
      data-archived={template.archived ? "true" : undefined}
      className={`relative flex flex-col gap-2 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4 ${
        template.archived ? "opacity-70" : ""
      }`}
    >
      <header className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 data-appmcp-hint="Opens this template" className="truncate text-sm font-semibold">
            <Link href={templateHref(template)} className="hover:underline">
              {template.icon ? `${template.icon} ` : ""}
              {template.name}
            </Link>
          </h3>
          <p className="text-xs text-[var(--color-muted)]">
            v{template.rev} · {templateFacts(template)}
            {template.archived ? " · archived" : ""}
          </p>
        </div>
        {canManage ? (
          <button data-appmcp-hint="Opens this template’s actions"
            type="button"
            aria-label={`Actions for ${template.name}`}
            aria-haspopup="menu"
            aria-expanded={menu}
            onClick={() => setMenu((m) => !m)}
            disabled={busy}
            className="rounded-lg px-2 py-0.5 text-sm text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]"
          >
            ⋯
          </button>
        ) : null}
      </header>
      {menu ? (
        <div
          role="menu"
          className="absolute right-3 top-10 z-20 flex w-48 flex-col rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] py-1 text-sm shadow-lg"
          onKeyDown={(e) => {
            if (e.key === "Escape") setMenu(false);
          }}
        >
          <Link data-appmcp-hint="Opens this template to view or edit" role="menuitem" href={templateHref(template)} className="px-3 py-1.5 hover:bg-[var(--color-surface-2)]">
            Open and edit
          </Link>
          {others.length ? (
            <button data-appmcp-hint="Shares this template with other agents"
              role="menuitem"
              type="button"
              className="px-3 py-1.5 text-left hover:bg-[var(--color-surface-2)]"
              onClick={() => {
                setMenu(false);
                setShared(template.shared_with);
                setSharing(true);
              }}
            >
              Share with other agents…
            </button>
          ) : null}
          <button data-appmcp-hint="Archives or restores this template"
            role="menuitem"
            type="button"
            disabled={busy}
            className="px-3 py-1.5 text-left hover:bg-[var(--color-surface-2)] disabled:opacity-50"
            onClick={() => {
              setMenu(false);
              void archive.run(`${base}/${template.archived ? "restore" : "archive"}`, { body: {} });
            }}
          >
            {template.archived ? "Restore" : "Archive"}
          </button>
        </div>
      ) : null}
      {template.description ? (
        <p className="line-clamp-3 text-sm text-[var(--color-muted)]">{template.description}</p>
      ) : null}
      {template.inputs.length ? (
        <p className="text-xs text-[var(--color-muted)]">
          Needs: {template.inputs.map((i) => i.title).join(", ")}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-1">
        {template.profiles.map((p) => (
          <span
            key={p}
            className="rounded-full bg-[var(--color-surface-2)] px-2 py-0.5 text-[11px] text-[var(--color-muted)]"
          >
            {p === template.owner_profile ? p : `shared with ${p}`}
          </span>
        ))}
      </div>
      <ActionError action={archive} />
      <div className="mt-auto flex justify-end pt-1">
        {template.archived ? null : (
          <Link data-appmcp-hint="Starts a new project from this template" href={startProjectHref(template)} className={primaryButton}>
            Use template
          </Link>
        )}
      </div>
      {sharing ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Share template"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
        >
          <div className="w-full max-w-sm rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
            <h2 className="text-base font-semibold">Share “{template.name}”</h2>
            <p className="mt-1 text-sm text-[var(--color-muted)]">
              It stays {template.owner_profile}’s template. People who use the agents you pick can
              start projects from it.
            </p>
            <fieldset className="mt-3 flex flex-col gap-1 text-sm">
              {others.map((p) => (
                <label key={p} className="flex items-center gap-2">
                  <input data-appmcp-hint="Shares the template with this agent"
                    type="checkbox"
                    checked={shared.includes(p)}
                    onChange={(e) =>
                      setShared((s) => (e.target.checked ? [...s, p] : s.filter((x) => x !== p)))
                    }
                  />
                  {p}
                </label>
              ))}
            </fieldset>
            <ActionError action={share} />
            <div className="mt-3 flex justify-end gap-2">
              <button data-appmcp-hint="Closes the share dialog" type="button" onClick={() => setSharing(false)} disabled={busy} className={secondaryButton}>
                Cancel
              </button>
              <ActionButton data-appmcp-hint="Saves which agents the template is shared with"
                busy={share.busy}
                pendingLabel="Saving…"
                className={primaryButton}
                onClick={() =>
                  void share.run(`${base}/profiles`, {
                    method: "PUT",
                    body: { profiles: shared },
                    onSuccess: () => setSharing(false),
                  })
                }
              >
                Save
              </ActionButton>
            </div>
          </div>
        </div>
      ) : null}
    </article>
  );
}
