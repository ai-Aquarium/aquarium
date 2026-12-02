"use client";

import { Pill } from "@/components/ui/Pill";
import { useT } from "@/i18n/client";
import type { GoalAtlasMetric, GoalAtlasPayload } from "@/types";

import { metricTone, sidLabel, type AtlasSuggestion } from "./atlas-model";

/**
 * The Atlas hero strip: goal title + MEASURABLE pill + source chip, the
 * rolled-up score ring, and the metric rows with PRIMARY/state badges.
 * Suggested *input* rows (adopt_input / new_metric attaching to the focused
 * goal) render as the dashed ghost box on the metric strip.
 */

function ScoreRing({ score, label }: { score: number | null; label: string }) {
  const r = 24;
  const c = 2 * Math.PI * r;
  const pct = score === null ? 0 : Math.max(0, Math.min(100, score));
  return (
    <div data-component="AtlasScoreRing" className="flex flex-col items-center gap-1">
      <svg viewBox="0 0 60 60" className="h-16 w-16" role="img" aria-label={label}>
        <circle
          cx="30" cy="30" r={r} fill="none"
          stroke="var(--color-surface-2)" strokeWidth="6"
        />
        <circle
          cx="30" cy="30" r={r} fill="none"
          stroke="var(--color-accent)" strokeWidth="6" strokeLinecap="round"
          strokeDasharray={`${(pct / 100) * c} ${c}`}
          transform="rotate(-90 30 30)"
        />
        <text
          x="30" y="30" textAnchor="middle" dominantBaseline="central"
          fill="var(--color-fg)" fontSize="16" fontWeight="700"
        >
          {score === null ? "—" : Math.round(score)}
        </text>
      </svg>
      <span className="text-[11px] text-[var(--color-muted)]">{label}</span>
    </div>
  );
}

const DIRECTION_ARROW: Record<string, string> = {
  at_least: "↑",
  at_most: "↓",
};

function MetricRow({ metric }: { metric: GoalAtlasMetric }) {
  const t = useT("goalAtlas");
  const dir = DIRECTION_ARROW[metric.direction] ?? "";
  return (
    <li
      data-component="AtlasMetricRow"
      data-state={metric.state}
      className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2"
    >
      <span className="min-w-0 font-medium text-[var(--color-fg)] [overflow-wrap:anywhere]">
        {metric.name}
      </span>
      {metric.primary ? <Pill tone="accent">{t("hero.primary")}</Pill> : null}
      <span className="text-sm text-[var(--color-muted)]" aria-hidden>
        {dir}
      </span>
      <span className="text-sm text-[var(--color-fg)]">
        {metric.target === null
          ? t("hero.noTarget", { value: metric.value, unit: metric.unit })
          : t("hero.targetLine", {
              value: metric.value,
              target: metric.target,
              unit: metric.unit,
            })}
      </span>
      <Pill tone={metricTone(metric.state)}>{t(`hero.states.${metric.state}`)}</Pill>
    </li>
  );
}

export function AtlasHero({
  payload,
  suggestions,
}: {
  payload: GoalAtlasPayload;
  suggestions: AtlasSuggestion[];
}) {
  const t = useT("goalAtlas");
  const { goal } = payload;
  // The metric strip's ghost boxes: suggested inputs landing on this goal.
  const ghosts = suggestions.filter(
    (s) =>
      (s.type === "adopt_input" || s.type === "new_metric") &&
      (!s.attach_goal_id || s.attach_goal_id === goal.id),
  );
  return (
    <section
      data-component="AtlasHero"
      aria-label={goal.title}
      className="flex flex-col gap-4 rounded-[var(--radius-xl)] border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-2">
          <h1 className="text-xl font-semibold text-[var(--color-fg)] [overflow-wrap:anywhere]">
            {goal.title}
          </h1>
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone={goal.measurable ? "success" : "muted"}>
              {goal.measurable ? t("hero.measurable") : t("hero.qualitative")}
            </Pill>
            {goal.source ? (
              <Pill tone="muted">{t("hero.source", { source: goal.source })}</Pill>
            ) : null}
            {goal.level > 0 ? <Pill tone="muted">L{goal.level}</Pill> : null}
          </div>
        </div>
        <ScoreRing score={goal.score} label={t("hero.scoreLabel")} />
      </div>

      {payload.metrics.length > 0 || ghosts.length > 0 ? (
        <ul className="flex flex-col gap-2" aria-label={t("hero.metrics")}>
          {payload.metrics.map((metric) => (
            <MetricRow key={metric.name} metric={metric} />
          ))}
          {ghosts.map((s) => (
            <li
              key={s.sid}
              data-component="AtlasGhostMetric"
              className="flex items-center gap-2 rounded-[var(--radius-lg)] border border-dashed border-violet-400/60 px-3 py-2 text-sm text-violet-300"
            >
              <span className="rounded-full bg-violet-500/15 px-2 py-0.5 text-xs font-semibold">
                {sidLabel(s.sid)}
              </span>
              <span className="min-w-0 [overflow-wrap:anywhere]">
                {t("hero.ghostSuggested", { label: s.label })}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
