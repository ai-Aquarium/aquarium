import type { RunChipTone } from "@/components/projects/live/runLabels";

const TONE: Record<RunChipTone, string> = {
  live: "bg-emerald-600 text-white",
  attention: "bg-amber-400 text-black",
  danger: "bg-red-600 text-white",
  muted: "bg-[var(--color-surface-2)] text-[var(--color-fg)]",
};

/** The big "RUN 12" pill that says which run a line is about. */
export function RunBadge({
  runNo,
  tone,
  size = "lg",
}: {
  runNo: number;
  tone: RunChipTone;
  size?: "lg" | "sm";
}) {
  return (
    <span
      data-component="RunBadge"
      data-run={runNo}
      data-tone={tone}
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg font-extrabold uppercase tracking-wide tabular-nums ${TONE[tone]} ${
        size === "lg" ? "px-2.5 py-1 text-base" : "px-1.5 py-0.5 text-[11px]"
      }`}
    >
      {tone === "live" ? (
        <span aria-hidden className="relative flex h-2 w-2">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-white opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-white" />
        </span>
      ) : null}
      Run {runNo}
    </span>
  );
}
