"use client";

import { useT } from "@/i18n";

/**
 * Shown at the top of Project chat next to a drafted plan: replaces the old
 * separate "Here's what I understood" confirm step so the owner can check the
 * agent's summary alongside the plan and ask for changes in chat.
 */
export function ChatUnderstandingCard({
  understanding,
  onSuggestEdit,
}: {
  understanding: string;
  onSuggestEdit?: (text: string) => void;
}) {
  const t = useT("projects");
  const text = understanding.trim();
  if (!text) return null;

  return (
    <section
      data-component="ChatUnderstandingCard"
      className="mb-2 shrink-0 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 p-3.5"
    >
      <h2 className="text-sm font-semibold text-[var(--color-fg)]">
        {t("scopeChat.understoodTitle")}
      </h2>
      <p className="mt-1.5 whitespace-pre-wrap text-sm text-[var(--color-fg)]/90">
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
    </section>
  );
}
