"use client";

import { useState } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import {
  CloneLinkChoiceFields,
  isAnswered,
  linkDecision,
  type CloneLinkAnswer,
} from "@/components/tools/CloneLinkChoiceFields";
import { useT } from "@/i18n/client";
import type { CloneLinkSaveResult, CloneReviewLink } from "@/types";

/** Change what one link of the original does in the clone. Saving sends the clone back to its build step. */
export function CloneLinkEditor({
  cloneId,
  link,
  screens,
  onSaved,
  onCancel,
  fetchImpl,
}: {
  cloneId: string;
  link: CloneReviewLink;
  screens: string[];
  onSaved: (result: CloneLinkSaveResult) => void;
  onCancel: () => void;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("tools");
  const action = useProjectAction<CloneLinkSaveResult>(fetchImpl);
  const [initial] = useState<CloneLinkAnswer>({
    action: link.decision?.action ?? "keep",
    replacement: link.decision?.replacement ?? "",
    reason: link.decision && link.decision.action !== "keep" ? link.decision.reason : "",
  });
  const [answer, setAnswer] = useState(initial);
  const label = link.label || link.original_target;
  const body = linkDecision(link.original_target, answer);
  // Saving the same choice again retries a rebuild that never started.
  const unchanged = link.rebuild !== "waiting" && JSON.stringify(body) === JSON.stringify(linkDecision(link.original_target, initial));

  const save = async () => {
    const res = await action.run(`/api/clones/${encodeURIComponent(cloneId)}/link-decisions`, {
      method: "POST",
      body: { decisions: [body] },
    });
    if (res?.ok && res.data) onSaved(res.data);
  };

  return (
    <div
      data-component="CloneLinkEditor"
      aria-busy={action.busy}
      className="flex min-w-0 flex-col gap-3 rounded-xl border border-[var(--color-accent)]/45 bg-[var(--color-surface-2)]/50 p-3"
    >
      <div className="flex flex-col gap-0.5">
        <p className="text-sm font-semibold text-[var(--color-fg)] [overflow-wrap:anywhere]">
          {t("clone.review.links.editTitle", { label })}
        </p>
        <p className="text-[11px] text-[var(--color-muted)]">
          {t("clone.review.links.foundOn", { screens: screens.join(", ") })}
        </p>
      </div>
      <CloneLinkChoiceFields
        inline
        label={label}
        answer={answer}
        redacted={link.original_target.includes("[REDACTED")}
        disabled={action.busy}
        onChange={(change) => setAnswer((prev) => ({ ...prev, ...change }))}
      />
      {action.error ? (
        <p
          role="alert"
          className="rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-3 py-2 text-xs text-[var(--color-danger)] [overflow-wrap:anywhere]"
        >
          {t("clone.review.links.notSaved", { error: action.error })}
        </p>
      ) : null}
      <p className="text-xs text-[var(--color-muted)]">{t("clone.review.links.rebuildNote")}</p>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={action.busy || unchanged || !isAnswered(answer)}
          data-action="clone-link-change-save"
          data-appmcp-hint={`Save what ${label} does in the clone`}
          onClick={() => void save()}
          className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95 disabled:cursor-default disabled:opacity-60"
        >
          {action.busy ? t("clone.review.links.saving") : t("clone.review.links.saveChange")}
        </button>
        <button
          type="button"
          disabled={action.busy}
          data-action="clone-link-change-cancel"
          data-appmcp-hint="Close without changing the link"
          onClick={onCancel}
          className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3.5 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40 disabled:cursor-default disabled:opacity-60"
        >
          {t("clone.review.links.cancel")}
        </button>
      </div>
    </div>
  );
}
