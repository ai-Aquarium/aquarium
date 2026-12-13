"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { CategoryPicker, findCategory } from "@/components/projects/categories/CategoryPicker";
import { useProjectCategories } from "@/components/projects/categories/useProjectCategories";
import { markJourneyHintPending } from "@/components/projects/dashboard/journeyHint";
import { friendlyError } from "@/components/projects/errors";
import { FileDropZone } from "@/components/projects/inputs/FileDropZone";
import { FileQueueList } from "@/components/projects/inputs/FileQueueList";
import {
  CADENCE_PRESETS,
  NAME_MAX_CHARS,
  cadenceForPreset,
  cronScheduleForPreset,
  goalSentenceFromText,
  inferCadenceFromGoal,
  inferNameFromGoal,
  inferOutputFromGoal,
  type CadencePresetId,
} from "@/components/projects/inputs/inferFromGoal";
import {
  FILE_ROLES,
  memoryLink,
  memoryTitle,
  suggestionQuery,
  type LinkEntry,
} from "@/components/projects/inputs/inputKinds";
import { LinkNoteInput } from "@/components/projects/inputs/LinkNoteInput";
import { MemoryPicker } from "@/components/projects/inputs/MemoryPicker";
import type { UploadFn } from "@/components/projects/inputs/uploadProjectFile";
import { useUploadQueue } from "@/components/projects/inputs/useUploadQueue";
import { hasAnyInput, inputsSummary } from "@/components/projects/inputs/wizard";
import {
  newIdempotencyKey,
  sendProjectAction,
  useProjectAction,
} from "@/components/projects/useProjectAction";
import { BusyRegion } from "@/components/ui/BusyRegion";
import { InfoTip } from "@/components/ui/InfoTip";
import { useConfirm } from "@/components/ui/useConfirm";
import { useT } from "@/i18n";
import { useAction } from "@/lib/use-action";
import type { MemoryRow, ProjectAutonomy } from "@/types";

/** The §2.2 mandatory fields a 422's `missing` list can name. */
type MandatoryField = "goal" | "description" | "outputs" | "host_profile";

const AUTONOMY_ORDER: readonly ProjectAutonomy[] = ["supervised", "manual", "autonomous"];

type PointerStatus = "waiting" | "sending" | "done" | "failed";

/** A memory or link/note to attach once the project exists. */
interface PendingPointer {
  id: string;
  title: string;
  kindLabel: string;
  payload: { kind: string; ref: string; label: string };
}

/**
 * One-screen New project form:
 *
 * - One goal box ("What should get done?").
 * - Name, cadence ("How often") and output are worked out live from the goal
 *   text and shown as editable fields; editing a field stops auto-updating it.
 * - "Who checks the work" sets autonomy (`supervised` by default).
 * - Files, memories and links sit behind an optional inline toggle.
 * - Create POSTs once (with an Idempotency-Key), attaches any inputs, asks
 *   the agent for clarifying questions (always the default), and lands on
 *   `?tab=scope`.
 */
