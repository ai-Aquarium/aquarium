"use client";

import Link from "next/link";
import { useState } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import { AppCard } from "@/components/tools/AppCard";
import { withTargetProfileQuery } from "@/lib/chat/profile";
import { post } from "@/lib/post";
import { usePopover } from "@/components/landing/topbar/usePopover";
import { useNeedsYouText } from "@/lib/landing/needsYouText";
import { SNOOZE_OPTIONS, snoozeUntil, type SnoozeOption } from "@/lib/suggested-tasks/channels";
import { useAction } from "@/lib/use-action";
import { Spinner } from "@/components/ui/Spinner";
import type { NeedsYouAction, NeedsYouEntry } from "@/types/landing";

import { AlertIcon, BellIcon, CheckIcon } from "@/components/ui/icons";
import { OwnerBadge, TeamBadge } from "@/components/access/ViewingChip";
import { CloneApprovalCard } from "./CloneApprovalCard";
import { CloneLinkDecisionCard } from "./CloneLinkDecisionCard";
import { SEVERITY_TONE } from "./tone";
import { sourceRoutingHref, WhyThisProfile } from "@/components/sources/WhyThisProfile";

export type PrimaryAction =
  | { kind: "one-tap"; action: NeedsYouAction & { endpoint: string } }
  | { kind: "link"; label: string; href: string };

export type ScheduleResumeOutcome =
  | {
      kind: "success";
      projectSlug: string;
      projectName: string;
      nextRunAt: number | null;
    }
  | {
      kind: "error";
      detail: string;
      retry: () => Promise<void>;
    };

/** Same-origin BFF paths only: an entry can never make the browser POST elsewhere. */
function isBffPath(endpoint: string | undefined): endpoint is string {
  return typeof endpoint === "string" && /^\/api\/[^/]/.test(endpoint) && !endpoint.includes("..");
}

function withEllipsis(label: string): string {
  return /(…|\.\.\.)$/.test(label) ? label : `${label}…`;
}

function isOneTapAllowed(entry: NeedsYouEntry): boolean {
  return entry.reversible === true || (entry.source === "schedule_resume" && entry.reversible !== false);
}

/**
 * The one button an entry gets. Only `reversible` entries with a BFF
 * endpoint are one-tap; anything else opens the item (an action that would
 * have posted reads "Approve…", the ellipsis meaning "more on the next page").
 */
export function primaryAction(entry: NeedsYouEntry): PrimaryAction {
  const actions = Array.isArray(entry.actions) ? entry.actions : [];
  const action = actions.find((a) => a.style === "primary") ?? actions[0];
  if (!action) return { kind: "link", label: "Open", href: entry.href };
  if (isOneTapAllowed(entry) && isBffPath(action.endpoint)) {
    return { kind: "one-tap", action: { ...action, endpoint: action.endpoint } };
  }
  if (action.href) return { kind: "link", label: action.label, href: action.href };
  return { kind: "link", label: withEllipsis(action.label), href: entry.href };
}

function formatPausedDate(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
  });
}

export const BUTTON =
  "inline-flex min-h-[34px] items-center justify-center gap-2 rounded-[var(--radius-lg)] px-3 py-2 text-[13px] font-medium leading-[18px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] disabled:cursor-default disabled:opacity-80";

/**
 * One row of the Needs-you panel (Figma `needs-you-item` 3:77): severity
 * icon, title, "source · age" line and the primary action.
 */
