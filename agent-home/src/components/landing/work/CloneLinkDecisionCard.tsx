"use client";

import Link from "next/link";
import { useId, useState } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import {
  CloneLinkChoiceFields,
  isAnswered,
  linkDecision,
  UNANSWERED,
  type CloneLinkAnswer,
} from "@/components/tools/CloneLinkChoiceFields";
import { useT } from "@/i18n/client";
import type { CloneLinkQuestion } from "@/types";

export interface CloneLinkDecisionData {
  clone_id: string;
  site_host: string;
  links: CloneLinkQuestion[];
  sections: string[];
  project?: string | null;
}

export function CloneLinkDecisionCard({
  data,
  canDecide,
  onResolved,
  fetchImpl,
}: {
  data: CloneLinkDecisionData;
  canDecide: boolean;
  onResolved?: () => void;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("needsYou");
  const id = useId();
  const action = useProjectAction(fetchImpl);
  const [answers, setAnswers] = useState<Record<string, CloneLinkAnswer>>({});
  const [saved, setSaved] = useState(false);

  const answerFor = (link: CloneLinkQuestion) => answers[link.target] ?? UNANSWERED;
  const update = (link: CloneLinkQuestion, change: Partial<CloneLinkAnswer>) =>
    setAnswers((prev) => ({ ...prev, [link.target]: { ...(prev[link.target] ?? UNANSWERED), ...change } }));
  const incomplete = data.links.some((link) => !isAnswered(answerFor(link)));

  const save = async () => {
    const res = await action.run(`/api/clones/${encodeURIComponent(data.clone_id)}/link-decisions`, {
      method: "POST",
      body: {
        decisions: data.links.map((link) => linkDecision(link.target, answerFor(link))),
      },
      skipRefresh: true,
    });
    if (res?.ok) {
      setSaved(true);
      onResolved?.();
    }
  };

  return (
    <section
      data-component="CloneLinkDecisionCard"
      data-clone-id={data.clone_id}
      data-outcome={saved ? "saved" : "pending"}
      className="flex flex-col gap-3.5 rounded-2xl border border-[var(--color-warn)]/45 bg-[var(--color-surface)] p-4"
    >
      <div className="flex flex-col gap-1">
        <span className="inline-flex w-fit items-center rounded-full border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] px-2.5 py-0.5 text-[11px] font-semibold tracking-wide text-[var(--color-warn-text)]">
          {t("cloneLinks.badge")}
        </span>
        <h3 className="text-base font-semibold text-[var(--color-fg)]">
          {t("cloneLinks.title", { site: data.site_host })}
        </h3>
        <p className="text-xs text-[var(--color-muted)]">{t("cloneLinks.intro")}</p>
      </div>

      <datalist id={`${id}-sections`}>
        {data.sections.map((section) => (
          <option key={section} value={section} />
        ))}
      </datalist>

      <ul className="flex flex-col gap-2.5">
        {data.links.map((link) => {
          const answer = answerFor(link);
          const label = link.labels.join(" / ") || link.target;
          const locked = action.busy || saved || !canDecide;
          return (
            <li
              key={link.target}
              data-testid="clone-link-question"
              className="flex min-w-0 flex-col gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/50 p-3"
            >
              <div className="flex min-w-0 flex-col gap-0.5">
                <p className="text-sm font-semibold text-[var(--color-fg)] [overflow-wrap:anywhere]">{label}</p>
                <code className="font-mono text-xs text-[var(--color-muted)] [overflow-wrap:anywhere]">
                  {link.target}
                </code>
                <p className="text-[11px] text-[var(--color-muted)]">
                  {t("cloneLinks.foundOn", { screens: link.screens.join(", ") })}
                </p>
                {link.owner_site ? (
                  <p className="text-[11px] font-medium text-[var(--color-warn-text)]">{t("cloneLinks.ownerSite")}</p>
                ) : null}
                {link.redacted ? (
                  <p className="text-[11px] font-medium text-[var(--color-warn-text)]">{t("cloneLinks.redacted")}</p>
                ) : null}
              </div>
              <CloneLinkChoiceFields
                label={label}
                answer={answer}
                redacted={link.redacted}
                disabled={locked}
                sectionsId={`${id}-sections`}
                onChange={(change) => update(link, change)}
              />
            </li>
          );
        })}
      </ul>

      {action.error ? (
        <p
          role="alert"
          className="rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-3 py-2 text-xs text-[var(--color-danger)]"
        >
          {action.error}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        {saved ? (
          <p
            role="status"
            className="inline-flex w-fit items-center rounded-full border border-[var(--color-success)]/40 bg-[var(--color-success)]/15 px-3 py-1 text-xs font-medium text-[var(--color-success)]"
          >
            {t("cloneLinks.saved")}
          </p>
        ) : canDecide ? (
          <button
            type="button"
            disabled={action.busy || incomplete}
            data-action="clone-link-decisions-save"
            data-appmcp-hint={`Save link choices for ${data.site_host}`}
            onClick={() => void save()}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] hover:opacity-95 disabled:cursor-default disabled:opacity-60"
          >
            {action.busy ? t("cloneLinks.saving") : t("cloneLinks.save")}
          </button>
        ) : (
          <p className="text-xs text-[var(--color-muted)]">{t("cloneLinks.ownerAdminOnly")}</p>
        )}
        {data.project ? (
          <Link
            href={`/projects/${encodeURIComponent(data.project)}`}
            data-action="clone-open-project"
            data-appmcp-hint={`Open project ${data.project}`}
            className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3.5 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40"
          >
            {t("cloneApproval.openProject")}
          </Link>
        ) : null}
        {canDecide && !saved && incomplete ? (
          <p className="text-xs text-[var(--color-muted)]">{t("cloneLinks.incomplete")}</p>
        ) : null}
      </div>
    </section>
  );
}
