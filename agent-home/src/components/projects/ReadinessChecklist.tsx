import type { ExtraFinding, ReadinessItem } from "@/components/projects/readiness";
import type { ProjectTab } from "@/components/projects/tabs/types";
import { AlertIcon } from "@/components/ui/icons";
import { Pill } from "@/components/ui/Pill";

/**
 * The header's answer to "why can't I run this?" — every precondition the
 * run gate checks, numbered in the order a person would clear them, each
 * with either a link to the tab that fixes it (switched in place via
 * `onNavigate` when given, else a plain `?tab=` link) or (for "status") a
 * one-click Activate button right here — no need to go find where that
 * button lives. Hidden once the project is runnable so a healthy project
 * keeps a quiet header.
 */
export function ReadinessChecklist({
  items,
  findings,
  onActivate,
  activating = false,
  onNavigate,
  onItem,
  flat = false,
}: {
  items: ReadinessItem[];
  findings: ExtraFinding[];
  /** Wired up for the "status" item so Activate is a click, not a hunt. */
  onActivate?: () => void;
  activating?: boolean;
  /** Switch tab in place instead of following the `?tab=` href. */
  onNavigate?: (tab: ProjectTab) => void;
  /** Open the item's tab and reveal its field (wins over `onNavigate`). */
  onItem?: (item: ReadinessItem) => void;
  /** True when the parent card draws the border and heading. */
  flat?: boolean;
}) {
  const missing = items.filter((item) => !item.ok);
  if (missing.length === 0 && findings.length === 0) return null;
  const stepFor = new Map(missing.map((item, i) => [item.key, i + 1]));
  const hasFindings = findings.length > 0;
  return (
    <div
      data-component="ReadinessChecklist"
      className={
        flat
          ? ""
          : `mt-3 rounded-xl border p-3 ${
              hasFindings
                ? "border-[var(--color-warn-text)]/50 bg-[var(--color-surface-2)]"
                : "border-dashed border-[var(--color-border)] bg-[var(--color-surface-2)]"
            }`
      }
    >
      {!flat && (missing.length > 0 || hasFindings) ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs font-medium uppercase tracking-wide text-[var(--color-muted)]">
            {missing.length > 0 ? "Before it can run — in order" : "Before it can run"}
          </p>
          {hasFindings ? (
            <Pill small tone="warning">
              {findings.length === 1 ? "1 health finding" : `${findings.length} health findings`}
            </Pill>
          ) : null}
        </div>
      ) : null}
      <ol className={`${flat ? "mt-1.5" : "mt-1.5"} flex flex-col gap-1.5`}>
        {items.map((item) => {
          return (
            <li key={item.key} className="flex items-start gap-2 text-sm">
              <span
                aria-hidden
                className={
                  item.ok
                    ? "text-emerald-400"
                    : "text-[var(--color-warn-text)] tabular-nums"
                }
              >
                {item.ok ? "✓" : `${stepFor.get(item.key) ?? 0}.`}
              </span>
              <span className="min-w-0 flex-1">
                <span className={item.ok ? "text-[var(--color-muted)]" : ""}>
                  {item.label}
                </span>
                {!item.ok ? (
                  <>
                    {" — "}
                    {item.key === "status" && onActivate ? (
                      <button
                        type="button"
                        onClick={onActivate}
                        disabled={activating}
                        className="text-[var(--color-accent)] underline-offset-2 hover:underline disabled:opacity-50"
                      >
                        {activating ? "Activating…" : "Activate now"}
                      </button>
                    ) : (
                      <a
                        href={item.anchor}
                        onClick={
                          onItem
                            ? (event) => {
                                event.preventDefault();
                                onItem(item);
                              }
                            : onNavigate && item.tab
                              ? (event) => {
                                  event.preventDefault();
                                  onNavigate(item.tab as ProjectTab);
                                }
                              : undefined
                        }
                        className="text-[var(--color-accent)] underline-offset-2 hover:underline"
                      >
                        {item.hint}
                      </a>
                    )}
                  </>
                ) : null}
              </span>
            </li>
          );
        })}
        {findings.map((finding) => {
          const isStalled = finding.severity === "stalled";
          return (
            <li
              key={finding.code}
              data-severity={finding.severity}
              data-finding-code={finding.code}
              className={`mt-1 flex flex-col gap-1.5 rounded-xl border p-2.5 text-sm ${
                isStalled
                  ? "border-[var(--color-danger)]/50 bg-[var(--color-danger)]/10"
                  : "border-[var(--color-warn-text)]/45 bg-[var(--color-attention-bg)]/45"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5">
                  <AlertIcon
                    size={14}
                    className={
                      isStalled ? "text-[var(--color-danger)]" : "text-[var(--color-warn-text)]"
                    }
                  />
                  <code
                    className={`rounded-md border px-1.5 py-0.5 font-mono text-[11px] font-medium ${
                      isStalled
                        ? "border-[var(--color-danger)]/40 text-[var(--color-danger)]"
                        : "border-[var(--color-warn-text)]/40 text-[var(--color-warn-text)]"
                    }`}
                  >
                    {finding.code}
                  </code>
                </span>
                {finding.anchor && finding.actionLabel ? (
                  <a
                    href={finding.anchor}
                    data-appmcp-hint={finding.actionLabel}
                    onClick={
                      onItem && finding.tab
                        ? (event) => {
                            event.preventDefault();
                            onItem({
                              key: "status",
                              label: finding.text,
                              ok: false,
                              hint: finding.actionLabel ?? "",
                              anchor: finding.anchor!,
                              tab: finding.tab,
                              target: finding.target,
                            });
                          }
                        : onNavigate && finding.tab
                          ? (event) => {
                              event.preventDefault();
                              onNavigate(finding.tab!);
                            }
                          : undefined
                    }
                    className="text-xs font-medium text-[var(--color-accent)] underline-offset-2 hover:underline"
                  >
                    {finding.actionLabel}
                  </a>
                ) : null}
              </div>
              <p className="text-xs leading-relaxed text-[var(--color-fg)]">{finding.text}</p>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
