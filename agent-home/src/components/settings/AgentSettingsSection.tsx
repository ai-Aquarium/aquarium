"use client";

import { useState } from "react";

import { BusyRegion } from "@/components/ui/BusyRegion";
import { Spinner } from "@/components/ui/Spinner";
import type { AgentSettingsResponse } from "@/types";

/**
 * The agent iteration budget (`agent.max_turns`): how many model calls one
 * agent run — a chat message, a cron job, a project card — may make before it
 * stops mid-task. A run reads it when it starts, so the section says an edit
 * reaches the next run rather than implying it is live.
 *
 * Arrives as a prop from the server-rendered page, like the entity goal.
 */
export function AgentSettingsSection({
  settings,
  readOnly = false,
}: {
  settings: AgentSettingsResponse | null;
  readOnly?: boolean;
}) {
  const [current, setCurrent] = useState(settings);
  const [value, setValue] = useState(settings ? String(settings.max_turns) : "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const parsed = Number(value);
  const valid =
    current !== null &&
    Number.isInteger(parsed) &&
    parsed >= current.min &&
    parsed <= current.max;
  const locked = readOnly || current?.managed === true;
  const invalidMessage =
    current !== null && !locked && !valid
      ? `Enter a whole number from ${current.min} to ${current.max}.`
      : null;

  async function save() {
    if (!valid || saving) return;
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const res = await fetch("/api/agent-settings", {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ max_turns: parsed }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string };
        throw new Error(body.detail ?? "Could not save the iteration limit.");
      }
      const body = (await res.json()) as AgentSettingsResponse;
      setCurrent(body);
      setValue(String(body.max_turns));
      setSaved(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not save the iteration limit.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <section data-component="AgentSettingsSection" data-section="agent-settings">
      <h2 className="text-sm font-semibold">Iteration limit</h2>
      <p className="mb-3 text-xs text-[var(--color-muted)]">
        The most model calls one agent run — a chat message, a scheduled job or
        a project card — may make before it stops mid-task. Higher limits let
        long tasks finish but cost more when a task gets stuck. Changes apply
        from the next run — one already running keeps the limit it started with.
      </p>

      <BusyRegion busy={saving} label="Saving the iteration limit…">
        {current === null ? (
          <p className="text-xs text-[var(--color-muted)]">
            The agent settings could not be loaded on this install.
          </p>
        ) : (
          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-3">
              <input
                type="number"
                inputMode="numeric"
                min={current.min}
                max={current.max}
                step={1}
                value={value}
                disabled={locked}
                onChange={(e) => {
                  setValue(e.target.value);
                  setSaved(false);
                }}
                aria-label="Iteration limit"
                aria-invalid={invalidMessage !== null}
                aria-describedby={invalidMessage ? "iteration-limit-error" : undefined}
                className="w-32 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm text-[var(--color-fg)]"
              />
              <span className="text-xs text-[var(--color-muted)]">
                Default {current.default_max_turns} · allowed {current.min}–
                {current.max}
              </span>
            </div>
            {invalidMessage ? (
              <p id="iteration-limit-error" role="alert" className="text-xs text-red-300">
                {invalidMessage}
              </p>
            ) : null}
            {current.managed ? (
              <p className="text-xs text-[var(--color-muted)]">
                This limit is set by your administrator and cannot be changed here.
              </p>
            ) : readOnly ? (
              <p className="text-xs text-[var(--color-muted)]">
                Only the owner can change the iteration limit.
              </p>
            ) : (
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => void save()}
                  disabled={
                    saving || !valid || parsed === current.max_turns
                  }
                  className="shrink-0 rounded-lg bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-[var(--color-accent-fg)] disabled:opacity-60"
                >
                  {saving ? (
                    <span className="inline-flex items-center gap-2">
                      <Spinner />
                      Saving…
                    </span>
                  ) : (
                    "Save limit"
                  )}
                </button>
                {saved ? (
                  <span className="text-xs text-[var(--color-muted)]">
                    Saved. The next run will use {current.max_turns}.
                  </span>
                ) : null}
              </div>
            )}
            {error ? (
              <p className="rounded-lg bg-[var(--color-surface-2)] px-3 py-2 text-xs text-red-300">
                {error}
              </p>
            ) : null}
          </div>
        )}
      </BusyRegion>
    </section>
  );
}