export function NeedsYouItem({
  entry,
  now,
  isNew = false,
  profile,
  onActed,
  onOpen,
  onScheduleResult,
}: {
  entry: NeedsYouEntry;
  now: number;
  isNew?: boolean;
  /** Target profile for notification/one-tap actions when viewing a specific agent. */
  profile?: string;
  /** Opens the item's Details view (the pill, the title and a "…" action). */
  onOpen?: (entry: NeedsYouEntry) => void;
  /** Called after a one-tap action succeeds, e.g. to re-read the list. */
  onActed?: (entry: NeedsYouEntry) => void;
  /** Called with success/error details when a `schedule_resume` Resume button completes. */
  onScheduleResult?: (outcome: ScheduleResumeOutcome) => void;
}) {
  const tone = SEVERITY_TONE[entry.severity] ?? SEVERITY_TONE.fyi;
  const Icon =
    entry.severity === "fyi" ? BellIcon : entry.severity === "review" ? CheckIcon : AlertIcon;
  const text = useNeedsYouText();
  const primary = primaryAction(entry);
  const secondaryScheduleActions =
    entry.source === "schedule_resume" && !entry.foreign
      ? (entry.actions ?? []).filter(
          (a) => !(primary.kind === "one-tap" && a.id === primary.action.id) && !(primary.kind === "link" && a.href === primary.href && a.label === primary.label),
        )
      : [];
  const scheduleContextLine =
    entry.source === "schedule_resume"
      ? [
          entry.context.paused_at != null
            ? `${text.t("detailsView.fields.pausedSince")} ${formatPausedDate(entry.context.paused_at)}`
            : null,
          entry.context.paused_reason?.trim() || null,
        ]
          .filter(Boolean)
          .join(" · ") || null
      : null;
  // A "…" action posts somewhere that needs a closer look first: open Details.
  const primaryOpens =
    !!onOpen && primary.kind === "link" && (entry.actions ?? []).some((a) => !a.href && isBffPath(a.endpoint));
  const severityLabel = text.severity(entry.severity);
  const projectName =
    entry.context?.project_name || entry.context?.project_slug || null;
  const sourceLabel = projectName
    ? text.t("sources.project", { name: projectName })
    : text.t.has(`sources.${entry.source}`)
      ? text.t(`sources.${entry.source}`)
      : null;
  const detail = text.detail(entry)?.trim() || null;
  // A detail that already names the project ("Website relaunch" under slug
  // "website-relaunch") repeats the label — drop it.
  const detailIsProject =
    !!projectName &&
    !!detail &&
    detail.toLowerCase() === projectName.toLowerCase().replace(/[-_]/g, " ");
  const source =
    entry.source === "schedule_resume"
      ? [
          sourceLabel,
          entry.context.paused_at != null
            ? `${text.t("detailsView.fields.pausedSince")} ${formatPausedDate(entry.context.paused_at)}`
            : null,
          entry.context.paused_reason?.trim() || null,
        ]
          .filter(Boolean)
          .join(" · ")
      : [
          sourceLabel,
          detailIsProject ? null : detail,
          text.age(entry.created_at, now),
        ]
          .filter(Boolean)
          .join(" · ");

  const isAppReview = entry.source === "app_review" && Boolean(entry.context.tool_name);
  const isCloneApproval =
    entry.source === "clone_approval" && Boolean(entry.context.clone_id);
  const isCloneLinkDecision =
    entry.source === "clone_link_decision" && Boolean(entry.context.clone_id);
  const appReviewSlug = entry.context.tool_name ?? "";
  const appReviewDisplayName =
    entry.context.display_name?.trim() ||
    text
      .title(entry)
      .replace(/^Review your new app\s+/i, "")
      .trim() ||
    appReviewSlug;

  return (
    <li
      data-component="NeedsYouItem"
      data-severity={entry.severity}
      data-source={entry.source}
      data-new={isNew || undefined}
      className={`flex gap-3 rounded-[var(--radius-lg)] border p-3 ${tone.card} ${
        isNew ? "ring-2 ring-[var(--color-accent)] ring-offset-1 ring-offset-[var(--color-bg)]" : ""
      }`}
    >
      <span className={`mt-px shrink-0 ${tone.icon}`} title={severityLabel}>
        <Icon size={18} />
        <span className="sr-only">{severityLabel}:</span>
      </span>
      <div className="flex min-w-0 flex-1 flex-col items-start gap-1">
        <div className="flex w-full min-w-0 items-start gap-2">
          {onOpen ? (
            <button
              type="button"
              data-testid="needs-you-title"
              onClick={() => onOpen(entry)}
              className="min-w-0 flex-1 text-left text-[13px] font-medium leading-[18px] text-[var(--color-fg)] [overflow-wrap:anywhere] hover:underline"
            >
              {text.title(entry)}
            </button>
          ) : (
            <Link
              href={entry.href}
              data-testid="needs-you-title"
              className="min-w-0 flex-1 text-[13px] font-medium leading-[18px] text-[var(--color-fg)] [overflow-wrap:anywhere] hover:underline"
            >
              {text.title(entry)}
            </Link>
          )}
          {entry.team ? <TeamBadge /> : null}
          {entry.foreign && entry.owner_user_id ? <OwnerBadge userId={entry.owner_user_id} /> : null}
          {isNew ? (
            <span className="shrink-0 rounded-full bg-[var(--color-accent)] px-1.5 text-[11px] font-semibold leading-[16px] text-[var(--color-accent-fg)]">
              {text.t("new")}
            </span>
          ) : null}
          {onOpen ? <DetailsPill label={text.t("detailsView.open")} onClick={() => onOpen(entry)} /> : null}
        </div>
        <p
          data-testid="needs-you-source"
          className="line-clamp-2 w-full text-[12px] font-medium leading-[16px] text-[var(--color-muted)] [overflow-wrap:anywhere]"
        >
          {source}
        </p>
        {scheduleContextLine && entry.source !== "schedule_resume" ? (
          <p
            data-testid="needs-you-schedule-context"
            className="line-clamp-2 w-full text-[12px] leading-[16px] text-[var(--color-warn-text)] [overflow-wrap:anywhere]"
          >
            {scheduleContextLine}
          </p>
        ) : null}
        <WhyThisProfile
          sourceId={entry.context.routing_source_id}
          batchId={entry.context.routing_batch_id}
          profile={entry.context.profile}
          align="end"
          recentRoutingHref={sourceRoutingHref}
        />
        {isCloneLinkDecision ? (
          <div className="w-full pt-1" data-testid="needs-you-clone-links">
            <CloneLinkDecisionCard
              data={{
                clone_id: entry.context.clone_id ?? "",
                site_host: entry.context.site_host ?? entry.title,
                links: entry.context.clone_links ?? [],
                sections: entry.context.clone_sections ?? [],
                project: entry.context.project_slug ?? null,
              }}
              canDecide={entry.context.viewer_can_approve === true && !entry.foreign}
              onResolved={() => onActed?.(entry)}
            />
          </div>
        ) : isCloneApproval ? (
          <div className="w-full pt-1" data-testid="needs-you-clone-approval">
            <CloneApprovalCard
              data={{
                clone_id: entry.context.clone_id ?? "",
                site_host: entry.context.site_host ?? entry.title,
                requester_name: entry.context.requester_name ?? "Member",
                requester_role: entry.context.requester_role ?? null,
                target_hosting: entry.context.target_hosting ?? "internal",
                permission_confirmed_at: entry.context.permission_confirmed_at ?? null,
                allowed_origins: entry.context.allowed_origins ?? [],
                retention_days: entry.context.retention_days ?? 7,
                project: entry.context.project_slug ?? null,
              }}
              canApprove={entry.context.viewer_can_approve === true && !entry.foreign}
              onResolved={() => onActed?.(entry)}
            />
          </div>
        ) : isAppReview ? (
          <div className="w-full pt-1" data-testid="needs-you-app-review">
            <AppCard
              item={{
                name: appReviewSlug,
                display_name: appReviewDisplayName,
                app_kind: entry.context.app_kind ?? "internal",
                preview_path:
                  entry.context.preview_path ??
                  `/apps-dev/${encodeURIComponent(appReviewSlug)}/`,
                live_path: entry.context.live_path ?? null,
                state: entry.context.app_state ?? "preview",
                preview_only: true,
                can_promote: !entry.foreign,
              }}
              variant="compact"
              skipRefresh
              onPromoted={() => onActed?.(entry)}
              extraActions={
                !entry.foreign && entry.notification_id ? (
                  <NotNowButton entry={entry} profile={profile} onActed={onActed} />
                ) : null
              }
            />
          </div>
        ) : (
        <div className="flex flex-wrap items-center gap-2 pt-1">
          {primaryOpens ? (
            <button
              type="button"
              data-action="needs-you-open-details"
              onClick={() => onOpen?.(entry)}
              className={`${BUTTON} ${tone.button}`}
            >
              {text.action(primary.label)}
            </button>
          ) : primary.kind === "one-tap" ? (
            <OneTapButton
              entry={entry}
              action={primary.action}
              profile={profile}
              className={`${BUTTON} ${tone.button}`}
              onActed={onActed}
              onScheduleResult={onScheduleResult}
            />
          ) : (
            <Link
              href={primary.href}
              data-action="needs-you-open"
              className={`${BUTTON} ${tone.button}`}
            >
              {text.action(primary.label)}
            </Link>
          )}
          {secondaryScheduleActions.map((a) =>
            !a.href && isBffPath(a.endpoint) ? (
              <OneTapButton
                key={a.id}
                entry={entry}
                action={{ ...a, endpoint: a.endpoint }}
                profile={profile}
                className={`${BUTTON} ${SECONDARY}`}
                onActed={onActed}
              />
            ) : a.href ? (
              <Link
                key={a.id}
                href={a.href}
                data-action={`needs-you-${a.id}`}
                data-appmcp-hint="Opens the linked run or project page"
                className={`${BUTTON} ${SECONDARY}`}
              >
                {text.action(a.label)}
              </Link>
            ) : null,
          )}
          {entry.notification_id && !entry.foreign ? (
            <NotificationActions entry={entry} profile={profile} onActed={onActed} />
          ) : null}
        </div>
        )}
      </div>
    </li>
  );
}

