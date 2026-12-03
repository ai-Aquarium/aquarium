"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { AdvancedSwitch, useAdvanced } from "@/components/system/Advanced";
import { ActionButton } from "@/components/ui/ActionButton";
import { BusyRegion } from "@/components/ui/BusyRegion";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Pill } from "@/components/ui/Pill";
import { Spinner } from "@/components/ui/Spinner";
import { useConfirm } from "@/components/ui/useConfirm";
import { useT } from "@/i18n";
import type {
  GoalMeasurementMetric,
  GoalMeasurementsResponse,
  GoalMeasurementsSuggest,
  GoalMetricInput,
  GoalSummary,
} from "@/types";

const FIELD_CLASS =
  "w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1.5 text-sm text-[var(--color-fg)] disabled:opacity-60";

const CARD_CLASS =
  "rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3";

/**
 * The measurements card under Settings → Entity goal — how a goal is scored.
 *
 * Two kinds of scoring policy live here (both are §8.1 human acts upstream):
 *
 * * **Metrics** — the FG-04 `goal_metrics` rows: what is measured, its
 *   target/current/unit/direction/cadence, and the ★ primary designation the
 *   score compares by. Edits commit on blur (PATCH); `source_query` is the
 *   agent's refresh source, so it sits behind Advanced.
 * * **Weights** — how children roll up (`child_weights`) and how metrics
 *   blend (`weights`), both stored inside the goal's evaluation method. The
 *   invariant the editor holds: a weight group saves only when it sums to
 *   100% — the live badge is the same check the server normalises to.
 *
 * The goal list arrives server-rendered (the comms goals read — the only
 * list of everything the caller may see); the per-goal payload then fetches
 * through the BFF as the picker moves.
 */
