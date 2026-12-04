"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, useTransition } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/ActionError";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { BusyRegion } from "@/components/ui/BusyRegion";
import type { ProjectDetail } from "@/types";

/**
 * The `[⋯]` overflow menu in the detail header (§13) — never bare buttons
 * in the header: archive is the ordinary verb, restore only exists on the
 * shelf, and delete is the narrow exception (decision 17). Duplicate starts
 * a new project with the same method and an empty record (lead or member);
 * Save as template (owners and admins) makes the method reusable.
 *
 * Who sees what: a viewer sees none of the three; a member who is not a
 * lead sees Archive disabled with the reason — "why can't I" is a better
 * question than "where did it go".
 */
export function ProjectLifecycleMenu({
  project,
  callerUserId,
  isInstanceAdmin,
  onOpenMore,
  badge,
}: {
  project: ProjectDetail;
  callerUserId: string;
  isInstanceAdmin: boolean;
  /** Header has one ⋯: this menu also opens the More sheet (skills/settings/log). */
  onOpenMore?: () => void;
  /** Count shown on the trigger (e.g. skill candidates waiting for review). */
  badge?: number;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [dialog, setDialog] = useState<
    null | "archive" | "delete" | "duplicate" | "template"
  >(null);
  const [templateName, setTemplateName] = useState("");
  const [templateInputs, setTemplateInputs] = useState("");
  const [copyName, setCopyName] = useState("");
  const [reason, setReason] = useState("");
  const [typedSlug, setTypedSlug] = useState("");
  const archiveAction = useProjectAction();
  const restoreAction = useProjectAction();
  const deleteAction = useProjectAction();
  const duplicateAction = useProjectAction<{ slug: string }>();
  const templateAction = useProjectAction<{ slug: string }>();
  const [navigating, startNavigation] = useTransition();
  const busy =
    archiveAction.busy ||
    restoreAction.busy ||
    deleteAction.busy ||
    duplicateAction.busy ||
    templateAction.busy ||
    navigating;
  const [memoryCounts, setMemoryCounts] = useState<{
    memories: number | null;
    documents: number | null;
  } | null>(null);
  useEffect(() => {
    if (dialog !== "delete") return;
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(
          `/api/projects/${encodeURIComponent(project.slug)}/memory-counts`,
        );
        if (res.ok && !cancelled) setMemoryCounts(await res.json());
      } catch {
        // The dialog just leaves the counts out.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [dialog, project.slug]);

  const callerRole =
    project.members.find((member) => member.user_id === callerUserId)?.role ??
    null;
  const canLead =
    isInstanceAdmin ||
    project.owner_user_id === callerUserId ||
    callerRole === "lead";
  // A viewer — or a shared-read principal with no member row — sees none of
  // the three.
  // With a merged overflow menu a viewer still needs the More entry.
  if (!canLead && callerRole !== "member" && !onOpenMore) return null;

  const slugPath = `/api/projects/${encodeURIComponent(project.slug)}`;
  const hasDoneWork = project.outputs.some(
    (output) => output.status === "delivered" || output.status === "accepted",
  );
  // The §12 preconditions, derived from the same record the page renders:
  // archived, and no run, no delivered/accepted output, no card. The server
  // re-checks all of them — this gate only decides what the menu offers.
  // The card count is the principal-blind one the delete route counts
  // (U5 + U8): a lead who cannot see a colleague's private card is not
  // offered a Delete the route will refuse.
  const cardCount =
    project.card_rollup.total_all_principals ??
    project.card_rollup.total_with_archived ??
    project.card_rollup.total;
  const canDuplicate = canLead || callerRole === "member";
  const deleteEligible =
    project.archived &&
    project.runs.length === 0 &&
    !hasDoneWork &&
    cardCount === 0;

  const closeAll = () => {
    setOpen(false);
    setDialog(null);
    setReason("");
    setTypedSlug("");
    setCopyName("");
    setTemplateName("");
    setTemplateInputs("");
    duplicateAction.clearError();
    templateAction.clearError();
    archiveAction.clearError();
    restoreAction.clearError();
    deleteAction.clearError();
  };

  const archive = () =>
    archiveAction.run(`${slugPath}/archive`, {
      body: reason.trim() ? { reason: reason.trim() } : {},
      // The write answers with the updated row; the refresh shows it shelved.
      onSuccess: () => closeAll(),
    });

  const restore = () =>
    restoreAction.run(`${slugPath}/restore`, { onSuccess: () => closeAll() });

  const deletePermanently = () =>
    deleteAction.run(`${slugPath}?confirm=${encodeURIComponent(typedSlug)}`, {
      method: "DELETE",
      skipRefresh: true,
      // The row is gone — leave before the detail page renders a ghost.
      onSuccess: () => startNavigation(() => router.push("/projects")),
    });

  const saveTemplate = () =>
    templateAction.run("/api/project-templates", {
      body: {
        from_project: project.slug,
        name: templateName.trim(),
        inputs: templateInputs
          .split("\n")
          .map((title) => title.trim())
          .filter(Boolean)
          .map((title) => ({ title, required: true })),
      },
      skipRefresh: true,
      onSuccess: (data) =>
        startNavigation(() =>
          router.push(`/projects/templates/${encodeURIComponent(data.slug)}`),
        ),
    });

  const duplicate = () =>
    duplicateAction.run(`${slugPath}/duplicate`, {
      body: copyName.trim() ? { name: copyName.trim() } : {},
      skipRefresh: true,
      // Open the new project: its own record, ready for its own inputs.
      onSuccess: (data) =>
        startNavigation(() =>
          router.push(`/projects/${encodeURIComponent(data.slug)}`),
        ),
    });

  const itemClass =
    "block w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-[var(--color-surface-2)] disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <BusyRegion busy={busy} label="Working…">
      <div data-component="ProjectLifecycleMenu" className="relative">
        <button
          type="button"
          aria-label="Project actions"
          aria-expanded={open}
          onClick={() => setOpen((prev) => !prev)}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-2.5 py-1 text-sm text-[var(--color-muted)]"
        >
          ⋯
          {badge ? (
            <span className="rounded-[var(--radius-full)] bg-[var(--color-accent)] px-1.5 text-[10px] font-semibold text-[var(--color-accent-fg)]">
              {badge}
            </span>
          ) : null}
        </button>

        {/* Kept mounted (hidden) so the affordances are inspectable even
            closed; a fixed backdrop catches taps outside. */}
        {open ? (
          <button
            type="button"
            aria-label="Close menu"
            tabIndex={-1}
            onClick={() => setOpen(false)}
            className="fixed inset-0 z-30 cursor-default"
          />
        ) : null}
        <div
          data-component="ProjectLifecycleMenuItems"
          className={`absolute right-0 z-40 mt-1 w-60 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-1 shadow-lg ${open ? "" : "hidden"}`}
        >
          {onOpenMore ? (
            <button
              type="button"
              data-action="project-more"
              data-appmcp-hint="Opens the More sheet — skills, settings and log"
              onClick={() => {
                setOpen(false);
                onOpenMore();
              }}
              className={itemClass}
            >
              More — skills, settings, log
            </button>
          ) : null}
          {project.archived ? (
            <>
              <ActionButton
                busy={restoreAction.busy}
                pendingLabel="Restoring…"
                onClick={() => void restore()}
                disabled={busy || !canLead}
                title={canLead ? undefined : "Only a lead can restore this project"}
                className={itemClass}
              >
                Restore project
              </ActionButton>
              <ActionError
                action={restoreAction}
                className="flex flex-wrap items-center gap-2 px-3 py-2 text-xs text-[var(--color-danger)]"
              />
            </>
          ) : (
            <button
              type="button"
              onClick={() => setDialog("archive")}
              disabled={busy || !canLead}
              title={canLead ? undefined : "Only a lead can archive this project"}
              className={itemClass}
            >
              Archive project…
            </button>
          )}
          {canDuplicate ? (
            <button
              type="button"
              onClick={() => {
                setCopyName(`${project.name} (copy)`);
                setDialog("duplicate");
              }}
              disabled={busy}
              className={itemClass}
            >
              Duplicate project…
            </button>
          ) : null}
          {isInstanceAdmin ? (
            <button
              type="button"
              onClick={() => {
                setTemplateName(project.name);
                setDialog("template");
              }}
              disabled={busy}
              className={itemClass}
            >
              Save as template…
            </button>
          ) : null}
          {canLead && deleteEligible ? (
            <button
              type="button"
              onClick={() => setDialog("delete")}
              disabled={busy}
              className={`${itemClass} text-[var(--color-danger)]`}
            >
              Delete permanently…
            </button>
          ) : null}
          {!canLead ? (
            <p className="px-3 py-2 text-xs text-[var(--color-muted)]">
              Only a lead can change this project&apos;s lifecycle.
            </p>
          ) : null}
        </div>

        {dialog === "archive" ? (
          <div
            data-component="ArchiveDialog"
            role="dialog"
            aria-modal="true"
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          >
            <div className="w-full max-w-sm rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
              <h2 className="text-base font-semibold">Archive this project?</h2>
              <p className="mt-1 text-sm text-[var(--color-muted)]">
                It leaves the list and stops running — every run, output and
                score stays on the record, and you can restore it any time.
              </p>
              <label className="mt-3 flex flex-col gap-1 text-sm">
                <span>Why? (optional, recorded)</span>
                <input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="Done for the term"
                  className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm outline-none focus:border-[var(--color-accent)]"
                />
              </label>
              <ActionError action={archiveAction} />
              <div className="mt-3 flex justify-end gap-2">
                <button data-appmcp-hint="Cancels archiving"
                  type="button"
                  data-appmcp-hint="Close this dialog without changing the project"
                  onClick={closeAll}
                  disabled={busy}
                  className="rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm disabled:opacity-50"
                >
                  Cancel
                </button>
                <ActionButton data-appmcp-hint="Archives this project"
                  busy={archiveAction.busy}
                  pendingLabel="Archiving…"
                  data-appmcp-hint="Archive this project"
                  onClick={() => void archive()}
                  disabled={busy}
                  className="rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
                >
                  Archive
                </ActionButton>
              </div>
            </div>
          </div>
        ) : null}

        {dialog === "duplicate" ? (
          <div
            data-component="DuplicateDialog"
            role="dialog"
            aria-modal="true"
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          >
            <div className="w-full max-w-sm rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
              <h2 className="text-base font-semibold">Duplicate this project?</h2>
              <p className="mt-1 text-sm text-[var(--color-muted)]">
                The new project gets the same plan, guidance, outputs, people
                and tools. It starts with no runs, cards, chat or input files,
                so you can add its own data and start its own runs.
              </p>
              <label className="mt-3 flex flex-col gap-1 text-sm">
                <span>Name</span>
                <input data-appmcp-hint="Name of the duplicated project"
                  value={copyName}
                  data-appmcp-hint="Name for the copy of this project"
                  onChange={(e) => setCopyName(e.target.value)}
                  maxLength={60}
                  className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm outline-none focus:border-[var(--color-accent)]"
                />
              </label>
              <ActionError action={duplicateAction} />
              <div className="mt-3 flex justify-end gap-2">
                <button data-appmcp-hint="Cancels duplicating"
                  type="button"
                  data-appmcp-hint="Close this dialog without changing the project"
                  onClick={closeAll}
                  disabled={busy}
                  className="rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm disabled:opacity-50"
                >
                  Cancel
                </button>
                <ActionButton data-appmcp-hint="Duplicates this project with an empty record"
                  busy={duplicateAction.busy || navigating}
                  pendingLabel="Duplicating…"
                  data-appmcp-hint="Create the copy of this project"
                  onClick={() => void duplicate()}
                  disabled={busy || !copyName.trim()}
                  className="rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
                >
                  Duplicate
                </ActionButton>
              </div>
            </div>
          </div>
        ) : null}

        {dialog === "template" ? (
          <div
            data-component="SaveTemplateDialog"
            role="dialog"
            aria-modal="true"
            aria-label="Save as template"
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          >
            <div className="w-full max-w-md rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
              <h2 className="text-base font-semibold">Save as a template?</h2>
              <p className="mt-1 text-sm text-[var(--color-muted)]">
                {project.host_profile ?? "default"} can then start new projects
                with this method in one step.
              </p>
              <div className="mt-3 grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
                <div className="rounded-xl bg-[var(--color-surface-2)] p-2">
                  <p className="font-semibold">Included</p>
                  <p className="text-[var(--color-muted)]">
                    Brief, active plan, guidance, outputs (as pending) and
                    settings.
                  </p>
                </div>
                <div className="rounded-xl bg-[var(--color-surface-2)] p-2">
                  <p className="font-semibold">Not included</p>
                  <p className="text-[var(--color-muted)]">
                    Runs, cards, chat, deliveries, input files, schedule and
                    project memory.
                  </p>
                </div>
              </div>
              <label className="mt-3 flex flex-col gap-1 text-sm">
                <span>Template name</span>
                <input data-appmcp-hint="Name for the new project template"
                  value={templateName}
                  onChange={(e) => setTemplateName(e.target.value)}
                  maxLength={60}
                  className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm outline-none focus:border-[var(--color-accent)]"
                />
              </label>
              <label className="mt-3 flex flex-col gap-1 text-sm">
                <span>Files to ask for each time (one per line, optional)</span>
                <textarea data-appmcp-hint="Files the template asks for each time, one per line"
                  value={templateInputs}
                  onChange={(e) => setTemplateInputs(e.target.value)}
                  rows={3}
                  placeholder="Raw auction workbook"
                  className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm outline-none focus:border-[var(--color-accent)]"
                />
              </label>
              <ActionError action={templateAction} />
              <div className="mt-3 flex justify-end gap-2">
                <button data-appmcp-hint="Cancels saving as a template"
                  type="button"
                  onClick={closeAll}
                  disabled={busy}
                  className="rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm disabled:opacity-50"
                >
                  Cancel
                </button>
                <ActionButton data-appmcp-hint="Saves this project as a reusable template"
                  busy={templateAction.busy || navigating}
                  pendingLabel="Saving…"
                  onClick={() => void saveTemplate()}
                  disabled={busy || !templateName.trim()}
                  className="rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
                >
                  Save template
                </ActionButton>
              </div>
            </div>
          </div>
        ) : null}

        {dialog === "delete" ? (
          <div
            data-component="DeleteDialog"
            role="dialog"
            aria-modal="true"
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          >
            <div className="w-full max-w-sm rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
              <h2 className="text-base font-semibold text-[var(--color-danger)]">
                Delete permanently?
              </h2>
              <p className="mt-1 text-sm text-[var(--color-muted)]">
                This erases the record — goal, outputs, links and settings.
                There is no undo. Archive instead keeps everything and is one
                restore away.
              </p>
              <MemoryKeptNote counts={memoryCounts} />
              <label className="mt-3 flex flex-col gap-1 text-sm">
                <span>
                  Type <code className="font-mono">{project.slug}</code> to
                  confirm
                </span>
                <input data-appmcp-hint="Type the project slug to confirm deletion"
                  value={typedSlug}
                  data-appmcp-hint="Type the project slug to confirm deletion"
                  onChange={(e) => setTypedSlug(e.target.value)}
                  autoComplete="off"
                  className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 font-mono text-sm outline-none focus:border-[var(--color-accent)]"
                />
              </label>
              <ActionError action={deleteAction} />
              <div className="mt-3 flex justify-end gap-2">
                <button data-appmcp-hint="Cancels deleting"
                  type="button"
                  data-appmcp-hint="Close this dialog without changing the project"
                  onClick={closeAll}
                  disabled={busy}
                  className="rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm disabled:opacity-50"
                >
                  Cancel
                </button>
                <ActionButton
                  busy={deleteAction.busy || navigating}
                  pendingLabel="Deleting…"
                  onClick={() => void deletePermanently()}
                  disabled={busy || typedSlug !== project.slug}
                  className="rounded-xl bg-red-500 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
                >
                  Delete forever
                </ActionButton>
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </BusyRegion>
  );
}

/**
 * FG-39: a delete keeps the project's memories and documents, marked as from
 * a deleted project, and the dialog says how many.
 */
export function MemoryKeptNote({
  counts,
}: {
  counts: { memories: number | null; documents: number | null } | null;
}) {
  if (!counts || counts.memories == null || counts.documents == null) return null;
  if (counts.memories === 0 && counts.documents === 0) return null;
  const memories = `${counts.memories} ${counts.memories === 1 ? "memory" : "memories"}`;
  const documents = `${counts.documents} ${counts.documents === 1 ? "document" : "documents"}`;
  return (
    <p data-component="MemoryKeptNote" className="mt-2 text-sm text-[var(--color-muted)]">
      Kept: {memories} and {documents} filed under this project. They stay
      readable, marked as from a deleted project.
    </p>
  );
}