const SECONDARY =
  "border border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]";

/** "Not now" button for app_review Needs You items — dismisses or snoozes the review prompt. */
function NotNowButton({
  entry,
  profile,
  onActed,
}: {
  entry: NeedsYouEntry;
  profile?: string;
  onActed?: (entry: NeedsYouEntry) => void;
}) {
  const text = useNeedsYouText();
  const [error, setError] = useState<string | null>(null);
  const dismiss = (entry.actions ?? []).find(
    (a): a is NeedsYouAction & { endpoint: string } =>
      a.id === "dismiss" && isBffPath(a.endpoint),
  );
  const { run, pending } = useAction(async () => {
    setError(null);
    const target = dismiss
      ? {
          endpoint: profile ? withTargetProfileQuery(dismiss.endpoint, profile) : dismiss.endpoint,
          body: dismiss.body ?? { answer: "dismissed" },
        }
      : {
          endpoint: profile
            ? withTargetProfileQuery(
                `/api/comms/notifications/${encodeURIComponent(entry.notification_id!)}/snooze`,
                profile,
              )
            : `/api/comms/notifications/${encodeURIComponent(entry.notification_id!)}/snooze`,
          body: { until: snoozeUntil(24 * 60 * 60 * 1000).toISOString() },
        };
    const problem = await post(target.endpoint, target.body);
    if (problem) return setError(problem);
    onActed?.(entry);
  });

  return (
    <>
      <button
        type="button"
        data-action="needs-you-not-now"
        data-appmcp-hint="Dismiss this app review reminder for now"
        disabled={pending}
        onClick={() => void run()}
        className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 text-sm font-medium text-[var(--color-muted)] hover:bg-[var(--color-border)]/40 hover:text-[var(--color-fg)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] disabled:opacity-50"
      >
        {text.action("Not now")}
      </button>
      {error ? (
        <span role="alert" className="text-[12px] leading-[16px] text-[var(--color-danger)]">
          {error}
        </span>
      ) : null}
    </>
  );
}

