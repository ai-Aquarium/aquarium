"use client";

import { useState } from "react";

import { useT } from "@/i18n";

/**
 * Shown at the top of Project chat while a drafted plan waits for approval:
 * replaces the old separate "Here's what I understood" confirm step so the
 * owner can check the agent's summary alongside the plan and ask for changes
 * in chat. Collapsed to one line so it doesn't push the chat down.
 */
export function ChatUnderstandingCard({
  understanding,
  onSuggestEdit,
}: {
  understanding: string;
  onSuggestEdit?: (text: string) => void;
}) {
  const t = useT("projects");
  const [open, setOpen] = useState(false);
  const text = understanding.trim();
  if (!text) return null;

  return (
    <section
      data-component="ChatUnderstandingCard"
      className="mb-2 shrink-0 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 px-3.5 py-2"
    >
      <h2 className="text-sm font-semibold text-[var(--color-fg)]">
        <button
          type="button"
          aria-expanded={open}
          data-appmcp-hint={open ? "Hide the agent's summary of the project" : "Show the agent's summary of the project"}
          onClick={() => setOpen((v) => !v)}
          className="flex w-full items-center gap-1.5 text-left lg:!min-h-0"
        >
          <span aria-hidden="true" className={`text-xs transition-transform ${open ? "rotate-90" : ""}`}>
            ▸
          </span>
          {t("scopeChat.understoodTitle")}
        </button>
      </h2>
      {open ? (
        <>
          <p className="mt-1.5 max-h-48 overflow-y-auto whitespace-pre-wrap text-sm text-[var(--color-fg)]/90">
            {text}
          </p>
          {onSuggestEdit ? (
            <button
              type="button"
              data-appmcp-hint="Prefill the chat composer to adjust the plan"
              onClick={() => onSuggestEdit(t("scopeChat.understoodPrefill"))}
              className="mt-2 text-left text-xs text-[var(--color-muted)] underline-offset-2 hover:text-[var(--color-fg)] hover:underline"
            >
              {t("scopeChat.understoodHint")}
            </button>
          ) : (
            <p className="mt-2 text-xs text-[var(--color-muted)]">
              {t("scopeChat.understoodHint")}
            </p>
          )}
        </>
      ) : null}
    </section>
  );
}
