"use client";

import { useT } from "@/i18n/client";
import type { CloneLinkStatus, CloneReviewLink } from "@/types";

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

/** Every link of the original next to what it does in the clone. Rows stack on narrow screens. */
export function CloneLinksTable({ links, clicked }: { links: CloneReviewLink[]; clicked?: boolean }) {
  const t = useT("tools");
  const rows = [...links].sort((a, b) => Number(FAILED.has(b.status)) - Number(FAILED.has(a.status)));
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
      <table className="block w-full text-left text-xs text-[var(--color-fg)] md:table">
        <thead className="hidden text-[11px] text-[var(--color-muted)] md:table-header-group">
          <tr>
            {["label", "original", "clone", "status"].map((key) => (
              <th key={key} scope="col" className="px-2 py-1 font-medium">
                {t(`clone.review.links.${key}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="block md:table-row-group">
          {rows.map((link, idx) => (
            <tr
              key={`${link.screen}-${link.label}-${idx}`}
              data-status={link.status}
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
                  <span className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium ${TONE[link.status]}`}>
                    {link.approval?.action === "remove"
                      ? t("clone.review.links.removed")
                      : t(`clone.review.links.${link.status}`)}
                  </span>
                  {link.approval ? (
                    <span className="mt-1 block text-[11px] text-[var(--color-muted)] [overflow-wrap:anywhere]">
                      {t("clone.review.links.approvedBy", {
                        who: link.approval.approved_by,
                        reason: link.approval.reason,
                      })}
                    </span>
                  ) : link.status !== "matched" && link.detail ? (
                    <span className="mt-1 block text-[11px] text-[var(--color-muted)] [overflow-wrap:anywhere]">
                      {link.detail.replaceAll("`", "")}
                    </span>
                  ) : null}
                </>,
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {clicked === false ? (
        <p className="text-[11px] text-[var(--color-muted)]">{t("clone.review.links.notClicked")}</p>
      ) : null}
    </section>
  );
}