export function NewProjectForm({
  servingProfile,
  upload,
  memoryFetch,
}: {
  servingProfile: string;
  /** Test seam: the file upload transport. */
  upload?: UploadFn;
  /** Test seam: the memory search transport. */
  memoryFetch?: typeof fetch;
}) {
  const router = useRouter();
  const tp = useT("projects");

  const [goalText, setGoalText] = useState("");
  const [name, setName] = useState("");
  const [nameEdited, setNameEdited] = useState(false);
  const [outputs, setOutputs] = useState<string[]>([""]);
  const [outputEdited, setOutputEdited] = useState(false);
  const [cadencePreset, setCadencePreset] = useState<CadencePresetId>("one_off");
  const [cadenceTime, setCadenceTime] = useState("9:00");
  const [cadenceInferred, setCadenceInferred] = useState(false);
  const [cadenceEdited, setCadenceEdited] = useState(false);
  const [autonomy, setAutonomy] = useState<ProjectAutonomy>("supervised");
  const [categoryId, setCategoryId] = useState<string | null>(null);
  const categories = useProjectCategories();
  const chosenCategory = findCategory(categories.categories, categoryId);

  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<MandatoryField, string>>>({});

  // ── Optional inputs (collapsed until toggled, held locally until create) ──
  const [inputsOpen, setInputsOpen] = useState(false);
  const [inputsMounted, setInputsMounted] = useState(false);
  const queue = useUploadQueue({ upload });
  const [memories, setMemories] = useState<Map<string, MemoryRow>>(() => new Map());
  const [entries, setEntries] = useState<(LinkEntry & { id: string })[]>([]);
  const [pointerStatus, setPointerStatus] = useState<Record<string, PointerStatus>>({});
  const pointerKeys = useRef(new Map<string, string>());

  // ── Create sequencing ──
  const create = useProjectAction<CreateAnswer>();
  const submitLock = useRef(false);
  const [submitting, setSubmitting] = useState(false);
  const [createdSlug, setCreatedSlug] = useState<string | null>(null);
  const [partial, setPartial] = useState(false);
  const clarifyKey = useRef<string | null>(null);
  const clarifyAsked = useRef(false);

  const tally = { files: queue.items.length, memories: memories.size, links: entries.length };
  const summaryText = inputsSummary(tally);

  const pointers: PendingPointer[] = [
    ...Array.from(memories.values()).map((row) => ({
      id: `memory:${row.id}`,
      title: memoryTitle(row),
      kindLabel: tp("newForm.pointerMemory"),
      payload: memoryLink(row),
    })),
    ...entries.map((entry) => ({
      id: entry.id,
      title: entry.label,
      kindLabel: entry.kind === "url" ? tp("newForm.pointerLink") : tp("newForm.pointerNote"),
      payload: { kind: entry.kind, ref: entry.ref, label: entry.label },
    })),
  ];

  const handleGoalChange = (value: string) => {
    setGoalText(value);
    if (!cadenceEdited) {
      const parsed = inferCadenceFromGoal(value);
      setCadencePreset(parsed.preset);
      setCadenceTime(parsed.time);
      setCadenceInferred(parsed.inferred);
    }
    if (!nameEdited) {
      setName(inferNameFromGoal(value));
    }
    if (!outputEdited) {
      const inferred = inferOutputFromGoal(value);
      setOutputs((prev) => [inferred, ...prev.slice(1)]);
    }
  };

  const validate = (): boolean => {
    const next: Partial<Record<MandatoryField, string>> = {};
    if (!goalText.trim()) next.goal = tp("newForm.goalRequired");
    if (!outputs.some((title) => title.trim())) {
      next.outputs = tp("newForm.outputRequired");
    }
    setFieldErrors(next);
    return Object.keys(next).length === 0;
  };

  /** Link every memory/link not yet attached; one fixed key per pointer. */
  const attachPointers = async (slug: string): Promise<boolean> => {
    const todo = pointers.filter((p) => pointerStatus[p.id] !== "done");
    const results = await Promise.all(
      todo.map(async (pointer) => {
        let key = pointerKeys.current.get(pointer.id);
        if (!key) {
          key = newIdempotencyKey();
          pointerKeys.current.set(pointer.id, key);
        }
        setPointerStatus((prev) => ({ ...prev, [pointer.id]: "sending" }));
        const res = await sendProjectAction(
          `/api/projects/${encodeURIComponent(slug)}/links`,
          key,
          { method: "POST", body: pointer.payload },
        );
        setPointerStatus((prev) => ({ ...prev, [pointer.id]: res.ok ? "done" : "failed" }));
        return res.ok;
      }),
    );
    return results.every(Boolean);
  };

  /** Start the agent's clarifying questions and land on the project's Scope tab. */
  const finish = async (slug: string) => {
    if (!clarifyAsked.current) {
      clarifyAsked.current = true;
      clarifyKey.current ??= newIdempotencyKey();
      await sendProjectAction(
        `/api/projects/${encodeURIComponent(slug)}/clarify/questions`,
        clarifyKey.current,
        { method: "POST", body: {} },
      );
    }
    markJourneyHintPending(slug);
    router.push(`/projects/${encodeURIComponent(slug)}?tab=scope`);
  };

  const showRefusal = (status: number, data: CreateAnswer | null, fallback: string | null) => {
    if (status === 0) {
      setError(tp("newForm.offlineError"));
      return;
    }
    const missing = Array.isArray(data?.missing) ? (data.missing as MandatoryField[]) : null;
    if (missing && missing.length > 0) {
      const next: Partial<Record<MandatoryField, string>> = {};
      for (const field of missing) {
        const mapped: MandatoryField = field === "description" ? "goal" : field;
        next[mapped] = tp("newForm.mandatoryField");
      }
      setFieldErrors(next);
      setError(typeof data?.detail === "string" && data.detail ? data.detail : null);
      return;
    }
    setError(
      friendlyError({ status, detail: data?.detail }, fallback ?? tp("newForm.genericError")),
    );
  };

  const submit = async () => {
    if (submitLock.current) return;
    setError(null);
    if (!createdSlug && !validate()) return;
    submitLock.current = true;
    setSubmitting(true);
    try {
      let slug = createdSlug;
      if (!slug) {
        setFieldErrors({});
        const trimmedGoal = goalText.trim();
        const pendingSchedule = cronScheduleForPreset(cadencePreset, cadenceTime);
        const res = await create.run("/api/projects", {
          skipRefresh: true,
          body: {
            goal: goalSentenceFromText(trimmedGoal),
            description: trimmedGoal,
            name: name.trim() || undefined,
            host_profile: servingProfile,
            outputs: outputs
              .map((title) => title.trim())
              .filter(Boolean)
              .map((title) => ({ title })),
            cadence: cadenceForPreset(cadencePreset),
            ...(pendingSchedule ? { schedule: pendingSchedule } : {}),
            autonomy,
            ...(chosenCategory ? { category_id: chosenCategory.id } : {}),
          },
        });
        if (!res) return;
        if (!res.ok || !res.data?.slug) {
          showRefusal(res.status, res.data, res.error);
          return;
        }
        slug = res.data.slug;
        setCreatedSlug(slug);
      }
      const [filesOk, pointersOk] = await Promise.all([
        queue.uploadPending(slug),
        attachPointers(slug),
      ]);
      if (!filesOk || !pointersOk) {
        setPartial(true);
        setInputsMounted(true);
        setInputsOpen(true);
        return;
      }
      await finish(slug);
    } finally {
      submitLock.current = false;
      setSubmitting(false);
    }
  };

  const inputClass = (invalid: boolean) =>
    `w-full rounded-xl border bg-[var(--color-surface)] px-3 py-2 text-sm outline-none focus:border-[var(--color-accent)] ${
      invalid ? "border-[var(--color-danger)]" : "border-[var(--color-border)]"
    }`;

  const busy = submitting || create.busy;
  const created = createdSlug !== null;
  const dirty =
    !created &&
    !busy &&
    ([goalText, name, ...outputs].some((value) => value.trim() !== "") || hasAnyInput(tally));

  const discard = useConfirm();
  const askDiscard = discard.ask;
  const confirmDiscard = () =>
    askDiscard({
      title: tp("wizard.discardTitle"),
      body: tp("wizard.discardBody"),
      confirmLabel: tp("wizard.discardConfirm"),
      cancelLabel: tp("wizard.discardKeep"),
      tone: "danger",
    });

  useUnsavedGuard(dirty, confirmDiscard);

  const handleCancel = () => {
    if (!dirty) {
      router.push("/projects");
      return;
    }
    void confirmDiscard().then((ok) => {
      if (ok) router.push("/projects");
    });
  };

  const { run: finishOnce, pending: finishing } = useAction(finish);
  const pendingLabel = created ? tp("newForm.attachingInputs") : tp("newForm.creating");
  const primaryLabel = partial ? tp("newForm.retryFailedInputs") : tp("newForm.create");

  return (
    <BusyRegion busy={busy} label={pendingLabel}>
      <form
        data-component="NewProjectForm"
        className="flex flex-col gap-5 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:p-6"
        onSubmit={(e) => {
          e.preventDefault();
        }}
      >
        <div className="flex flex-col gap-1.5 text-sm">
          <label htmlFor="new-project-goal" className="font-medium text-[var(--color-text)]">
            {tp("newForm.goalLabel")}
          </label>
          <textarea
            id="new-project-goal"
            data-appmcp-hint="Describe what this project should get done"
            value={goalText}
            onChange={(e) => handleGoalChange(e.target.value)}
            rows={3}
            disabled={created}
            placeholder={tp("newForm.goalPlaceholder")}
            className={inputClass(Boolean(fieldErrors.goal))}
          />
          {fieldErrors.goal ? (
            <span role="alert" className="text-xs text-[var(--color-danger)]">
              {fieldErrors.goal}
            </span>
          ) : null}
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="flex flex-wrap items-center gap-1.5 text-[var(--color-muted)]">
              <span>{tp("newForm.howOften")}</span>
              {cadenceInferred && !cadenceEdited ? (
                <span
                  data-component="CadenceInferredBadge"
                  className="text-xs font-medium text-[var(--color-success)]"
                >
                  · {tp("newForm.pickedFromText")}
                </span>
              ) : null}
            </span>
            <select
              data-appmcp-hint="Choose how often this project runs"
              value={cadencePreset}
              disabled={created}
              onChange={(e) => {
                setCadencePreset(e.target.value as CadencePresetId);
                setCadenceEdited(true);
              }}
              className={inputClass(false)}
            >
              {CADENCE_PRESETS.map((preset) => (
                <option key={preset.id} value={preset.id}>
                  {tp(`newForm.cadencePresets.${preset.id}`, { time: cadenceTime })}
                </option>
              ))}
            </select>
          </label>

          <label className="flex flex-col gap-1.5 text-sm">
            <span className="text-[var(--color-muted)]">{tp("newForm.whoChecks")}</span>
            <select
              data-appmcp-hint="Choose who checks the work before it finishes"
              value={autonomy}
              disabled={created}
              onChange={(e) => setAutonomy(e.target.value as ProjectAutonomy)}
              className={inputClass(false)}
            >
              {AUTONOMY_ORDER.map((value) => (
                <option key={value} value={value}>
                  {tp(`newForm.autonomyChoices.${value}`)}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className="flex flex-col gap-1.5 text-sm">
            <span className="flex min-h-8 items-center text-[var(--color-muted)]">
              {tp("newForm.nameLabel")}
            </span>
            <input
              data-appmcp-hint="Edit the inferred project name"
              value={name}
              maxLength={NAME_MAX_CHARS}
              disabled={created}
              onChange={(e) => {
                setName(e.target.value);
                setNameEdited(true);
              }}
              placeholder={tp("newForm.namePlaceholder")}
              className={inputClass(false)}
            />
          </label>

          <div className="flex flex-col gap-1.5 text-sm">
            <span className="flex items-center gap-1 text-[var(--color-muted)]">
              {tp("newForm.outputLabel")}
              <InfoTip label={tp("wizard.outputsInfoLabel")}>{tp("wizard.outputsInfo")}</InfoTip>
            </span>
            {outputs.map((title, index) => (
              <div key={index} className="flex gap-2">
                <input
                  data-appmcp-hint="Edit an inferred deliverable output"
                  aria-label={
                    index === 0 ? tp("newForm.outputLabel") : `${tp("newForm.outputLabel")} ${index + 1}`
                  }
                  value={title}
                  disabled={created}
                  onChange={(e) => {
                    const value = e.target.value;
                    if (index === 0) setOutputEdited(true);
                    setOutputs((prev) => prev.map((t, i) => (i === index ? value : t)));
                  }}
                  placeholder={tp("newForm.outputPlaceholder")}
                  className={inputClass(Boolean(fieldErrors.outputs))}
                />
                {outputs.length > 1 && !created ? (
                  <button
                    data-appmcp-hint="Remove this project output"
                    type="button"
                    aria-label={tp("newForm.removeOutput", { index: index + 1 })}
                    onClick={() => {
                      if (index === 0) setOutputEdited(true);
                      setOutputs((prev) => prev.filter((_t, i) => i !== index));
                    }}
                    className="rounded-xl border border-[var(--color-border)] px-3 text-sm text-[var(--color-muted)]"
                  >
                    ×
                  </button>
                ) : null}
              </div>
            ))}
            {fieldErrors.outputs ? (
              <span role="alert" className="text-xs text-[var(--color-danger)]">
                {fieldErrors.outputs}
              </span>
            ) : null}
            {!created ? (
              <button
                data-appmcp-hint="Add another project output"
                type="button"
                onClick={() => setOutputs((prev) => [...prev, ""])}
                className="self-start text-xs text-[var(--color-muted)] hover:text-[var(--color-text)]"
              >
                {tp("newForm.addOutput")}
              </button>
            ) : null}
          </div>
        </div>

        <CategoryPicker
          id="new-project-category"
          label={tp("newForm.categoryLabel")}
          categories={categories.categories}
          value={categoryId}
          onChange={setCategoryId}
          disabled={created || (categories.loading && categories.categories.length === 0)}
        />

        <div data-component="OptionalInputsSection" className="flex flex-col gap-3">
          <button
            data-appmcp-hint="Show or hide optional files, memories and links"
            type="button"
            aria-expanded={inputsOpen}
            onClick={() => {
              setInputsMounted(true);
              setInputsOpen((open) => !open);
            }}
            className="self-start rounded-xl border border-dashed border-[var(--color-border)] px-3.5 py-2 text-left text-xs text-[var(--color-muted)] transition-colors hover:border-[var(--color-accent)] hover:text-[var(--color-text)]"
          >
            {inputsOpen
              ? tp("newForm.hideInputs")
              : summaryText
                ? `${tp("newForm.addInputs")} · ${summaryText}`
                : tp("newForm.addInputs")}
          </button>

          {inputsMounted ? (
            <div
              data-component="OptionalInputsPanel"
              hidden={!inputsOpen}
              className={
                inputsOpen
                  ? "flex flex-col gap-4 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/40 p-4"
                  : "hidden"
              }
            >
              <section className="flex flex-col gap-2">
                <h3 className="text-sm font-medium">{tp("newForm.filesHeading")}</h3>
                {!created ? (
                  <FileDropZone
                    hint={tp("newForm.dropFilesHint")}
                    onFiles={(picked) => queue.add(picked)}
                  />
                ) : null}
                <p className="text-xs text-[var(--color-muted)]">
                  {tp("newForm.filesRoleHelp", {
                    roles: FILE_ROLES.map((r) => r.label.toLowerCase()).join(" or a "),
                  })}
                </p>
                <FileQueueList
                  items={queue.items}
                  onRole={!created ? queue.setRole : undefined}
                  onRemove={!created ? queue.remove : undefined}
                  onRetry={createdSlug ? (id) => void queue.retry(id, createdSlug) : undefined}
                  waitingCopy={tp("newForm.uploadWhenCreated")}
                />
              </section>

              <section className="flex flex-col gap-2">
                <h3 className="text-sm font-medium">{tp("newForm.memoryHeading")}</h3>
                <p className="-mt-1 text-xs text-[var(--color-muted)]">{tp("newForm.memoryHelp")}</p>
                {!created ? (
                  <MemoryPicker
                    suggestFrom={suggestionQuery(goalText, goalText)}
                    selected={memories}
                    fetchImpl={memoryFetch}
                    onToggle={(row, checked) => {
                      setMemories((prev) => {
                        const next = new Map(prev);
                        if (checked) next.set(row.id, row);
                        else next.delete(row.id);
                        return next;
                      });
                    }}
                  />
                ) : null}
              </section>

              <section className="flex flex-col gap-2">
                <h3 className="text-sm font-medium">{tp("newForm.linksHeading")}</h3>
                {entries.length > 0 ? (
                  <ul className="flex flex-col gap-1.5">
                    {entries.map((entry) => {
                      const status = pointerStatus[entry.id] ?? "waiting";
                      return (
                        <li
                          key={entry.id}
                          data-status={status}
                          className="flex items-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm"
                        >
                          <span className="min-w-0 flex-1 truncate">{entry.label}</span>
                          {status === "done" ? (
                            <span className="text-xs text-[var(--color-success)]">✓</span>
                          ) : status === "failed" ? (
                            <span className="text-xs text-[var(--color-danger)]">
                              ✗ {tp("newForm.pointerFailed")}
                            </span>
                          ) : status === "sending" ? (
                            <span className="text-xs text-[var(--color-muted)]">
                              {tp("newForm.pointerSending")}
                            </span>
                          ) : null}
                          {!created ? (
                            <button
                              data-appmcp-hint="Remove this link or note"
                              type="button"
                              aria-label={tp("newForm.removeEntry", { label: entry.label })}
                              onClick={() =>
                                setEntries((prev) => prev.filter((e) => e.id !== entry.id))
                              }
                              className="text-[var(--color-muted)]"
                            >
                              ×
                            </button>
                          ) : null}
                        </li>
                      );
                    })}
                  </ul>
                ) : null}
                {!created ? (
                  <LinkNoteInput
                    onAdd={(entry) => {
                      setEntries((prev) =>
                        prev.some((e) => e.kind === entry.kind && e.ref === entry.ref)
                          ? prev
                          : [...prev, { ...entry, id: newIdempotencyKey() }],
                      );
                    }}
                  />
                ) : null}
              </section>

              {created && memories.size > 0 ? (
                <ul className="flex flex-col gap-1">
                  {pointers
                    .filter((p) => p.id.startsWith("memory:"))
                    .map((p) => {
                      const status = pointerStatus[p.id] ?? "waiting";
                      return (
                        <li key={p.id} data-status={status} className="text-xs">
                          <span className="text-[var(--color-muted)]">{p.kindLabel}:</span>{" "}
                          {p.title}
                          {status === "done" ? (
                            <span className="text-[var(--color-success)]"> ✓</span>
                          ) : status === "failed" ? (
                            <span className="text-[var(--color-danger)]">
                              {" "}
                              ✗ {tp("newForm.pointerFailed")}
                            </span>
                          ) : status === "sending" ? (
                            <span className="text-[var(--color-muted)]">
                              {" "}
                              {tp("newForm.pointerSending")}
                            </span>
                          ) : null}
                        </li>
                      );
                    })}
                </ul>
              ) : null}
            </div>
          ) : null}
        </div>

        {partial && createdSlug ? (
          <div
            role="alert"
            data-component="WizardPartialInputs"
            className="flex flex-col gap-2 rounded-xl border border-[var(--color-danger)]/50 p-3 text-sm"
          >
            <p>{tp("newForm.partialInputsBody")}</p>
            <ActionButton
              data-appmcp-hint="Continue to the created project without failed inputs"
              busy={finishing}
              pendingLabel={tp("newForm.opening")}
              disabled={busy}
              onClick={() => void finishOnce(createdSlug)}
              className="self-start text-xs underline disabled:opacity-50"
            >
              {tp("newForm.goWithoutInputs")}
            </ActionButton>
          </div>
        ) : null}

        {error ? (
          <p role="alert" className="text-sm text-[var(--color-danger)]">
            {error}
          </p>
        ) : null}

        {/* Sticky footer: stays above the floating launcher on phones. */}
        <div
          data-component="WizardFooter"
          className="sticky bottom-[calc(var(--coral-clearance)+var(--safe-bottom))] z-10 -mx-4 -mb-4 flex flex-wrap items-center justify-end gap-2 rounded-b-2xl border-t border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-3 sm:-mx-6 sm:-mb-6 sm:px-6 lg:bottom-0"
        >
          {!created ? (
            <button
              data-appmcp-hint="Cancel creating a project and return to Projects"
              type="button"
              disabled={busy}
              onClick={handleCancel}
              className="rounded-xl border border-[var(--color-border)] px-4 py-2 text-sm disabled:opacity-50"
            >
              {tp("newForm.cancel")}
            </button>
          ) : null}
          <ActionButton
            data-appmcp-hint="Create the project and start clarifying questions"
            type="button"
            busy={busy}
            pendingLabel={pendingLabel}
            onClick={() => void submit()}
            className="rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-50"
          >
            {primaryLabel}
          </ActionButton>
        </div>
      </form>
      {discard.dialog}
    </BusyRegion>
  );
}

/**
 * While the form holds unsaved answers: in-app links ask before leaving
 * (the shell Back, breadcrumbs, the top bar) and a reload or tab close gets
 * the browser's own prompt.
 */
function useUnsavedGuard(active: boolean, confirmLeave: () => Promise<boolean>) {
  const router = useRouter();
  const confirmRef = useRef(confirmLeave);
  useEffect(() => {
    confirmRef.current = confirmLeave;
  });
  useEffect(() => {
    if (!active) return;
    const onClick = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0) return;
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const anchor = (event.target as Element | null)?.closest?.("a[href]");
      if (!(anchor instanceof HTMLAnchorElement) || anchor.target === "_blank") return;
      const url = new URL(anchor.href, window.location.href);
      if (url.origin !== window.location.origin) return;
      if (url.pathname === window.location.pathname && url.search === window.location.search) return;
      event.preventDefault();
      event.stopPropagation();
      void confirmRef.current().then((ok) => {
        if (ok) router.push(`${url.pathname}${url.search}${url.hash}`);
      });
    };
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    document.addEventListener("click", onClick, true);
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => {
      document.removeEventListener("click", onClick, true);
      window.removeEventListener("beforeunload", onBeforeUnload);
    };
  }, [active, router]);
}

interface CreateAnswer {
  slug?: string;
  detail?: unknown;
  error?: string;
  missing?: unknown;
}
