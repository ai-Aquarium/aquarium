"use client";

import { useId } from "react";

import { useT } from "@/i18n/client";
import type { CloneLinkAction } from "@/types";

export interface CloneLinkAnswer {
  action: CloneLinkAction | null;
  replacement: string;
  reason: string;
}

export const UNANSWERED: CloneLinkAnswer = { action: null, replacement: "", reason: "" };

const ACTIONS: CloneLinkAction[] = ["keep", "replace", "remove"];
const SECTION_RE = /^#[A-Za-z0-9_][\w.:-]{0,99}$/;
const INPUT =
  "min-h-[40px] w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-sm text-[var(--color-fg)] disabled:opacity-60";

function sectionTarget(raw: string): string {
  const text = raw.trim();
  return text === "" || text.startsWith("#") ? text : `#${text}`;
}

export function isAnswered(answer: CloneLinkAnswer): boolean {
  if (answer.action === null) return false;
  if (answer.action === "keep") return true;
  if (answer.reason.trim() === "") return false;
  return answer.action === "remove" || SECTION_RE.test(sectionTarget(answer.replacement));
}

/** One entry of the `POST /api/clones/[id]/link-decisions` body. */
export function linkDecision(target: string, answer: CloneLinkAnswer) {
  return {
    target,
    action: answer.action,
    ...(answer.action === "replace" ? { replacement: sectionTarget(answer.replacement) } : {}),
    ...(answer.action !== "keep" ? { reason: answer.reason.trim() } : {}),
  };
}

/** Keep / jump to a section / remove, with the section and reason a change needs. */
export function CloneLinkChoiceFields({
  label,
  answer,
  redacted,
  disabled,
  sectionsId,
  inline = false,
  onChange,
}: {
  label: string;
  answer: CloneLinkAnswer;
  redacted: boolean;
  disabled: boolean;
  sectionsId?: string;
  /** Put the section and reason side by side when there is room. */
  inline?: boolean;
  onChange: (change: Partial<CloneLinkAnswer>) => void;
}) {
  const t = useT("needsYou");
  const id = useId();
  const field = "flex flex-col gap-1 text-xs font-medium text-[var(--color-muted)]";
  return (
    <>
      <div data-component="CloneLinkChoiceFields" role="radiogroup" aria-label={label} className="flex flex-wrap gap-1.5">
        {ACTIONS.map((value) => (
          <label
            key={value}
            className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-lg border px-3 text-xs font-medium ${
              answer.action === value
                ? "border-[var(--color-accent)] bg-[var(--color-accent)]/15 text-[var(--color-accent)]"
                : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)]"
            } ${disabled ? "opacity-60" : "cursor-pointer"}`}
          >
            <input
              type="radio"
              name={id}
              value={value}
              checked={answer.action === value}
              disabled={disabled}
              data-appmcp-hint={`Link ${label}: ${value}`}
              onChange={() => onChange({ action: value })}
            />
            {t(value === "keep" && redacted ? "cloneLinks.keepRedacted" : `cloneLinks.${value}`)}
          </label>
        ))}
      </div>
      {answer.action === "replace" || answer.action === "remove" ? (
        <div className={`flex flex-col ${inline ? "gap-3 md:flex-row" : "gap-2"}`}>
          {answer.action === "replace" ? (
            <label className={`${field} ${inline ? "md:w-60 md:shrink-0" : ""}`}>
              {t("cloneLinks.sectionLabel")}
              <input
                type="text"
                list={sectionsId}
                value={answer.replacement}
                disabled={disabled}
                placeholder="#about"
                data-appmcp-hint={`Section ${label} jumps to`}
                onChange={(e) => onChange({ replacement: e.target.value })}
                className={`${INPUT} font-mono`}
              />
            </label>
          ) : null}
          <label className={`${field} ${inline ? "min-w-0 md:flex-1" : ""}`}>
            {t("cloneLinks.reasonLabel")}
            <textarea
              rows={1}
              value={answer.reason}
              disabled={disabled}
              maxLength={300}
              data-appmcp-hint={`Why ${label} changes`}
              onChange={(e) => onChange({ reason: e.target.value.replace(/\s*\n\s*/g, " ") })}
              className={`${INPUT} field-sizing-content resize-none py-2`}
            />
          </label>
        </div>
      ) : null}
    </>
  );
}
