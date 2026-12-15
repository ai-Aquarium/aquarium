import { useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { Pill } from "@/components/ui/Pill";
import type { Notification } from "@/types";

export interface ApprovalsListProps {
  notifications: Notification[];
  busyId: string | null;
  onAnswer: (item: Notification, value: string) => unknown;
  /** Pass a project run's checkpoint (the run page's Continue). */
  onContinue?: (item: Notification) => unknown;
}

/**
 * FG-10 approvals + proactive asks. Approvals expose Approve/Deny; asks expose
 * Acknowledge. Settled items are shown greyed with their answer so the mobile
 * surface matches the operator console's cross-surface state.
 */
export function ApprovalsList({
  notifications,
  busyId,
  onAnswer,
  onContinue,
}: ApprovalsListProps) {
  if (notifications.length === 0) {
    return (
      <section
        data-component="ApprovalsList"
        className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-6 text-center text-sm text-[var(--color-muted)]"
      >
        No pending approvals or asks in your scope.
      </section>
    );
  }

  return (
    <section
      data-component="ApprovalsList"
      className="grid grid-cols-1 gap-3 lg:grid-cols-2"
    >
      {notifications.map((item) => {
        const pending = item.status === "pending";
        const isSendProposal = item.command.startsWith("hermes todos send ");
        const busy = busyId === item.id;
        return (
          <article
            key={item.id}
            className="flex flex-col gap-3 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
          >
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone={item.kind === "approval" ? "accent" : "muted"}>
                {item.kind}
              </Pill>
              {!item.reversible ? <Pill tone="danger">irreversible</Pill> : null}
              {!pending ? <Pill tone="muted">{item.status}</Pill> : null}
              <span className="min-w-0 flex-1 truncate text-sm font-semibold">
                {item.title}
              </span>
            </div>
            {item.body ? (
              <p className="text-sm text-[var(--color-muted)]">{item.body}</p>
            ) : null}
            {item.command ? (
              <code className="block overflow-x-auto rounded-md bg-[var(--color-surface-2)] px-2 py-1 font-mono text-xs">
                {item.command}
              </code>
            ) : null}

            {pending && item.project ? (
              <ProjectApprovalActions
                item={item}
                busy={busy}
                onAnswer={onAnswer}
                onContinue={onContinue}
              />
            ) : pending ? (
              <div className="flex flex-wrap gap-2" data-appmcp-deny="consent">
                {item.kind === "approval" ? (
                  <>
                    <ActionButton
                      disabled={busy}
                      busyLabel="Approving…"
                      onAction={() => onAnswer(item, "approved")}
                      className="min-h-11 flex-1 rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
                    >
                      Approve
                    </ActionButton>
                    <ActionButton
                      disabled={busy}
                      busyLabel="Denying…"
                      onAction={() => onAnswer(item, "denied")}
                      className="min-h-11 flex-1 rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm text-[var(--color-danger)] disabled:opacity-50"
                    >
                      Deny
                    </ActionButton>
                  </>
                ) : (
                  <ActionButton
                    disabled={busy}
                    busyLabel="Saving…"
                    onAction={() => onAnswer(item, "acknowledged")}
                    className="min-h-11 flex-1 rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
                  >
                    Acknowledge
                  </ActionButton>
                )}
              </div>
            ) : null}

            {/* Send proposals take a third answer: not yes, not no — "change
                this and show me again". The text routes back to the work
                session as revision feedback. */}
            {pending && isSendProposal ? (
              <ProposalFeedback
                busy={busy}
                onSubmit={(text) => onAnswer(item, text)}
              />
            ) : null}

            {!pending ? (
              <p className="text-xs text-[var(--color-muted)]">
                {item.answer ? `Answered "${item.answer}"` : "Settled"}
                {item.answered_via ? ` via ${item.answered_via}` : ""}
                {item.answered_by ? ` by ${item.answered_by}` : ""}.
              </p>
            ) : null}
          </article>
        );
      })}
    </section>
  );
}

const PRIMARY_BTN =
  "inline-flex min-h-11 flex-1 items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50";
const SECONDARY_BTN =
  "inline-flex min-h-11 flex-1 items-center justify-center rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm disabled:opacity-50";

/**
 * A project run's approval is a pointer to the run, not a yes/no question:
 * Approve/Deny would only remove it from the list. A checkpoint offers the
 * run's own Continue; every kind opens what it is about, and Dismiss is the
 * way out of one that no longer matters.
 */
function ProjectApprovalActions({
  item,
  busy,
  onAnswer,
  onContinue,
}: {
  item: Notification;
  busy: boolean;
  onAnswer: ApprovalsListProps["onAnswer"];
  onContinue: ApprovalsListProps["onContinue"];
}) {
  const project = item.project!;
  const isCard = project.kind === "waiting_on_you" && Boolean(project.task_id);
  return (
    <div className="flex flex-wrap gap-2">
      {project.kind === "checkpoint" && onContinue ? (
        <ActionButton
          data-appmcp-deny="consent"
          data-appmcp-hint="Pass this project run's checkpoint so its next steps start"
          disabled={busy}
          busyLabel="Continuing…"
          onAction={() => onContinue(item)}
          className={PRIMARY_BTN}
        >
          Continue
        </ActionButton>
      ) : null}
      <a
        href={project.href}
        data-appmcp-hint={isCard ? "Open the project card this approval is about" : "Open the project run this approval is about"}
        className={project.kind === "checkpoint" && onContinue ? SECONDARY_BTN : PRIMARY_BTN}
      >
        {isCard ? "Open card" : "Open run"}
      </a>
      <ActionButton
        data-appmcp-deny="consent"
        data-appmcp-hint="Dismiss this project approval without changing the run"
        disabled={busy}
        busyLabel="Dismissing…"
        onAction={() => onAnswer(item, "dismissed")}
        className={SECONDARY_BTN}
      >
        Dismiss
      </ActionButton>
    </div>
  );
}

/**
 * Free-text reply on a send proposal. Submitting routes the text back as
 * revision feedback (backend re-works the draft and re-proposes); it is NOT
 * an approve/deny answer, so this can never send anything by itself.
 */
function ProposalFeedback({
  busy,
  onSubmit,
}: {
  busy: boolean;
  onSubmit: (text: string) => void;
}) {
  const [text, setText] = useState("");
  return (
    <div className="flex gap-2">
      <input
        type="text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Request changes — e.g. 'make the greeting warmer'"
        className="min-w-0 flex-1 rounded-xl border border-[var(--color-border)] bg-transparent px-3 py-2 text-sm"
      />
      <ActionButton
        disabled={busy || !text.trim()}
        busyLabel="Sending…"
        onAction={() => onSubmit(text.trim())}
        className="rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm text-[var(--color-muted)] transition hover:border-[var(--color-accent)] hover:text-[var(--color-accent)] disabled:opacity-50"
      >
        Revise
      </ActionButton>
    </div>
  );
}