export function GoalMeasurementsSection({
  goals,
  defaultGoalId,
  userId,
  isOwner,
  isViewer,
}: {
  /** Every goal the caller may read, for the picker (flat — ordered here). */
  goals: GoalSummary[];
  /** The entity goal — the picker's default selection. */
  defaultGoalId: string | null;
  userId: string;
  isOwner: boolean;
  /** Viewers may never write (upstream 403); the card still renders. */
  isViewer: boolean;
}) {
  const t = useT("goalMeasurements");
  const tCommon = useT("common");
  const { ask, dialog } = useConfirm();
  const [advanced, setAdvanced] = useAdvanced("goalMeasurements");

  const ordered = useMemo(() => treeOrder(goals), [goals]);
  const byId = useMemo(() => new Map(goals.map((g) => [g.id, g])), [goals]);
  const [selectedId, setSelectedId] = useState(
    () =>
      (defaultGoalId && byId.has(defaultGoalId)
        ? defaultGoalId
        : ordered[0]?.goal.id) ?? "",
  );
  const selected = byId.get(selectedId) ?? null;
  const canWrite =
    selected !== null &&
    !isViewer &&
    (isOwner || selected.owner_user_id === userId);

  const [data, setData] = useState<GoalMeasurementsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, MetricDraft>>({});
  const [childWeights, setChildWeights] = useState<Record<string, string>>({});
  const [metricWeights, setMetricWeights] = useState<Record<string, string>>({});
  const [pendingMetrics, setPendingMetrics] = useState<ReadonlySet<string>>(
    new Set(),
  );
  const [weightsSaving, setWeightsSaving] = useState<
    "weights" | "child_weights" | null
  >(null);
  /** Which weight group last saved — the confirmation is per-card. */
  const [weightsSaved, setWeightsSaved] = useState<
    "weights" | "child_weights" | null
  >(null);
  const [adding, setAdding] = useState(false);
  const [newMetric, setNewMetric] = useState({
    name: "",
    target: "",
    unit: "",
    cadence: "",
    direction: "at_least",
  });

  const load = useCallback(
    async (goalId: string) => {
      if (!goalId) {
        setData(null);
        setLoading(false);
        return;
      }
      setLoading(true);
      setError(null);
      setFieldError(null);
      try {
        const res = await fetch(
          `/api/goals/${encodeURIComponent(goalId)}/measurements`,
          { cache: "no-store" },
        );
        if (!res.ok) throw new Error(await detailOf(res));
        const payload = (await res.json()) as GoalMeasurementsResponse;
        setData(payload);
        setDrafts(
          Object.fromEntries(payload.metrics.map((m) => [m.name, draftOf(m)])),
        );
        setChildWeights(
          Object.fromEntries(
            payload.children.map((c) => [
              c.id,
              c.weight == null ? "" : String(c.weight),
            ]),
          ),
        );
        setMetricWeights(
          Object.fromEntries(
            payload.metrics.map((m) => [
              m.name,
              payload.method.weights[m.name] == null
                ? ""
                : String(payload.method.weights[m.name]),
            ]),
          ),
        );
        setAdding(false);
        setWeightsSaved(null);
      } catch (err) {
        setData(null);
        setError(err instanceof Error ? err.message : t("loadError"));
      } finally {
        setLoading(false);
      }
    },
    [t],
  );

  useEffect(() => {
    // Deferred like TagsSection's load: a synchronous setState in the effect
    // body cascades renders (react-hooks/set-state-in-effect).
    const timer = setTimeout(() => void load(selectedId), 0);
    return () => clearTimeout(timer);
  }, [selectedId, load]);

  /** A changed field commits on blur — one PATCH carrying only that field. */
  async function patchMetric(name: string, patch: GoalMetricInput) {
    if (!selectedId) return;
    setPendingMetrics((prev) => new Set(prev).add(name));
    setFieldError(null);
    try {
      const res = await fetch(
        `/api/goals/${encodeURIComponent(selectedId)}/metrics/${encodeURIComponent(name)}`,
        {
          method: "PATCH",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(patch),
        },
      );
      if (!res.ok) throw new Error(await detailOf(res));
      const body = (await res.json()) as { metric: GoalMeasurementMetric };
      setData((prev) =>
        prev
          ? {
              ...prev,
              metrics: prev.metrics.map((m) =>
                m.name === name ? body.metric : m,
              ),
            }
          : prev,
      );
      setDrafts((prev) => ({ ...prev, [name]: draftOf(body.metric) }));
    } catch (err) {
      setFieldError(err instanceof Error ? err.message : t("loadError"));
    } finally {
      setPendingMetrics((prev) => {
        const next = new Set(prev);
        next.delete(name);
        return next;
      });
    }
  }

  function commitField(
    m: GoalMeasurementMetric,
    field: keyof MetricDraft,
    value?: string,
  ) {
    const draft = drafts[m.name];
    if (!draft || !canWrite) return;
    // `value` lets a <select> commit the choice it just made — its draft
    // update is still queued in React when onChange fires.
    const raw = value ?? draft[field];
    if (field === "current") {
      // A blank current is *not* a zero — it restores the stored value.
      if (raw.trim() === "") {
        setDrafts((prev) => ({
          ...prev,
          [m.name]: { ...draft, current: m.current == null ? "" : String(m.current) },
        }));
        return;
      }
      const n = numberOrNull(raw);
      if (n === undefined) {
        setFieldError(t("metrics.numericField", { field: t("metrics.current") }));
        return;
      }
      if (n === m.current) return;
      void patchMetric(m.name, { current: n });
    } else if (field === "target") {
      const n = numberOrNull(raw);
      if (n === undefined) {
        setFieldError(t("metrics.numericField", { field: t("metrics.target") }));
        return;
      }
      if (n === m.target) return;
      // `target: null` is the documented "clear" the PATCH understands.
      void patchMetric(m.name, { target: n });
    } else if (field === "direction") {
      if (raw === m.direction) return;
      void patchMetric(m.name, { direction: raw });
    } else {
      const stored = m[field] ?? "";
      if (raw.trim() === stored) {
        if (raw !== stored) {
          setDrafts((prev) => ({ ...prev, [m.name]: { ...draft, [field]: stored } }));
        }
        return;
      }
      void patchMetric(m.name, { [field]: raw.trim() });
    }
  }

  async function addMetric() {
    const name = newMetric.name.trim();
    if (!name || !selectedId || !canWrite) return;
    const target = numberOrNull(newMetric.target);
    if (target === undefined) {
      setFieldError(t("metrics.numericField", { field: t("metrics.target") }));
      return;
    }
    const input: GoalMetricInput & { name: string } = {
      name,
      direction: newMetric.direction || "at_least",
    };
    if (target != null) input.target = target;
    if (newMetric.unit.trim()) input.unit = newMetric.unit.trim();
    if (newMetric.cadence.trim()) input.cadence = newMetric.cadence.trim();
    setPendingMetrics((prev) => new Set(prev).add("__new__"));
    setFieldError(null);
    try {
      const res = await fetch(
        `/api/goals/${encodeURIComponent(selectedId)}/metrics`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(input),
        },
      );
      if (!res.ok) throw new Error(await detailOf(res));
      const body = (await res.json()) as { metric: GoalMeasurementMetric };
      setData((prev) =>
        prev
          ? {
              ...prev,
              metrics: prev.metrics.some((m) => m.name === body.metric.name)
                ? prev.metrics.map((m) =>
                    m.name === body.metric.name ? body.metric : m,
                  )
                : [...prev.metrics, body.metric],
            }
          : prev,
      );
      setDrafts((prev) => ({ ...prev, [body.metric.name]: draftOf(body.metric) }));
      setMetricWeights((prev) => ({ ...prev, [body.metric.name]: prev[body.metric.name] ?? "" }));
      setNewMetric({ name: "", target: "", unit: "", cadence: "", direction: "at_least" });
      setAdding(false);
    } catch (err) {
      setFieldError(err instanceof Error ? err.message : t("loadError"));
    } finally {
      setPendingMetrics((prev) => {
        const next = new Set(prev);
        next.delete("__new__");
        return next;
      });
    }
  }

  async function deleteMetric(m: GoalMeasurementMetric) {
    if (!canWrite || !selectedId) return;
    const ok = await ask({
      title: t("metrics.deleteTitle", { name: m.name }),
      body: t("metrics.deleteBody"),
      confirmLabel: t("metrics.deleteConfirm"),
      tone: "danger",
    });
    if (!ok) return;
    setPendingMetrics((prev) => new Set(prev).add(m.name));
    setFieldError(null);
    try {
      const res = await fetch(
        `/api/goals/${encodeURIComponent(selectedId)}/metrics/${encodeURIComponent(m.name)}`,
        { method: "DELETE" },
      );
      if (!res.ok) throw new Error(await detailOf(res));
      setData((prev) =>
        prev
          ? { ...prev, metrics: prev.metrics.filter((x) => x.name !== m.name) }
          : prev,
      );
      setDrafts((prev) => {
        const next = { ...prev };
        delete next[m.name];
        return next;
      });
      setMetricWeights((prev) => {
        const next = { ...prev };
        delete next[m.name];
        return next;
      });
    } catch (err) {
      setFieldError(err instanceof Error ? err.message : t("loadError"));
    } finally {
      setPendingMetrics((prev) => {
        const next = new Set(prev);
        next.delete(m.name);
        return next;
      });
    }
  }

  async function makePrimary(m: GoalMeasurementMetric) {
    if (!canWrite || !selectedId || m.primary) return;
    setPendingMetrics((prev) => new Set(prev).add(m.name));
    setFieldError(null);
    try {
      const res = await fetch(
        `/api/goals/${encodeURIComponent(selectedId)}/metrics/${encodeURIComponent(m.name)}/primary`,
        { method: "POST" },
      );
      if (!res.ok) throw new Error(await detailOf(res));
      setData((prev) =>
        prev
          ? {
              ...prev,
              metrics: prev.metrics.map((x) => ({
                ...x,
                primary: x.name === m.name,
              })),
            }
          : prev,
      );
    } catch (err) {
      setFieldError(err instanceof Error ? err.message : t("loadError"));
    } finally {
      setPendingMetrics((prev) => {
        const next = new Set(prev);
        next.delete(m.name);
        return next;
      });
    }
  }

  async function suggest(which: "weights" | "child_weights") {
    if (!canWrite || !selectedId) return;
    setFieldError(null);
    try {
      const res = await fetch(
        `/api/goals/${encodeURIComponent(selectedId)}/measurements/suggest`,
        { cache: "no-store" },
      );
      if (!res.ok) throw new Error(await detailOf(res));
      const body = (await res.json()) as GoalMeasurementsSuggest;
      if (which === "weights") {
        setMetricWeights((prev) =>
          Object.fromEntries(
            Object.keys(prev).map((name) => [
              name,
              body.weights[name] == null ? "" : String(body.weights[name]),
            ]),
          ),
        );
      } else {
        setChildWeights((prev) =>
          Object.fromEntries(
            Object.keys(prev).map((id) => [
              id,
              body.child_weights[id] == null ? "" : String(body.child_weights[id]),
            ]),
          ),
        );
      }
      setWeightsSaved(null);
    } catch (err) {
      setFieldError(err instanceof Error ? err.message : t("loadError"));
    }
  }

  async function saveWeights(which: "weights" | "child_weights") {
    if (!canWrite || !selectedId) return;
    const map = which === "weights" ? metricWeights : childWeights;
    const payload: Record<string, number> = {};
    for (const [key, raw] of Object.entries(map)) {
      const n = Number(raw);
      if (raw.trim() !== "" && Number.isFinite(n)) payload[key] = n;
    }
    setWeightsSaving(which);
    setFieldError(null);
    try {
      const res = await fetch(
        `/api/goals/${encodeURIComponent(selectedId)}/measurements`,
        {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ [which]: payload }),
        },
      );
      if (!res.ok) throw new Error(await detailOf(res));
      // Reload: stored child weights change each row's weight_source tag, and
      // the server normalises the maps — both are cheaper to re-read than to
      // mirror client-side.
      await load(selectedId);
      setWeightsSaved(which);
    } catch (err) {
      setFieldError(err instanceof Error ? err.message : t("loadError"));
    } finally {
      setWeightsSaving(null);
    }
  }

  return (
    <section
      data-component="GoalMeasurementsSection"
      data-section="goal-measurements"
    >
      {dialog}
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold">{t("title")}</h2>
        <AdvancedSwitch on={advanced} onChange={setAdvanced} />
      </div>
      <p className="mb-3 text-xs text-[var(--color-muted)]">{t("hint")}</p>

      {ordered.length === 0 ? (
        <p className="text-xs text-[var(--color-muted)]">{t("noGoals")}</p>
      ) : (
        <div className="flex flex-col gap-3">
          <label className="flex items-center gap-2 text-xs text-[var(--color-muted)]">
            <span className="shrink-0">{t("goalLabel")}</span>
            <select
              value={selectedId}
              onChange={(e) => setSelectedId(e.target.value)}
              aria-label={t("goalHint")}
              data-appmcp-hint={t("goalHint")}
              className={`${FIELD_CLASS} max-w-full`}
            >
              {ordered.map(({ goal, depth }) => (
                <option key={goal.id} value={goal.id}>
                  {" ".repeat(depth)}
                  {goal.title}
                </option>
              ))}
            </select>
          </label>

          {selected && !canWrite ? (
            <p className="text-xs text-[var(--color-muted)]">
              {t("readOnly")}
            </p>
          ) : null}

          <BusyRegion busy={loading} label={t("loading")}>
            {error ? (
              <InlineAlert
                tone="danger"
                action={
                  <button
                    type="button"
                    onClick={() => void load(selectedId)}
                    data-appmcp-hint={t("retry")}
                    className="shrink-0 rounded-lg border border-[var(--color-border)] px-2 py-1 text-xs"
                  >
                    {t("retry")}
                  </button>
                }
              >
                {error}
              </InlineAlert>
            ) : null}
            {!error && data ? (
              <div className="flex flex-col gap-3">
                {fieldError ? (
                  <InlineAlert tone="danger">{fieldError}</InlineAlert>
                ) : null}
                <MetricsCard
                  t={t}
                  tCommon={tCommon}
                  canWrite={canWrite}
                  advanced={advanced}
                  metrics={data.metrics}
                  drafts={drafts}
                  pendingMetrics={pendingMetrics}
                  adding={adding}
                  newMetric={newMetric}
                  onDraft={(name, field, value) =>
                    setDrafts((prev) =>
                      prev[name]
                        ? { ...prev, [name]: { ...prev[name], [field]: value } }
                        : prev,
                    )
                  }
                  onCommit={commitField}
                  onPrimary={(m) => void makePrimary(m)}
                  onDelete={(m) => void deleteMetric(m)}
                  onAddToggle={(next) => setAdding(next)}
                  onNewMetric={(patch) =>
                    setNewMetric((prev) => ({ ...prev, ...patch }))
                  }
                  onAdd={() => void addMetric()}
                />
                {data.metrics.length >= 2 ? (
                  <WeightsCard
                    title={t("metricWeights.title")}
                    hint={t("metricWeights.hint")}
                    sumLabel={t("weights.sum", {
                      sum: round1(sumOf(metricWeights)),
                    })}
                    sumOk={SUM_OK(sumOf(metricWeights))}
                    rows={data.metrics.map((m) => ({
                      key: m.name,
                      label: m.name,
                    }))}
                    values={metricWeights}
                    canWrite={canWrite}
                    saving={weightsSaving === "weights"}
                    saved={weightsSaved === "weights"}
                    t={t}
                    onChange={(key, v) => {
                      setWeightsSaved(null);
                      setMetricWeights((prev) => ({ ...prev, [key]: v }));
                    }}
                    onSuggest={() => void suggest("weights")}
                    onSave={() => void saveWeights("weights")}
                  />
                ) : null}
                {data.children.length > 0 ? (
                  <WeightsCard
                    title={t("children.title")}
                    hint={t("children.hint")}
                    sumLabel={t("weights.sum", {
                      sum: round1(sumOf(childWeights)),
                    })}
                    sumOk={SUM_OK(sumOf(childWeights))}
                    rows={data.children.map((c) => ({
                      key: c.id,
                      label: c.title,
                      badge:
                        c.score == null ? (
                          <Pill tone="muted">{t("children.noScore")}</Pill>
                        ) : (
                          <Pill tone="accent">
                            {t("children.score", { score: c.score })}
                          </Pill>
                        ),
                      auto: c.weight_source === "priority",
                    }))}
                    values={childWeights}
                    canWrite={canWrite}
                    saving={weightsSaving === "child_weights"}
                    saved={weightsSaved === "child_weights"}
                    t={t}
                    onChange={(key, v) => {
                      setWeightsSaved(null);
                      setChildWeights((prev) => ({ ...prev, [key]: v }));
                    }}
                    onSuggest={() => void suggest("child_weights")}
                    onSave={() => void saveWeights("child_weights")}
                  />
                ) : null}
              </div>
            ) : null}
            {!error && !data && loading ? (
              <p className="flex items-center gap-2 text-xs text-[var(--color-muted)]">
                <Spinner />
                {t("loading")}
              </p>
            ) : null}
          </BusyRegion>
        </div>
      )}
    </section>
  );
}

