"use client";

import { Fragment, useState } from "react";

import { dateTimeLabel } from "@/components/projects/format";
import { CloneLinkEditor } from "@/components/tools/CloneLinkEditor";
import { useT } from "@/i18n/client";
import { useHydrated } from "@/lib/use-hydrated";
import type { CloneLinkSaveResult, CloneLinkStatus, CloneReviewLink } from "@/types";

const TONE: Record<CloneLinkStatus, string> = {
  matched: "border-[var(--color-success)]/40 text-[var(--color-success)]",
  replaced: "border-[var(--color-accent)]/40 text-[var(--color-accent)]",
  missing: "border-[var(--color-danger)]/40 text-[var(--color-danger)]",
  dead: "border-[var(--color-danger)]/40 text-[var(--color-danger)]",
  no_effect: "border-[var(--color-danger)]/40 text-[var(--color-danger)]",
  unverified: "border-[var(--color-warn)]/40 text-[var(--color-warn-text)]",
  no_target: "border-[var(--color-border)] text-[var(--color-muted)]",
};

const FAILED = new Set<CloneLinkStatus>(["missing", "dead", "no_effect"]);

const NOTE = "mt-1 block text-[11px] text-[var(--color-muted)] [overflow-wrap:anywhere]";

const rowKey = (link: CloneReviewLink) => JSON.stringify([link.screen, link.label, link.original_target]);

/** The row with a decision saved on this page, until the page data catches up with it. */
function withSaved(link: CloneReviewLink, saved?: CloneLinkSaveResult): CloneReviewLink {
  const mine = saved?.link_overrides.find((o) => o.target === link.original_target);
  if (!mine || (link.decision?.approved_at ?? "") >= mine.approved_at) return link;
  const rebuild = mine.changed_at === mine.approved_at ? (saved?.rebuilding ? "queued" : "waiting") : link.rebuild;
  return { ...link, decision: mine, kept_by_default: false, rebuild };
}

/**
 * Every link of the original next to what it does in the clone. Rows stack on narrow screens.
 * With `cloneId` (owners and admins), each row can be changed.
 */