/**
 * The snooze popover on a notification-backed item — "not now" on every
 * surface until the chosen stamp passes, then it comes back. Shared by the
 * card row and the Details view.
 */
export function SnoozeButton({
  entry,
  profile,
  pending = false,
  onSnoozed,
}: {
  entry: NeedsYouEntry;
  profile?: string;
  pending?: boolean;
  onSnoozed: () => void;
}) {
  const text = useNeedsYouText();
  const [error, setError] = useState<string | null>(null);
  const { open, setOpen, ref } = usePopover<HTMLDivElement>();
  const { run, pending: snoozing } = useAction(async (option: SnoozeOption) => {
    const base = `/api/comms/notifications/${encodeURIComponent(entry.notification_id!)}/snooze`;
    const problem = await post(
      profile ? withTargetProfileQuery(base, profile) : base,
      { until: snoozeUntil(option.ms).toISOString() },
    );
    if (problem) return setError(problem);
    onSnoozed();
  });
  return (
    <div ref={ref} className="relative" data-error={error ?? undefined}>
      <button
        type="button"
        data-action="needs-you-snooze"
        data-appmcp-hint="Snooze: opens a menu to hide this until 1 min / 1 day / 1 week from now; it comes back when the time is up"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={pending || snoozing}
        onClick={() => setOpen((v) => !v)}
        className={`${BUTTON} ${SECONDARY}`}
      >
        {text.action("Snooze")}
      </button>
      {open ? (
        <div
          role="menu"
          aria-label="Snooze for"
          className="absolute bottom-full left-0 z-[65] mb-1 w-28 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-bg)] p-1 shadow-xl"
        >
          {SNOOZE_OPTIONS.map((option) => (
            <button
              key={option.id}
              type="button"
              role="menuitem"
              data-snooze={option.id}
              data-appmcp-hint={`Hide this item until ${option.label} from now`}
              disabled={pending || snoozing}
              onClick={() => {
                setOpen(false);
                void run(option);
              }}
              className="block w-full rounded-[var(--radius-sm)] px-3 py-2 text-left text-sm hover:bg-[var(--color-surface-2)] disabled:opacity-50"
            >
              {option.label}
            </button>
          ))}
        </div>
      ) : null}
      {error ? (
        <span role="alert" className="absolute left-0 top-full mt-1 whitespace-nowrap text-[12px] leading-[16px] text-[var(--color-danger)]">
          {error}
        </span>
      ) : null}
    </div>
  );
}

