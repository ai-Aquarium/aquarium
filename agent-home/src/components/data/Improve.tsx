"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Sheet, inputClass, primaryButtonClass, secondaryButtonClass } from "@/components/ui/Sheet";
import { JSON_HEADERS, formatWhen, personName, readJson } from "@/components/sites/format";
import { useLocale, useT } from "@/i18n";
import type { DataSource, EvalQuestion, ImproveRun, ImproveState, ImproveTool } from "@/types/data";

import { dataPath } from "./format";

const TOOLS: ImproveTool[] = ["joins", "mine", "eval"];
const POLL_MS = 2000;

/** The source's last Improve run and which tools can run; polls while a run is going. */
export function useImprove(sourceId: string, enabled: boolean) {
  const [state, setState] = useState<ImproveState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      setState(await readJson<ImproveState>(await fetch(dataPath(sourceId, "improve"), { cache: "no-store" })));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [sourceId]);
  useEffect(() => {
    if (!enabled) return;
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [enabled, load]);
  const running = state?.run?.status === "running";
  useEffect(() => {
    if (!enabled || !running) return;
    const timer = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [enabled, running, load]);
  return { state, error, reload: load, setState };
}

/** Pick the tools, then start a run. Tools that can't run yet stay off and say why. */
export function ImproveSheet({
  source,
  state,
  schemas,
  onClose,
  onStarted,
  onTestQuestions,
}: {
  source: DataSource;
  state: ImproveState | null;
  schemas: string[];
  onClose(): void;
  onStarted(state: ImproveState): void;
  onTestQuestions(): void;
}) {
  const t = useT("data");
  const tools = state?.tools;
  const [pickedState, setPicked] = useState<ImproveTool[] | null>(null);
  const picked = (pickedState ?? ["joins"]).filter((k) => tools?.[k].available);
  const [scope, setScope] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const toggle = (k: ImproveTool, on: boolean) => setPicked(on ? [...picked, k] : picked.filter((x) => x !== k));

  async function start() {
    setError(null);
    try {
      const res = await fetch(dataPath(source.id, "improve"), {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ tools: picked, schemas: picked.includes("joins") ? scope : [] }),
      });
      onStarted(await readJson<ImproveState>(res));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  const note = (k: ImproveTool) => {
    if (!tools) return null;
    if (k === "mine") return tools.mine.available ? t("improve.tool.mine.count", { n: tools.mine.queries }) : t("improve.tool.mine.off");
    if (k === "eval") return tools.eval.available ? t("improve.tool.eval.count", { n: tools.eval.questions }) : t("improve.tool.eval.off");
    return null;
  };

  return (
    <Sheet
      title={t("improve.title", { name: source.name })}
      onClose={onClose}
      component="ImproveDictionarySheet"
      footer={
        <div className="flex flex-wrap items-center justify-end gap-2">
          <button type="button" data-appmcp-hint="Close Improve dictionary without starting a run" className={secondaryButtonClass} onClick={onClose}>
            {t("improve.cancel")}
          </button>
          <ActionButton
            className={primaryButtonClass}
            disabled={!tools || picked.length === 0}
            title={picked.length === 0 ? t("improve.pickOne") : t("improve.hint")}
            busyLabel={t("improve.starting")}
            onAction={start}
          >
            {t("improve.start")}
          </ActionButton>
        </div>
      }
    >
      <div className="flex flex-col gap-3 text-sm">
        <p className="text-[var(--color-muted)]">{t("improve.intro")}</p>
        {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}
        {!tools ? <p className="text-xs text-[var(--color-muted)]">{t("improve.loading")}</p> : null}
        <fieldset className="flex flex-col gap-2">
          <legend className="sr-only">{t("improve.label")}</legend>
          {TOOLS.map((k) => {
            const available = !!tools?.[k].available;
            return (
              <div key={k} data-tool={k} className={`rounded-2xl border border-[var(--color-border)] p-3 ${available ? "" : "opacity-70"}`}>
                <label className="flex items-start gap-2">
                  <input type="checkbox" data-appmcp-hint={`Include the ${k} tool in this Improve run`} className="mt-1" disabled={!available} checked={picked.includes(k)} onChange={(e) => toggle(k, e.target.checked)} />
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className="font-medium">{t(`improve.tool.${k}.title`)}</span>
                    <span className="text-xs text-[var(--color-muted)]">{t(`improve.tool.${k}.body`)}</span>
                    {note(k) ? <span className={`text-xs ${available ? "text-[var(--color-muted)]" : "text-[var(--color-warn)]"}`}>{note(k)}</span> : null}
                  </span>
                </label>
                {k === "joins" && available && picked.includes("joins") && schemas.length ? (
                  <div className="mt-2 pl-6">
                    <p className="text-xs font-medium">{t("improve.schemas")}</p>
                    <div className="mt-1 flex flex-wrap gap-2 text-xs">
                      {schemas.map((name) => (
                        <label key={name} className="flex items-center gap-1 rounded-full border border-[var(--color-border)] px-2 py-1">
                          <input type="checkbox" data-appmcp-hint={`Limit join finding to schema ${name}`} checked={scope.includes(name)} onChange={(e) => setScope(e.target.checked ? [...scope, name] : scope.filter((x) => x !== name))} />
                          {name}
                        </label>
                      ))}
                    </div>
                    <p className="mt-1 text-xs text-[var(--color-muted)]">{t("improve.schemasHint")}</p>
                  </div>
                ) : null}
                {k === "eval" ? (
                  <button type="button" title={t("improve.qs.intro")} className="mt-2 ml-6 min-h-9 text-xs text-[var(--color-accent)] underline" onClick={onTestQuestions}>
                    {tools?.eval.questions ? t("improve.manageQuestions", { n: tools.eval.questions }) : t("improve.addQuestions")}
                  </button>
                ) : null}
              </div>
            );
          })}
        </fieldset>
        <p className="text-xs text-[var(--color-muted)]">{t("improve.result.reviewHint")}</p>
      </div>
    </Sheet>
  );
}

function pct(n: number | undefined): number {
  return Math.round((n ?? 0) * 100);
}

/** Progress while a run is going; afterwards what waits for review and what was left out. */
export function ImproveRunCard({
  source,
  run,
  people,
  onStopped,
}: {
  source: DataSource;
  run: ImproveRun;
  people: Record<string, string>;
  onStopped(run: ImproveRun | null): void;
}) {
  const t = useT("data");
  const locale = useLocale();
  const [error, setError] = useState<string | null>(null);
  const running = run.status === "running";
  const { joins, mine, eval: ev } = run.results;
  const drafted = [joins?.draft_version, mine?.draft_version].some((v) => v != null);
  const tone = run.status === "failed" ? "danger" : running ? "info" : run.status === "stopped" ? "warn" : "success";

  async function stop() {
    setError(null);
    try {
      const out = await readJson<{ run: ImproveRun | null }>(await fetch(dataPath(source.id, "improve"), { method: "DELETE" }));
      onStopped(out.run);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <section data-component="ImproveRunCard" data-status={run.status} aria-live="polite">
      <InlineAlert
        tone={tone}
        title={t(`improve.card.${run.status}`)}
        action={
          running ? (
            <ActionButton className={`${secondaryButtonClass} min-h-9`} title={t("improve.card.leave")} busyLabel={t("improve.card.stopping")} onAction={stop}>
              {t("improve.card.stop")}
            </ActionButton>
          ) : drafted ? (
            <Link href={`/data/${source.id}/review`} title={t("improve.result.reviewHint")} className={`${primaryButtonClass} inline-flex min-h-9 items-center`}>
              {t("improve.result.review")}
            </Link>
          ) : null
        }
      >
        <p className="text-xs">{t("improve.card.by", { who: personName(people, run.started_by), when: formatWhen(new Date(run.started_at * 1000).toISOString(), locale) })}</p>
        {error ? <p role="alert" className="mt-1 text-xs text-[var(--color-danger)]">{error}</p> : null}
        {running ? (
          <div className="mt-2 flex flex-col gap-1 text-sm">
            {run.step ? <p>{t(`improve.card.step.${run.step}`)}</p> : null}
            {run.progress && run.progress.total > 0 ? (
              <>
                <div role="progressbar" aria-valuemin={0} aria-valuemax={run.progress.total} aria-valuenow={run.progress.done} className="h-2 overflow-hidden rounded-full bg-[var(--color-surface-2)]">
                  <div className="h-full bg-[var(--color-accent)]" style={{ width: `${(100 * run.progress.done) / run.progress.total}%` }} />
                </div>
                <p className="text-xs">{t("improve.card.progress", run.progress)}</p>
              </>
            ) : null}
            <p className="text-xs">{t("improve.card.leave")}</p>
          </div>
        ) : (
          <ul className="mt-2 flex flex-col gap-1 text-sm">
            {TOOLS.filter((k) => run.results[k]?.error).map((k) => (
              <li key={k}>{t("improve.result.error", { tool: t(`improve.tool.${k}.title`), error: run.results[k]?.error ?? "" })}</li>
            ))}
            {joins && !joins.error ? (
              <li>
                {joins.confirmed || joins.likely ? t("improve.result.joins", { confirmed: joins.confirmed ?? 0, likely: joins.likely ?? 0 }) : t("improve.result.joinsNone")}
                {joins.left_out_count ? (
                  <details className="mt-1 text-xs">
                    <summary className="cursor-pointer">{t("improve.result.leftOut", { n: joins.left_out_count })}</summary>
                    <ul className="mt-1 flex flex-col gap-0.5 pl-4">
                      {(joins.left_out ?? []).map((j) => (
                        <li key={`${j.from}>${j.to}`} className="[overflow-wrap:anywhere]">
                          {j.containment == null ? t("improve.result.leftOutNoValues", { from: j.from, to: j.to }) : t("improve.result.leftOutRow", { from: j.from, to: j.to, pct: pct(j.containment) })}
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
              </li>
            ) : null}
            {mine && !mine.error ? <li>{t("improve.result.mine", { metrics: mine.metrics ?? 0, examples: mine.examples ?? 0, queries: mine.queries ?? 0 })}</li> : null}
            {ev && !ev.error ? <li>{t("improve.result.eval", { questions: ev.questions ?? 0, with: pct(ev.with), without: pct(ev.without) })}</li> : null}
            {ev?.broken ? <li className="text-xs text-[var(--color-warn)]">{t("improve.result.evalBroken", { n: ev.broken })}</li> : null}
            {drafted ? <li className="text-xs">{t("improve.result.reviewHint")}</li> : null}
          </ul>
        )}
      </InlineAlert>
    </section>
  );
}

function QuestionForm({
  initial,
  submitLabel,
  busyLabel,
  onSave,
  onCancel,
}: {
  initial?: { question: string; expected: string };
  submitLabel: string;
  busyLabel: string;
  onSave(q: { question: string; expected: string }): Promise<boolean>;
  onCancel?(): void;
}) {
  const t = useT("data");
  const [question, setQuestion] = useState(initial?.question ?? "");
  const [expected, setExpected] = useState(initial?.expected ?? "");
  const ready = question.trim() !== "" && expected.trim() !== "";
  return (
    <div className="flex flex-col gap-2">
      <label className="flex flex-col gap-1 text-xs font-medium">
        {t("improve.qs.question")}
        <input data-appmcp-hint="Test question text" className={inputClass} value={question} placeholder={t("improve.qs.questionPlaceholder")} onChange={(e) => setQuestion(e.target.value)} />
      </label>
      <label className="flex flex-col gap-1 text-xs font-medium">
        {t("improve.qs.expected")}
        <textarea data-appmcp-hint="Expected answer: a value or a SQL query" className={`${inputClass} min-h-16 font-mono`} value={expected} onChange={(e) => setExpected(e.target.value)} />
        <span className="font-normal text-[var(--color-muted)]">{t("improve.qs.expectedHint")}</span>
      </label>
      <div className="flex justify-end gap-2">
        {onCancel ? (
          <button type="button" data-appmcp-hint="Cancel editing this test question" className={secondaryButtonClass} onClick={onCancel}>
            {t("improve.qs.cancel")}
          </button>
        ) : null}
        <ActionButton
          data-appmcp-hint="Save this test question"
          className={primaryButtonClass}
          disabled={!ready}
          busyLabel={busyLabel}
          onAction={async () => {
            if (await onSave({ question, expected })) {
              if (!initial) {
                setQuestion("");
                setExpected("");
              }
            }
          }}
        >
          {submitLabel}
        </ActionButton>
      </div>
    </div>
  );
}

/** Optional test questions for Measure answer accuracy: add, edit, remove; each saves at once. */
export function TestQuestionsSheet({ source, onClose, onChanged }: { source: DataSource; onClose(): void; onChanged(count: number): void }) {
  const t = useT("data");
  const [questions, setQuestions] = useState<EvalQuestion[] | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    fetch(dataPath(source.id, "eval-questions"), { cache: "no-store" })
      .then((r) => readJson<{ questions: EvalQuestion[] }>(r))
      .then((doc) => live && setQuestions(doc.questions))
      .catch((err) => live && (setQuestions([]), setError(err instanceof Error ? err.message : String(err))));
    return () => {
      live = false;
    };
  }, [source.id]);

  const update = (next: EvalQuestion[]) => {
    setQuestions(next);
    onChanged(next.length);
  };
  async function send(path: string[], method: "POST" | "PUT" | "DELETE", body?: unknown): Promise<unknown> {
    setError(null);
    try {
      return await readJson(await fetch(dataPath(source.id, ...path), { method, headers: JSON_HEADERS, body: body ? JSON.stringify(body) : undefined }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return null;
    }
  }

  return (
    <Sheet
      title={t("improve.qs.title", { name: source.name })}
      onClose={onClose}
      component="TestQuestionsSheet"
      footer={
        <div className="flex justify-end">
          <button type="button" data-appmcp-hint="Close the test questions sheet" className={primaryButtonClass} onClick={onClose}>
            {t("improve.qs.done")}
          </button>
        </div>
      }
    >
      <div className="flex flex-col gap-3 text-sm">
        <p className="text-[var(--color-muted)]">{t("improve.qs.intro")}</p>
        {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}
        {questions === null ? (
          <p className="text-xs text-[var(--color-muted)]">{t("improve.qs.loading")}</p>
        ) : questions.length === 0 ? (
          <p className="text-xs text-[var(--color-muted)]">{t("improve.qs.empty")}</p>
        ) : (
          <ul className="divide-y divide-[var(--color-border)] rounded-2xl border border-[var(--color-border)]">
            {questions.map((q) => (
              <li key={q.id} data-question={q.id} className="p-3">
                {editing === q.id ? (
                  <QuestionForm
                    initial={q}
                    submitLabel={t("improve.qs.save")}
                    busyLabel={t("improve.qs.saving")}
                    onCancel={() => setEditing(null)}
                    onSave={async (body) => {
                      const out = (await send(["eval-questions", q.id], "PUT", body)) as { question: EvalQuestion } | null;
                      if (!out) return false;
                      update(questions.map((x) => (x.id === q.id ? out.question : x)));
                      setEditing(null);
                      return true;
                    }}
                  />
                ) : (
                  <div className="flex flex-col gap-1 sm:flex-row sm:items-start">
                    <div className="min-w-0 flex-1">
                      <p className="font-medium [overflow-wrap:anywhere]">{q.question}</p>
                      <p className="font-mono text-xs text-[var(--color-muted)] [overflow-wrap:anywhere]">{q.expected}</p>
                    </div>
                    <div className="flex shrink-0 gap-2">
                      <button type="button" className={`${secondaryButtonClass} min-h-9`} aria-label={t("improve.qs.editLabel", { q: q.question })} title={t("improve.qs.editLabel", { q: q.question })} onClick={() => setEditing(q.id)}>
                        {t("improve.qs.edit")}
                      </button>
                      <ActionButton
                        className={`${secondaryButtonClass} min-h-9`}
                        aria-label={t("improve.qs.deleteLabel", { q: q.question })}
                        title={t("improve.qs.deleteLabel", { q: q.question })}
                        busyLabel={t("improve.qs.deleting")}
                        onAction={async () => {
                          if (await send(["eval-questions", q.id], "DELETE")) update(questions.filter((x) => x.id !== q.id));
                        }}
                      >
                        {t("improve.qs.delete")}
                      </ActionButton>
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
        <div className="rounded-2xl border border-dashed border-[var(--color-border)] p-3">
          <QuestionForm
            submitLabel={t("improve.qs.add")}
            busyLabel={t("improve.qs.adding")}
            onSave={async (body) => {
              const out = (await send(["eval-questions"], "POST", body)) as { question: EvalQuestion } | null;
              if (!out) return false;
              update([...(questions ?? []), out.question]);
              return true;
            }}
          />
        </div>
      </div>
    </Sheet>
  );
}