export function CloneLinksTable({
  links,
  clicked,
  cloneId,
  fetchImpl,
}: {
  links: CloneReviewLink[];
  clicked?: boolean;
  cloneId?: string | null;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("tools");
  const hydrated = useHydrated();
  const [open, setOpen] = useState<string | null>(null);
  const [saved, setSaved] = useState<Record<string, CloneLinkSaveResult>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const rows = links
    .map((link) => withSaved(link, saved[link.original_target]))
    .sort((a, b) => Number(FAILED.has(b.status)) - Number(FAILED.has(a.status)));
  const screensOf = (target: string) => [
    ...new Set(links.filter((l) => l.original_target === target).map((l) => l.screen)),
  ];
  const cell = (key: string, value: React.ReactNode) => (
    <td className="block min-w-0 py-0.5 align-top md:table-cell md:px-2 md:py-2">
      <span className="mr-1.5 text-[11px] text-[var(--color-muted)] md:hidden">{t(`clone.review.links.${key}`)}:</span>
      {value}
    </td>
  );
  const target = (value?: string | null) =>
    value ? (
      <code className="font-mono text-[11px] [overflow-wrap:anywhere]">{value}</code>
    ) : (
      <span className="text-[var(--color-muted)]">{t("clone.review.links.none")}</span>
    );

  return (
    <section
      data-component="CloneLinksTable"
      data-testid="clone-links"
      aria-label={t("clone.review.links.heading")}
      className="flex min-w-0 flex-col gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3"
    >
      <h4 className="text-xs font-semibold uppercase tracking-wider text-[var(--color-muted)]">
        {t("clone.review.links.heading")}
      </h4>
      {notice ? (
        <p
          role="status"
          className="rounded-xl border border-[var(--color-success)]/40 bg-[var(--color-success)]/15 px-3 py-2 text-xs font-medium text-[var(--color-success)]"
        >
          {notice}
        </p>
      ) : null}
      <table className="block w-full text-left text-xs text-[var(--color-fg)] md:table">
        <thead className="hidden text-[11px] text-[var(--color-muted)] md:table-header-group">
          <tr>
            {["label", "original", "clone", "status"].map((key) => (
              <th key={key} scope="col" className="px-2 py-1 font-medium">
                {t(`clone.review.links.${key}`)}
              </th>
            ))}
            {cloneId ? (
              <th scope="col" className="px-2 py-1">
                <span className="sr-only">{t("clone.review.links.change")}</span>
              </th>
            ) : null}
          </tr>
        </thead>
        <tbody className="block md:table-row-group">
          {rows.map((link, idx) => {
            const { decision } = link;
            const editing = open === rowKey(link);
            const decidedAt = decision?.approved_at ? Date.parse(decision.approved_at) / 1000 : NaN;
            return (
              <Fragment key={`${rowKey(link)}-${idx}`}>
                <tr
                  data-status={link.status}
                  data-rebuild={link.rebuild ?? undefined}
                  className="block border-t border-[var(--color-border)] py-2 md:table-row md:py-0"
                >
                  {cell(
                    "label",
                    <span className="[overflow-wrap:anywhere]">
                      <span className="font-medium">{link.label || t("clone.review.links.noLabel")}</span>{" "}
                      <span className="font-mono text-[11px] text-[var(--color-muted)]">({link.screen})</span>
                    </span>,
                  )}
                  {cell("original", target(link.original_target))}
                  {cell("clone", target(link.clone_target))}
                  {cell(
                    "status",
                    <>
                      <span
                        className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium ${TONE[link.rebuild ? "unverified" : link.status]}`}
                      >
                        {link.rebuild
                          ? t(`clone.review.links.rebuild.${link.rebuild}`)
                          : link.approval?.action === "remove"
                            ? t("clone.review.links.removed")
                            : t(`clone.review.links.${link.status}`)}
                      </span>
                      {link.kept_by_default ? (
                        <span className={NOTE}>{t("clone.review.links.keptByDefault")}</span>
                      ) : null}
                      {link.rebuild && decision ? (
                        <span className={NOTE}>
                          {t(`clone.review.links.willChange.${decision.action}`, { section: decision.replacement ?? "" })}
                        </span>
                      ) : null}
                      {decision ? (
                        <>
                          <span className={NOTE}>
                            {t("clone.review.links.decidedBy", { who: decision.approved_by })}
                            {Number.isNaN(decidedAt) || !hydrated ? null : (
                              <>
                                {" · "}
                                <time dateTime={decision.approved_at ?? undefined}>
                                  {dateTimeLabel(decidedAt)}
                                </time>
                              </>
                            )}
                          </span>
                          <span className={NOTE}>{t("clone.review.links.reason", { reason: decision.reason })}</span>
                        </>
                      ) : link.approval ? (
                        <span className={NOTE}>
                          {t("clone.review.links.approvedBy", {
                            who: link.approval.approved_by,
                            reason: link.approval.reason,
                          })}
                        </span>
                      ) : null}
                      {!link.rebuild && !link.approval && link.status !== "matched" && link.detail ? (
                        <span className={NOTE}>{link.detail.replaceAll("`", "")}</span>
                      ) : null}
                    </>,
                  )}
                  {cloneId ? (
                    <td className="block pt-2 align-top md:table-cell md:w-[104px] md:px-2 md:py-2 md:text-right">
                      <button
                        type="button"
                        aria-expanded={editing}
                        data-action="clone-link-change"
                        data-appmcp-hint={`Change what ${link.label || link.original_target} does in the clone`}
                        title={t("clone.review.links.changeHint")}
                        onClick={() => {
                          setNotice(null);
                          setOpen(editing ? null : rowKey(link));
                        }}
                        className={`inline-flex min-h-[44px] w-full items-center justify-center rounded-xl border bg-[var(--color-surface-2)] px-3.5 text-xs font-medium hover:bg-[var(--color-border)]/40 md:min-h-[32px] md:w-auto ${
                          editing
                            ? "border-[var(--color-accent)] text-[var(--color-accent)]"
                            : "border-[var(--color-border)] text-[var(--color-fg)]"
                        }`}
                      >
                        {t("clone.review.links.change")}
                      </button>
                    </td>
                  ) : null}
                </tr>
                {cloneId && editing ? (
                  <tr className="block md:table-row">
                    <td colSpan={5} className="block pb-2.5 pt-1 md:table-cell md:px-2 md:pb-3 md:pt-0">
                      <CloneLinkEditor
                        cloneId={cloneId}
                        link={link}
                        screens={screensOf(link.original_target)}
                        fetchImpl={fetchImpl}
                        onCancel={() => setOpen(null)}
                        onSaved={(result) => {
                          setSaved((prev) => ({ ...prev, [link.original_target]: result }));
                          const changed = result.link_overrides.some((o) => o.changed_at === o.approved_at);
                          setNotice(
                            t(
                              !changed
                                ? "clone.review.links.saved"
                                : result.rebuilding
                                  ? "clone.review.links.savedRebuilding"
                                  : "clone.review.links.savedWaiting",
                            ),
                          );
                          setOpen(null);
                        }}
                      />
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
      {clicked === false ? (
        <p className="text-[11px] text-[var(--color-muted)]">{t("clone.review.links.notClicked")}</p>
      ) : null}
    </section>
  );
}