/* ── helpers ────────────────────────────────────────────────────────── */

/** One editable copy of a metric row (strings — the server parses on save). */
type MetricDraft = {
  current: string;
  target: string;
  unit: string;
  cadence: string;
  direction: string;
  source_query: string;
};

function draftOf(m: GoalMeasurementMetric): MetricDraft {
  return {
    current: m.current == null ? "" : String(m.current),
    target: m.target == null ? "" : String(m.target),
    unit: m.unit ?? "",
    cadence: m.cadence ?? "",
    direction: m.direction || "at_least",
    source_query: m.source_query ?? "",
  };
}

/** Flatten the goal tree depth-first so the picker reads as a hierarchy. */
function treeOrder(goals: GoalSummary[]): { goal: GoalSummary; depth: number }[] {
  const byParent = new Map<string | null, GoalSummary[]>();
  const ids = new Set(goals.map((g) => g.id));
  for (const g of goals) {
    const parent =
      g.parent_goal_id && ids.has(g.parent_goal_id) ? g.parent_goal_id : null;
    byParent.set(parent, [...(byParent.get(parent) ?? []), g]);
  }
  const out: { goal: GoalSummary; depth: number }[] = [];
  const visit = (parent: string | null, depth: number, seen: Set<string>) => {
    for (const g of byParent.get(parent) ?? []) {
      if (seen.has(g.id)) continue; // a cycle is a data bug, not a crash
      seen.add(g.id);
      out.push({ goal: g, depth });
      visit(g.id, depth + 1, seen);
    }
  };
  visit(null, 0, new Set());
  // A goal whose parent chain loops never emitted — still pickable.
  const emitted = new Set(out.map((r) => r.goal.id));
  for (const g of goals) {
    if (!emitted.has(g.id)) out.push({ goal: g, depth: 0 });
  }
  return out;
}

