"use client";

import { useT } from "@/i18n";
import type { RunCardRef } from "@/lib/chat/run-card";
import { refHref } from "@/lib/refs";

/**
 * The card an agent's reply carries after starting a project run the person
 * asked for in the chat: the run, the plan revision it uses (and whether the
 * run made it active), and Open run.
 */
export function RunCard({ card }: { card: RunCardRef }) {
  const t = useT("projects");
  return (
    <div
      data-component="RunChatCard"
      data-ref={card.ref}
      className="mt-2 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3 text-sm"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">{t("chatCard.runStarted", { run: card.runNo })}</span>
        <span className="rounded-[var(--radius-sm)] bg-[var(--color-surface-2)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--color-muted)]">
          {card.ref}
        </span>
      </div>
      <p className="mt-1 text-xs text-[var(--color-muted)]">
        {card.activated
          ? t("chatCard.runPlanActivated", { rev: card.rev })
          : t("chatCard.runPlan", { rev: card.rev })}
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <a
          href={refHref(card.ref)}
          data-action="open-run"
          data-appmcp-hint="Open the run this chat started"
          className="inline-flex min-h-[44px] items-center rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-xs font-medium hover:bg-[var(--color-surface-2)]"
        >
          {t("chatCard.openRun")}
        </a>
      </div>
    </div>
  );
}