/**
 * "Not now" / "no action" on a notification-backed card — the same Snooze +
 * Dismiss a suggested task offers. A `dismiss` action in the feed decides
 * whether the second button exists (verdict entries keep theirs instead).
 */
export function NotificationActions({
  entry,
  profile,
  onActed,
}: {
  entry: NeedsYouEntry;
  profile?: string;
  onActed?: (entry: NeedsYouEntry) => void;
}) {
  const text = useNeedsYouText();
  const [error, setError] = useState<string | null>(null);
  const dismiss = (entry.actions ?? []).find(
    (a): a is NeedsYouAction & { endpoint: string } =>
      a.id === "dismiss" && isBffPath(a.endpoint),
  );
  const { run, pending } = useAction(async () => {
    const endpoint = profile ? withTargetProfileQuery(dismiss!.endpoint, profile) : dismiss!.endpoint;
    const problem = await post(
      endpoint,
      dismiss!.body ?? { answer: "dismissed" },
    );
    if (problem) return setError(problem);
    onActed?.(entry);
  });
  return (
    <>
      {error ? (
        <span role="alert" className="text-[12px] leading-[16px] text-[var(--color-danger)]">
          {error}
        </span>
      ) : null}
      <SnoozeButton
        entry={entry}
        profile={profile}
        pending={pending}
        onSnoozed={() => onActed?.(entry)}
      />
      {dismiss ? (
        <button
          type="button"
          data-action="needs-you-dismiss"
          data-appmcp-hint="Dismiss: settles this item with no action taken; it leaves the Needs-you list"
          disabled={pending}
          onClick={() => void run()}
          className={`${BUTTON} ${SECONDARY}`}
        >
          {text.action("Dismiss")}
        </button>
      ) : null}
    </>
  );
}