async function detailOf(res: Response): Promise<string> {
  try {
    const body = await res.json();
    return body.detail ?? body.error ?? `HTTP ${res.status}`;
  } catch {
    return `HTTP ${res.status}`;
  }
}

/** `""` → null (clear), a non-number → undefined (reject), else the number. */
function numberOrNull(raw: string): number | null | undefined {
  const text = raw.trim();
  if (text === "") return null;
  const n = Number(text);
  return Number.isFinite(n) ? n : undefined;
}

function sumOf(values: Record<string, string>): number {
  return Object.values(values).reduce(
    (acc, raw) => (raw.trim() === "" ? acc : acc + (Number(raw) || 0)),
    0,
  );
}

/** Sibling weights must land on 100 — a tenth of a point of float dust is ok. */
function SUM_OK(sum: number): boolean {
  return Math.abs(sum - 100) < 0.05;
}

function round1(n: number): string {
  return String(Math.round(n * 10) / 10);
}

/* ── Metrics card ───────────────────────────────────────────────────── */

type Translator = ReturnType<typeof useT>;

function MetricsCard({
  t,
  tCommon,
  canWrite,
  advanced,
  metrics,
  drafts,
  pendingMetrics,
  adding,
  newMetric,
  onDraft,
  onCommit,
  onPrimary,
  onDelete,
  onAddToggle,
  onNewMetric,
  onAdd,
}: {
  t: Translator;
  tCommon: Translator;
  canWrite: boolean;
  advanced: boolean;
  metrics: GoalMeasurementMetric[];
  drafts: Record<string, MetricDraft>;
  pendingMetrics: ReadonlySet<string>;
  adding: boolean;
  newMetric: {
    name: string;
    target: string;
    unit: string;
    cadence: string;
    direction: string;
  };
  onDraft: (name: string, field: keyof MetricDraft, value: string) => void;
  onCommit: (
    m: GoalMeasurementMetric,
    field: keyof MetricDraft,
    value?: string,
  ) => void;
  onPrimary: (m: GoalMeasurementMetric) => void;
  onDelete: (m: GoalMeasurementMetric) => void;
  onAddToggle: (next: boolean) => void;
  onNewMetric: (patch: Partial<typeof newMetric>) => void;
  onAdd: () => void;
}) {
  return (
    <div className={CARD_CLASS} data-component="GoalMetricsCard">
      <h3 className="text-sm font-semibold">{t("metrics.title")}</h3>
      <p className="mb-2 text-xs text-[var(--color-muted)]">
        {t("metrics.hint")}
      </p>
      {metrics.length === 0 ? (
        <p className="text-xs text-[var(--color-muted)]">
          {t("metrics.empty")}
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {metrics.map((m) => {
            const draft = drafts[m.name] ?? draftOf(m);
            const pending = pendingMetrics.has(m.name);
            const disabled = !canWrite || pending;
            return (
              <li
                key={m.name}
                data-metric={m.name}
                className="rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] p-2.5"
              >
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    aria-pressed={m.primary}
                    aria-label={
                      m.primary
                        ? t("metrics.isPrimary", { name: m.name })
                        : t("metrics.makePrimary", { name: m.name })
                    }
                    disabled={disabled || m.primary}
                    onClick={() => onPrimary(m)}
                    data-appmcp-hint={
                      m.primary
                        ? t("metrics.isPrimary", { name: m.name })
                        : t("metrics.makePrimary", { name: m.name })
                    }
                    className="shrink-0 text-base leading-none text-[var(--color-warn)] disabled:opacity-70"
                  >
                    {m.primary ? "★" : "☆"}
                  </button>
                  <span className="min-w-0 flex-1 truncate text-sm font-medium">
                    {m.name}
                  </span>
                  {pending ? <Spinner /> : null}
                  {canWrite ? (
                    <button
                      type="button"
                      disabled={pending}
                      onClick={() => onDelete(m)}
                      aria-label={t("metrics.deleteHint", { name: m.name })}
                      data-appmcp-hint={t("metrics.deleteHint", { name: m.name })}
                      className="shrink-0 rounded-md px-1.5 text-sm text-[var(--color-muted)] hover:text-[var(--color-danger)] disabled:opacity-50"
                    >
                      ×
                    </button>
                  ) : null}
                </div>
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                  <MetricField
                    label={t("metrics.current")}
                    hint={t("metrics.currentFor", { name: m.name })}
                    value={draft.current}
                    disabled={disabled}
                    numeric
                    onChange={(v) => onDraft(m.name, "current", v)}
                    onBlur={() => onCommit(m, "current")}
                  />
                  <MetricField
                    label={t("metrics.target")}
                    hint={t("metrics.targetFor", { name: m.name })}
                    value={draft.target}
                    disabled={disabled}
                    numeric
                    onChange={(v) => onDraft(m.name, "target", v)}
                    onBlur={() => onCommit(m, "target")}
                  />
                  <MetricField
                    label={t("metrics.unit")}
                    hint={t("metrics.unitFor", { name: m.name })}
                    value={draft.unit}
                    disabled={disabled}
                    onChange={(v) => onDraft(m.name, "unit", v)}
                    onBlur={() => onCommit(m, "unit")}
                  />
                  <MetricField
                    label={t("metrics.cadence")}
                    hint={t("metrics.cadenceFor", { name: m.name })}
                    value={draft.cadence}
                    disabled={disabled}
                    onChange={(v) => onDraft(m.name, "cadence", v)}
                    onBlur={() => onCommit(m, "cadence")}
                  />
                  <label className="flex flex-col gap-0.5 text-[11px] text-[var(--color-muted)]">
                    {t("metrics.direction")}
                    <select
                      value={draft.direction}
                      disabled={disabled}
                      aria-label={t("metrics.directionFor", { name: m.name })}
                      data-appmcp-hint={t("metrics.directionFor", {
                        name: m.name,
                      })}
                      onChange={(e) => {
                        onDraft(m.name, "direction", e.target.value);
                        onCommit(m, "direction", e.target.value);
                      }}
                      className={FIELD_CLASS}
                    >
                      <option value="at_least">{t("metrics.atLeast")}</option>
                      <option value="at_most">{t("metrics.atMost")}</option>
                    </select>
                  </label>
                </div>
                {advanced ? (
                  <div className="mt-2">
                    <MetricField
                      label={t("metrics.sourceQuery")}
                      hint={t("metrics.sourceQueryFor", { name: m.name })}
                      value={draft.source_query}
                      disabled={disabled}
                      placeholder={t("metrics.sourceQueryPh")}
                      onChange={(v) => onDraft(m.name, "source_query", v)}
                      onBlur={() => onCommit(m, "source_query")}
                    />
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      {canWrite ? (
        adding ? (
          <div className="mt-2 flex flex-col gap-2 rounded-lg border border-dashed border-[var(--color-border)] p-2.5">
            <input
              type="text"
              value={newMetric.name}
              onChange={(e) => onNewMetric({ name: e.target.value })}
              placeholder={t("metrics.addNamePh")}
              aria-label={t("metrics.addNamePh")}
              data-appmcp-hint={t("metrics.addNamePh")}
              maxLength={120}
              className={FIELD_CLASS}
            />
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <MetricField
                label={t("metrics.target")}
                hint={t("metrics.targetFor", { name: t("metrics.newMetric") })}
                value={newMetric.target}
                numeric
                onChange={(v) => onNewMetric({ target: v })}
              />
              <MetricField
                label={t("metrics.unit")}
                hint={t("metrics.unitFor", { name: t("metrics.newMetric") })}
                value={newMetric.unit}
                onChange={(v) => onNewMetric({ unit: v })}
              />
              <MetricField
                label={t("metrics.cadence")}
                hint={t("metrics.cadenceFor", { name: t("metrics.newMetric") })}
                value={newMetric.cadence}
                onChange={(v) => onNewMetric({ cadence: v })}
              />
              <label className="flex flex-col gap-0.5 text-[11px] text-[var(--color-muted)]">
                {t("metrics.direction")}
                <select
                  value={newMetric.direction}
                  onChange={(e) => onNewMetric({ direction: e.target.value })}
                  data-appmcp-hint={t("metrics.directionFor", {
                    name: t("metrics.addNamePh"),
                  })}
                  className={FIELD_CLASS}
                >
                  <option value="at_least">{t("metrics.atLeast")}</option>
                  <option value="at_most">{t("metrics.atMost")}</option>
                </select>
              </label>
            </div>
            <div className="flex items-center gap-2">
              <ActionButton
                onAction={onAdd}
                disabled={!newMetric.name.trim() || pendingMetrics.has("__new__")}
                busyLabel={t("loading")}
                data-appmcp-hint={t("metrics.addConfirm")}
                className="shrink-0 rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-60"
              >
                {t("metrics.addConfirm")}
              </ActionButton>
              <button
                type="button"
                onClick={() => onAddToggle(false)}
                data-appmcp-hint={t("metrics.cancel")}
                className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-sm text-[var(--color-fg)]"
              >
                {tCommon("cancel")}
              </button>
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => onAddToggle(true)}
            data-appmcp-hint={t("metrics.add")}
            className="mt-2 rounded-lg border border-dashed border-[var(--color-border)] px-3 py-1.5 text-xs text-[var(--color-muted)] hover:text-[var(--color-fg)]"
          >
            + {t("metrics.add")}
          </button>
        )
      ) : null}
    </div>
  );
}

function MetricField({
  label,
  hint,
  value,
  disabled = false,
  numeric = false,
  placeholder,
  onChange,
  onBlur,
}: {
  label: string;
  hint: string;
  value: string;
  disabled?: boolean;
  numeric?: boolean;
  placeholder?: string;
  onChange: (value: string) => void;
  onBlur?: () => void;
}) {
  return (
    <label className="flex flex-col gap-0.5 text-[11px] text-[var(--color-muted)]">
      {label}
      <input
        type={numeric ? "number" : "text"}
        step="any"
        value={value}
        disabled={disabled}
        placeholder={placeholder}
        aria-label={hint}
        data-appmcp-hint={hint}
        onChange={(e) => onChange(e.target.value)}
        onBlur={onBlur}
        className={FIELD_CLASS}
      />
    </label>
  );
}

/* ── Weights card (children rollup + metric blend) ──────────────────── */

function WeightsCard({
  title,
  hint,
  sumLabel,
  sumOk,
  rows,
  values,
  canWrite,
  saving,
  saved,
  t,
  onChange,
  onSuggest,
  onSave,
}: {
  title: string;
  hint: string;
  sumLabel: string;
  sumOk: boolean;
  rows: { key: string; label: string; badge?: ReactNode; auto?: boolean }[];
  values: Record<string, string>;
  canWrite: boolean;
  saving: boolean;
  saved: boolean;
  t: Translator;
  onChange: (key: string, value: string) => void;
  onSuggest: () => void;
  onSave: () => void;
}) {
  return (
    <div className={CARD_CLASS} data-component="GoalWeightsCard">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <Pill tone={sumOk ? "success" : "warning"}>{sumLabel}</Pill>
      </div>
      <p className="mb-2 text-xs text-[var(--color-muted)]">{hint}</p>
      <ul className="flex flex-col gap-1.5">
        {rows.map((row) => (
          <li key={row.key} className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate text-sm">{row.label}</span>
            {row.badge ?? null}
            {row.auto ? (
              <span title={t("children.autoHint")}>
                <Pill tone="muted">{t("children.auto")}</Pill>
              </span>
            ) : null}
            <span className="flex shrink-0 items-center gap-1">
              <input
                type="number"
                min={0}
                max={100}
                step={0.1}
                value={values[row.key] ?? ""}
                disabled={!canWrite}
                aria-label={t("weights.weightFor", { label: row.label })}
                data-appmcp-hint={t("weights.weightFor", { label: row.label })}
                onChange={(e) => onChange(row.key, e.target.value)}
                className="w-20 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1.5 text-right text-sm text-[var(--color-fg)] disabled:opacity-60"
              />
              <span className="text-xs text-[var(--color-muted)]">%</span>
            </span>
          </li>
        ))}
      </ul>
      {!sumOk ? (
        <p className="mt-2 text-xs text-[var(--color-warn-text)]">
          {t("weights.unbalanced")}
        </p>
      ) : null}
      {canWrite ? (
        <div className="mt-2 flex items-center gap-2">
          <ActionButton
            onAction={onSuggest}
            disabled={saving}
            data-appmcp-hint={t("weights.suggestHint")}
            className="rounded-lg border border-[var(--color-border)] px-3 py-1.5 text-sm text-[var(--color-fg)]"
          >
            {t("weights.suggest")}
          </ActionButton>
          <ActionButton
            onAction={onSave}
            disabled={!sumOk || saving}
            busyLabel={t("weights.save")}
            data-appmcp-hint={t("weights.saveHint")}
            className="rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-60"
          >
            {t("weights.save")}
          </ActionButton>
          {saved ? (
            <span className="text-xs text-[var(--color-muted)]">
              {t("weights.saved")}
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
