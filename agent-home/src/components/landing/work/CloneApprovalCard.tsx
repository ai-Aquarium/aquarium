"use client";

import Link from "next/link";
import { useState } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import { useT } from "@/i18n/client";

export interface CloneApprovalData {
  clone_id: string;
  site_host: string;
  requester_name: string;
  requester_role?: string | null;
  target_hosting: "internal" | "external";
  permission_confirmed_at?: string | null;
  allowed_origins: string[];
  retention_days?: number;
  project?: string | null;
}

/**
 * Needs You → "Approve copying <site>" card (Figma 273-443 desktop / 273-521 mobile).
 * Approve and Decline are strictly gated to owner/admin (`canApprove`).
 */
export function CloneApprovalCard({
  data,
  canApprove,
  onResolved,
  fetchImpl,
}: {
  data: CloneApprovalData;
  canApprove: boolean;
  onResolved?: (outcome: "approved" | "declined") => void;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("needsYou");
  const approveAction = useProjectAction<{ project?: string | null }>(fetchImpl);
  const declineAction = useProjectAction(fetchImpl);
  const [outcome, setOutcome] = useState<"approved" | "declined" | null>(null);
  const [linkedProject, setLinkedProject] = useState<string | null>(
    data.project?.trim() ? data.project.trim() : null,
  );

  const busy = approveAction.busy || declineAction.busy;
  const error = approveAction.error ?? declineAction.error;
  const targetLabel =
    data.target_hosting === "external"
      ? t("cloneApproval.targetExternal")
      : t("cloneApproval.targetInternal");
  const requester = data.requester_role
    ? `${data.requester_name} (${data.requester_role})`
    : data.requester_name;
  const retentionDays = data.retention_days ?? 7;

  const handleApprove = async () => {
    const res = await approveAction.run(
      `/api/clones/${encodeURIComponent(data.clone_id)}/approve`,
      { method: "POST", body: {}, skipRefresh: true },
    );
    if (res?.ok) {
      const slug =
        typeof res.data?.project === "string" && res.data.project.trim()
          ? res.data.project.trim()
          : null;
      if (slug) setLinkedProject(slug);
      setOutcome("approved");
      onResolved?.("approved");
    }
  };

  const handleDecline = async () => {
    const res = await declineAction.run(
      `/api/clones/${encodeURIComponent(data.clone_id)}/decline`,
      { method: "POST", body: {}, skipRefresh: true },
    );
    if (res?.ok) {
      setOutcome("declined");
      onResolved?.("declined");
    }
  };

  return (
    <section
      data-component="CloneApprovalCard"
      data-clone-id={data.clone_id}
      data-outcome={outcome ?? "pending"}
      className="flex flex-col gap-3.5 rounded-2xl border border-[var(--color-warn)]/45 bg-[var(--color-surface)] p-4"
    >
      <div className="flex flex-col gap-1">
        <span className="inline-flex w-fit items-center rounded-full border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-2.5 py-0.5 text-[11px] font-semibold tracking-wide text-[var(--color-warn-text)]">
          {t("cloneApproval.badge")}
        </span>
        <h3 className="text-base font-semibold text-[var(--color-fg)]">
          {t("cloneApproval.title", { site: data.site_host })}
        </h3>
        <p className="text-xs text-[var(--color-muted)]">
          {t("cloneApproval.requesterLine", {
            requester,
            target: targetLabel,
          })}
        </p>
      </div>

      <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/70 px-3 py-2 text-xs text-[var(--color-fg)]">
        {t("cloneApproval.permissionConfirmed", {
          when: data.permission_confirmed_at ?? "just now",
        })}
      </div>

      <div className="flex flex-col gap-1.5">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--color-muted)]">
          {t("cloneApproval.allowedOriginsLabel")}
        </p>
        <div className="flex flex-wrap gap-1.5">
          {data.allowed_origins.map((origin) => (
            <code
              key={origin}
              className="rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 py-1 font-mono text-xs text-[var(--color-fg)]"
            >
              {origin}
            </code>
          ))}
        </div>
      </div>

      <div className="flex flex-col gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/50 p-3">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--color-muted)]">
          {t("cloneApproval.whatRecordedLabel")}
        </p>
        <ul className="flex flex-col gap-1 text-xs text-[var(--color-fg)]">
          <li className="flex items-start gap-2">
            <span aria-hidden="true" className="text-[var(--color-accent)]">•</span>
            <span>{t("cloneApproval.recordDom")}</span>
          </li>
          <li className="flex items-start gap-2">
            <span aria-hidden="true" className="text-[var(--color-accent)]">•</span>
            <span>{t("cloneApproval.recordApi")}</span>
          </li>
          <li className="flex items-start gap-2">
            <span aria-hidden="true" className="text-[var(--color-accent)]">•</span>
            <span>{t("cloneApproval.recordRetention", { days: retentionDays })}</span>
          </li>
          <li className="flex items-start gap-2">
            <span aria-hidden="true" className="text-[var(--color-accent)]">•</span>
            <span>{t("cloneApproval.recordAudit")}</span>
          </li>
        </ul>
      </div>

      {error ? (
        <p
          role="alert"
          className="rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-3 py-2 text-xs text-[var(--color-danger)]"
        >
          {error || t("cloneApproval.actionFailed")}
        </p>
      ) : null}

      {outcome === "approved" ? (
        <div className="flex flex-wrap items-center gap-2">
          <p
            role="status"
            className="inline-flex w-fit items-center rounded-full border border-[var(--color-success)]/40 bg-[var(--color-success)]/15 px-3 py-1 text-xs font-medium text-[var(--color-success)]"
          >
            {t("cloneApproval.approvedStatus")}
          </p>
          {linkedProject ? (
            <Link
              href={`/projects/${encodeURIComponent(linkedProject)}`}
              data-action="clone-open-project"
              data-appmcp-hint={`Open project ${linkedProject}`}
              className="inline-flex min-h-[36px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-xs font-semibold text-[var(--color-fg)] hover:bg-[var(--color-border)]/40"
            >
              {t("cloneApproval.openProject")}
            </Link>
          ) : null}
        </div>
      ) : outcome === "declined" ? (
        <p
          role="status"
          className="inline-flex w-fit items-center rounded-full border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-1 text-xs font-medium text-[var(--color-muted)]"
        >
          {t("cloneApproval.declinedStatus")}
        </p>
      ) : canApprove ? (
        <div className="flex flex-wrap items-center gap-2 pt-0.5">
          <button
            type="button"
            disabled={busy}
            data-action="clone-approve"
            data-appmcp-hint={`Approve copying ${data.site_host}`}
            onClick={() => void handleApprove()}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95 disabled:cursor-default disabled:opacity-60"
          >
            {approveAction.busy ? t("cloneApproval.approving") : t("cloneApproval.approve")}
          </button>
          <button
            type="button"
            disabled={busy}
            data-action="clone-decline"
            data-appmcp-hint={`Decline copying ${data.site_host}`}
            onClick={() => void handleDecline()}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40 disabled:cursor-default disabled:opacity-50"
          >
            {declineAction.busy ? t("cloneApproval.declining") : t("cloneApproval.decline")}
          </button>
          {linkedProject ? (
            <Link
              href={`/projects/${encodeURIComponent(linkedProject)}`}
              data-action="clone-open-project"
              data-appmcp-hint={`Open project ${linkedProject}`}
              className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3.5 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40"
            >
              {t("cloneApproval.openProject")}
            </Link>
          ) : null}
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <p
            data-testid="clone-owner-admin-only"
            className="text-xs text-[var(--color-muted)]"
          >
            {t("cloneApproval.ownerAdminOnly")}
          </p>
          {linkedProject ? (
            <Link
              href={`/projects/${encodeURIComponent(linkedProject)}`}
              data-action="clone-open-project"
              data-appmcp-hint={`Open project ${linkedProject}`}
              className="inline-flex min-h-[36px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-xs font-semibold text-[var(--color-fg)] hover:bg-[var(--color-border)]/40"
            >
              {t("cloneApproval.openProject")}
            </Link>
          ) : null}
        </div>
      )}
    </section>
  );
}