/** The small "Details" pill at the top right of a Needs-you card. */
export function DetailsPill({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      data-action="needs-you-details"
      onClick={onClick}
      className="inline-flex min-h-[26px] shrink-0 items-center gap-1 rounded-full border border-[var(--color-border)] bg-[var(--color-surface)] px-2 text-[11px] font-medium leading-[16px] text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"
    >
      {label}
    </button>
  );
}

export function OneTapButton({
  entry,
  action,
  profile,
  className,
  onActed,
  onScheduleResult,
}: {
  entry: NeedsYouEntry;
  action: NeedsYouAction & { endpoint: string };
  profile?: string;
  className: string;
  onActed?: (entry: NeedsYouEntry) => void;
  onScheduleResult?: (outcome: ScheduleResumeOutcome) => void;
}) {
  // Click lock + Idempotency-Key come from the shared mutation hook. The list
  // re-reads itself instead of a full router refresh.
  const act = useProjectAction<unknown>();
  const text = useNeedsYouText();
  const [done, setDone] = useState(false);
  const isScheduleResume = entry.source === "schedule_resume" && action.id === "resume";

  const reportOutcome = (
    result: { ok: boolean; data: unknown; error: string | null } | null,
    retryFn: () => Promise<void>,
  ) => {
    if (!isScheduleResume || !onScheduleResult || !result) return;
    if (result.ok) {
      const nextRunAt =
        result.data &&
        typeof result.data === "object" &&
        "next_run_at" in result.data &&
        typeof (result.data as { next_run_at?: unknown }).next_run_at === "number"
          ? (result.data as { next_run_at: number }).next_run_at
          : null;
      onScheduleResult({
        kind: "success",
        projectSlug: entry.context.project_slug ?? "",
        projectName: entry.context.project_name || entry.context.project_slug || "",
        nextRunAt,
      });
    } else {
      onScheduleResult({
        kind: "error",
        detail: result.error ?? "Request failed",
        retry: retryFn,
      });
    }
  };

  const retry = async () => {
    const result = await act.retry();
    if (result?.ok) {
      setDone(true);
      onActed?.(entry);
    }
    reportOutcome(result, retry);
  };

  const fire = async () => {
    const endpoint = profile ? withTargetProfileQuery(action.endpoint, profile) : action.endpoint;
    const result = await act.run(endpoint, {
      method: action.method ?? "POST",
      body: action.body,
      skipRefresh: true,
    });
    if (result?.ok) {
      setDone(true);
      onActed?.(entry);
    }
    reportOutcome(result, retry);
  };

  if (act.error && !act.busy) {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" data-action="needs-you-retry" onClick={() => void retry()} className={className}>
          {text.t("tryAgain")}
        </button>
        <span role="alert" className="text-[12px] leading-[16px] text-[var(--color-danger)]">
          {act.error}
        </span>
      </div>
    );
  }

  const busy = act.busy;
  return (
    <button
      type="button"
      data-action="needs-you-one-tap"
      data-busy={busy ? "true" : "false"}
      aria-busy={busy}
      disabled={busy || done}
      onClick={() => void fire()}
      className={className}
    >
      {busy ? (
        <>
          <Spinner />
          <span>{text.t("working")}</span>
        </>
      ) : done ? (
        <>
          <CheckIcon size={16} />
          <span>{text.t("done")}</span>
        </>
      ) : (
        text.action(action.label)
      )}
    </button>
  );
}
