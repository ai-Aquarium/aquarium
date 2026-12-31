"use client";

import { useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { ActionError } from "@/components/projects/outputs/ActionError";
import {
  decodeEscapes,
  deliveryTitle,
  groupVersions,
  outputStateLabel,
  versionLabel,
} from "@/components/projects/outputs/artifacts";
import { FileBadge } from "@/components/projects/outputs/FileBadge";
import { OpenArtifact, type OpenFile } from "@/components/projects/outputs/OpenArtifact";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { AppCard, itemFromLinkedApp } from "@/components/tools/AppCard";
import { Pill, type Tone } from "@/components/ui/Pill";
import { normalizeAppFileHref } from "@/lib/http/link-rel";
import { useT } from "@/i18n/client";
import type {
  ProjectArtifact,
  ProjectLinkedApp,
  ProjectOutputStatus,
  ProjectOutputWithDeliveries,
} from "@/types";
import { useTimeLabel } from "@/components/projects/useTimeLabel";

/** The distinct notes a version's files were delivered with. */
function versionNotes(files: { delivery: { note: string | null } }[]): string[] {
  return [...new Set(files.map((f) => f.delivery.note?.trim() ?? "").filter(Boolean))];
}

const STATUS_TONE: Record<ProjectOutputStatus, Tone> = {
  pending: "muted",
  in_progress: "accent",
  delivered: "warning",
  accepted: "success",
  dropped: "danger",
};

export interface AcceptEnvelope {
  output?: Partial<ProjectOutputWithDeliveries>;
  offers_closure?: boolean;
}

/**
 * One declared output with everything about it in one place: its state,
 * the decoded spec, each version (one per run) with its files, and the
 * verbs — Accept · Request changes · Mark superseded. Each verb has its own
 * action lock, so this card's buttons never wait on another card's.
 */
export function DeliverableCard({
  slug,
  output,
  artifacts,
  linkedApps = [],
  archived,
  onAccepted,
  onUpdated,
  onRemoved,
  onChangeRequest,
  onOpenFile,
  onDownloadFile,
  resolving,
  fetchImpl,
}: {
  slug: string;
  output: ProjectOutputWithDeliveries;
  artifacts: ProjectArtifact[];
  linkedApps?: ProjectLinkedApp[];
  archived: boolean;
  onAccepted: (outputId: string, envelope: AcceptEnvelope) => void;
  onUpdated: (row: Partial<ProjectOutputWithDeliveries> & { id: string }) => void;
  onRemoved: (outputId: string) => void;
  onChangeRequest?: (text?: string) => void;
  onOpenFile?: OpenFile;
  onDownloadFile?: OpenFile;
  resolving?: string | null;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("projects");
  const timeLabel = useTimeLabel();
  const accept = useProjectAction<AcceptEnvelope>(fetchImpl);
  const supersede = useProjectAction<ProjectOutputWithDeliveries>(fetchImpl);
  const remove = useProjectAction<{ deleted: string }>(fetchImpl);
  const [openedPreviews, setOpenedPreviews] = useState<ReadonlySet<string>>(() => new Set());
  const base = `/api/projects/${encodeURIComponent(slug)}/outputs/${encodeURIComponent(output.id)}`;
  const versions = groupVersions(output, artifacts);
  const latest = versions[0];
  const title = decodeEscapes(output.title);
  const spec = decodeEscapes(output.spec);
  const anyBusy = accept.busy || supersede.busy || remove.busy;
  const acceptLocked =
    output.status === "delivered" &&
    linkedApps.some(
      (app) =>
        !app.preview_opened_at &&
        app.state !== "live" &&
        app.state !== "archived" &&
        !app.live_path &&
        !openedPreviews.has(app.name),
    );

  const renderVersion = (v: (typeof versions)[number]) => (
    <li key={`${v.version}`} data-component="OutputVersion">
      <p className="text-xs text-[var(--color-muted)]">
        {versionLabel(v)} · {timeLabel(v.deliveredAt)}
      </p>
      <ul className="mt-1 flex flex-col gap-1">
        {v.files.map(({ delivery, artifact }) => {
          const name = artifact?.title ?? deliveryTitle(delivery, title);
          const rawHref =
            delivery.link_kind === "url" ||
            /^(?:https?:\/\/|\/api\/files\/|\/view\/)/i.test(delivery.link_ref ?? "")
              ? normalizeAppFileHref(delivery.link_ref) ?? null
              : null;
          const file = artifact
            ? { ...artifact, href: normalizeAppFileHref(artifact.href) ?? null }
            : {
                title: name,
                href: rawHref,
                link_kind: delivery.link_kind,
                link_ref: delivery.link_ref,
                ext: null,
                mime: null,
              };
          return (
            <li
              key={delivery.id}
              className="flex items-center gap-2 rounded-lg bg-[var(--color-surface-2)] px-2 py-1.5"
            >
              <FileBadge file={{ ...file, title: name }} />
              <span className="min-w-0 flex-1 break-all text-sm" title={name}>
                {name}
              </span>
              {output.status !== "dropped" ? (
                <Pill tone="accent">
                  <span data-testid="final-output-badge">Final output</span>
                </Pill>
              ) : null}
              {delivery.link_ref || artifact?.href ? (
                <OpenArtifact file={{ ...file, title: name }} onOpenFile={onOpenFile} onDownloadFile={onDownloadFile} resolving={resolving} />
              ) : null}
            </li>
          );
        })}
      </ul>
      {versionNotes(v.files).map((note) => (
        <p
          key={note}
          data-testid="delivery-note"
          className="mt-1 whitespace-pre-line rounded-lg border border-[var(--color-border)] px-2 py-1.5 text-xs leading-relaxed text-[var(--color-muted)]"
        >
          {note}
        </p>
      ))}
    </li>
  );

  return (
    <li
      data-component="DeliverableCard"
      data-output-id={output.id}
      className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 text-sm font-medium">{title}</span>
        <Pill>{output.required ? "required" : "optional"}</Pill>
        <Pill tone={STATUS_TONE[output.status]}>
          <span data-testid="output-state">
            {outputStateLabel(output.status)}
            {latest && output.status !== "dropped" ? ` · v${latest.version}` : ""}
          </span>
        </Pill>
      </div>
      {spec ? <p className="mt-1 text-xs text-[var(--color-muted)]">{spec}</p> : null}

      {output.status === "accepted" && output.accepted_at != null ? (
        <p className="mt-2 text-xs text-[var(--color-muted)]">
          accepted {timeLabel(output.accepted_at)}
          {output.accepted_by ? ` by ${output.accepted_by}` : ""}
        </p>
      ) : null}

      {linkedApps.length > 0 ? (
        <div className="mt-3 flex flex-col gap-2" data-testid="linked-apps">
          {linkedApps.map((app) => (
            <AppCard
              key={app.name}
              item={itemFromLinkedApp(app)}
              variant="full"
              fetchImpl={fetchImpl}
              onOpenPreview={(opened) => {
                setOpenedPreviews((prev) => {
                  const next = new Set(prev);
                  next.add(opened.name);
                  return next;
                });
              }}
            />
          ))}
        </div>
      ) : null}

      {acceptLocked && !archived ? (
        <div
          role="status"
          data-testid="preview-gate-notice"
          className="mt-3 flex items-start gap-2 rounded-xl border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-3 py-2.5 text-xs text-[var(--color-warn-text)]"
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            aria-hidden="true"
            className="mt-0.5 shrink-0"
          >
            <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
            <path d="M7 11V7a5 5 0 0 1 10 0v4" />
          </svg>
          <span>{t("outputs.previewGateNotice")}</span>
        </div>
      ) : null}

      {!archived && output.status !== "dropped" ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {output.status === "delivered" ? (
            <ActionButton
              busy={accept.busy}
              pendingLabel="Accepting…"
              disabled={anyBusy || acceptLocked}
              data-accept-locked={acceptLocked ? "true" : undefined}
              data-appmcp-hint={
                acceptLocked ? t("outputs.acceptLockedHint") : `Accept output ${title}`
              }
              title={acceptLocked ? t("outputs.acceptLockedHint") : undefined}
              onClick={() =>
                void accept.run(`${base}/accept`, {
                  onSuccess: (data) => onAccepted(output.id, data),
                })
              }
              className="inline-flex min-h-[44px] items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-3.5 py-2 text-xs font-medium text-[var(--color-accent-fg)] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {acceptLocked ? (
                <svg
                  width="12"
                  height="12"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  aria-hidden="true"
                >
                  <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
                  <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                </svg>
              ) : null}
              Accept
            </ActionButton>
          ) : null}
          {onChangeRequest ? (
            <button
              type="button"
              onClick={() => onChangeRequest(`Change output ${title}: `)}
              disabled={anyBusy}
              className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-xs disabled:opacity-50"
            >
              Request changes…
            </button>
          ) : null}
          {output.status !== "pending" || output.deliveries.length > 0 ? (
            <ActionButton
              busy={supersede.busy}
              pendingLabel="Marking superseded…"
              disabled={anyBusy}
              onClick={() =>
                void supersede.run(base, {
                  method: "PATCH",
                  body: { status: "dropped" },
                  onSuccess: (row) => onUpdated({ ...row, id: output.id }),
                })
              }
              className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-xs text-[var(--color-muted)] disabled:opacity-50"
            >
              Mark superseded
            </ActionButton>
          ) : (
            <ActionButton
              busy={remove.busy}
              pendingLabel="Removing…"
              disabled={anyBusy}
              onClick={() =>
                void remove.run(base, {
                  method: "DELETE",
                  onSuccess: () => onRemoved(output.id),
                })
              }
              className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-xs text-[var(--color-muted)] disabled:opacity-50"
            >
              Remove
            </ActionButton>
          )}
        </div>
      ) : null}
      {output.status === "delivered" && !archived ? (
        <p className="mt-1 text-xs text-[var(--color-muted)]">
          Delivered — waiting for you to judge it met the spec. Accepting is a human act; the agent cannot do it for you.
        </p>
      ) : null}
      <ActionError action={accept} />
      <ActionError action={supersede} />
      <ActionError action={remove} />
      {versions.length === 0 ? (
        <p className="mt-2 text-xs text-[var(--color-muted)]">Nothing delivered yet.</p>
      ) : (
        <>
          <ol className="mt-3 flex flex-col gap-2">{renderVersion(versions[0]!)}</ol>
          {versions.length > 1 ? (
            <details data-testid="older-versions" className="mt-2">
              <summary className="cursor-pointer text-xs text-[var(--color-muted)]">
                Earlier versions ({versions.length - 1})
              </summary>
              <ol className="mt-2 flex flex-col gap-2">{versions.slice(1).map(renderVersion)}</ol>
            </details>
          ) : null}
        </>
      )}
    </li>
  );
}
