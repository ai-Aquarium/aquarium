"use client";

import Link from "next/link";
import { useId, useState } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import { useT } from "@/i18n/client";
import type { CloneLinkAction, CloneLinkQuestion } from "@/types";

export interface CloneLinkDecisionData {
  clone_id: string;
  site_host: string;
  links: CloneLinkQuestion[];
  sections: string[];
  project?: string | null;
}

interface Answer {
  action: CloneLinkAction | null;
  replacement: string;
  reason: string;
}

const ACTIONS: CloneLinkAction[] = ["keep", "replace", "remove"];
const SECTION_RE = /^#[A-Za-z0-9_][\w.:-]{0,99}$/;
const INPUT =
  "min-h-[40px] w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-sm text-[var(--color-fg)] disabled:opacity-60";

function sectionTarget(raw: string): string {
  const text = raw.trim();
  return text === "" || text.startsWith("#") ? text : `#${text}`;
}

/** A redacted target cannot be kept as it was, so that link needs a deliberate choice. */
function defaultAnswer(link: CloneLinkQuestion): Answer {
  return { action: link.redacted ? null : "keep", replacement: "", reason: "" };
}

function isComplete(answer: Answer): boolean {
  if (answer.action === null) return false;
  if (answer.action === "keep") return true;
  if (answer.reason.trim() === "") return false;
  return answer.action === "remove" || SECTION_RE.test(sectionTarget(answer.replacement));
}

/**
 * Needs You → what each link that can't be copied as-is does in the clone.
 * Follows the "Approve copying <site>" card; owner/admin only (`canDecide`).
 */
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
  const [answers, setAnswers] = useState<Record<string, Answer>>({});
  const [saved, setSaved] = useState(false);

  const answerFor = (link: CloneLinkQuestion) => answers[link.target] ?? defaultAnswer(link);
  const update = (link: CloneLinkQuestion, change: Partial<Answer>) =>
    setAnswers((prev) => ({ ...prev, [link.target]: { ...(prev[link.target] ?? defaultAnswer(link)), ...change } }));
  const incomplete = data.links.some((link) => !isComplete(answerFor(link)));

  const save = async () => {
    const res = await action.run(`/api/clones/${encodeURIComponent(data.clone_id)}/link-decisions`, {
      method: "POST",
      body: {
        decisions: data.links.map((link) => {
          const answer = answerFor(link);
          return {
            target: link.target,
            action: answer.action,
            ...(answer.action === "replace" ? { replacement: sectionTarget(answer.replacement) } : {}),
            ...(answer.action !== "keep" ? { reason: answer.reason.trim() } : {}),
          };
        }),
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
        {data.links.map((link, index) => {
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
              <div role="radiogroup" aria-label={label} className="flex flex-wrap gap-1.5">
                {ACTIONS.map((value) => (
                  <label
                    key={value}
                    className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border px-3 text-xs font-medium ${
                      answer.action === value
                        ? "border-[var(--color-accent)] bg-[var(--color-accent)]/15 text-[var(--color-accent)]"
                        : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)]"
                    } ${locked ? "opacity-60" : "cursor-pointer"}`}
                  >
                    <input
                      type="radio"
                      name={`${id}-${index}`}
                      value={value}
                      checked={answer.action === value}
                      disabled={locked}
                      data-appmcp-hint={`Link ${label}: ${value}`}
                      onChange={() => update(link, { action: value })}
                    />
                    {t(value === "keep" && link.redacted ? "cloneLinks.keepRedacted" : `cloneLinks.${value}`)}
                  </label>
                ))}
              </div>
              {answer.action === "replace" ? (
                <label className="flex flex-col gap-1 text-xs font-medium text-[var(--color-muted)]">
                  {t("cloneLinks.sectionLabel")}
                  <input
                    type="text"
                    list={`${id}-sections`}
                    value={answer.replacement}
                    disabled={locked}
                    placeholder="#about"
                    data-appmcp-hint={`Section ${label} jumps to`}
                    onChange={(e) => update(link, { replacement: e.target.value })}
                    className={`${INPUT} font-mono`}
                  />
                </label>
              ) : null}
              {answer.action === "replace" || answer.action === "remove" ? (
                <label className="flex flex-col gap-1 text-xs font-medium text-[var(--color-muted)]">
                  {t("cloneLinks.reasonLabel")}
                  <input
                    type="text"
                    value={answer.reason}
                    disabled={locked}
                    maxLength={300}
                    data-appmcp-hint={`Why ${label} changes`}
                    onChange={(e) => update(link, { reason: e.target.value })}
                    className={INPUT}
                  />
                </label>
              ) : null}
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
