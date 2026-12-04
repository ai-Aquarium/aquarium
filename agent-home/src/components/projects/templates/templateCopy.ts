import type { ProjectTemplate } from "@/types";

/** What a project started from a template never gets (shown wherever one is made). */
export const NOT_COPIED =
  "Runs, cards, chat, deliveries, input files and project memory are not copied.";

export const inputClass =
  "w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm outline-none focus:border-[var(--color-accent)]";

export const primaryButton =
  "rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50";

export const secondaryButton =
  "rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm disabled:opacity-50";

/** "4 steps · 2 outputs · used 7 times". */
export function templateFacts(t: ProjectTemplate): string {
  const parts = [
    `${t.step_count} ${t.step_count === 1 ? "step" : "steps"}`,
    `${t.output_count} ${t.output_count === 1 ? "output" : "outputs"}`,
    t.used_count
      ? `used ${t.used_count} ${t.used_count === 1 ? "time" : "times"}`
      : "not used yet",
  ];
  return parts.join(" · ");
}

/** `{auction date}` → "Auction date". */
export function fieldLabel(field: string): string {
  const text = field.replace(/[_-]+/g, " ").trim();
  return text ? text[0].toUpperCase() + text.slice(1) : field;
}

/** Where a template opens: its page under Projects. */
export function templateHref(t: { slug: string }): string {
  return `/projects/templates/${encodeURIComponent(t.slug)}`;
}

export function startProjectHref(t: { slug: string }): string {
  return `/projects/new?template=${encodeURIComponent(t.slug)}`;
}
