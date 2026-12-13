"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { MemoryMap } from "@/components/memory/MemoryMap";
import { ActionButton } from "@/components/ui/ActionButton";
import { Maximizable, MaximizeToggle } from "@/components/ui/Maximizable";
import { Spinner } from "@/components/ui/Spinner";
import { XIcon } from "@/components/ui/icons";
import { useAction } from "@/lib/use-action";
import type {
  MemoryProjection,
  MemoryProjectionPoint,
  MemoryQueryPlacement,
} from "@/types";

export const PROJECT_CHAT_MEMORY_KEY = "aquarium.projects.chatMemoryOpen";

function describeFailure(status: number): string {
  if (status === 403) return "Your role can't open memory maps.";
  if (status === 429) return "One placement every few seconds — try again shortly.";
  return "The memory map couldn't be loaded. Try again later.";
}

/**
 * Collapsible project-scoped Memory Map embedded inside the left side of the
 * Project chat panel. Shows the same 2-D MemoryMap, intent-signals toggle, and
 * query placement as `/memory`, filtered to `scope=project:<projectId>`
 * (project-filed memories, project document chunks, and memories linked to the
 * project).
 */
export function ProjectMemoryGraphPane({
  projectId,
  onClose,
  fetchImpl,
}: {
  projectId: string;
  onClose: () => void;
  fetchImpl?: typeof fetch;
}) {
  const scope = `project:${projectId}`;
  const [showSignals, setShowSignals] = useState(false);
  const fetchKey = `${scope}|${showSignals ? "1" : "0"}`;
  const [loaded, setLoaded] = useState<{
    key: string;
    projection: MemoryProjection | null;
    error: string | null;
  }>({ key: "", projection: null, error: null });

  const [queryText, setQueryText] = useState("");
  const [queryResult, setQueryResult] = useState<MemoryQueryPlacement | null>(null);
  const [queryLoading, setQueryLoading] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const doFetch = fetchImpl ?? globalThis.fetch;
    const sp = new URLSearchParams({ scope });
    if (showSignals) sp.set("signals", "true");
    (async () => {
      try {
        const res = await doFetch(`/api/memory/projection?${sp.toString()}`);
        if (!res.ok) {
          if (!cancelled) {
            setLoaded({ key: fetchKey, projection: null, error: describeFailure(res.status) });
          }
          return;
        }
        const data: MemoryProjection = await res.json();
        if (!cancelled) setLoaded({ key: fetchKey, projection: data, error: null });
      } catch {
        if (!cancelled) {
          setLoaded({
            key: fetchKey,
            projection: null,
            error: "The memory map couldn't be loaded. Try again later.",
          });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [scope, showSignals, fetchKey, fetchImpl]);

  const loading = loaded.key !== fetchKey;
  const projection = loading ? null : loaded.projection;
  const error = loading ? null : loaded.error;

  const placeQuery = useCallback(async () => {
    const trimmed = queryText.trim();
    if (!trimmed) return;
    const doFetch = fetchImpl ?? globalThis.fetch;
    setQueryLoading(true);
    setQueryError(null);
    try {
      const res = await doFetch("/api/memory/query", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          text: trimmed,
          scope,
          ...(showSignals ? { signals: true } : {}),
        }),
      });
      if (!res.ok) {
        setQueryError(describeFailure(res.status));
        return;
      }
      const data: MemoryQueryPlacement = await res.json();
      setQueryResult(data);
    } catch {
      setQueryError("Couldn't reach the AI layer.");
    } finally {
      setQueryLoading(false);
    }
  }, [queryText, scope, showSignals, fetchImpl]);
  const place = useAction(placeQuery);

  const pointById = useMemo(() => {
    const map = new Map<string, MemoryProjectionPoint>();
    for (const pt of projection?.points ?? []) {
      map.set(pt.id, pt);
    }
    return map;
  }, [projection]);

  const count = projection ? (projection.total_points ?? projection.points.length) : null;

  return (
    <Maximizable
      title="Project memory map"
      className="flex min-h-0 flex-1 flex-col bg-[var(--color-surface)]"
    >
      <div
        data-component="ProjectMemoryGraphPane"
        className="flex min-h-0 flex-1 flex-col overflow-hidden"
      >
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--color-border)] px-3 py-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="truncate text-[11px] font-semibold uppercase tracking-[0.06em] text-[var(--color-muted)]">
              Memory map
            </span>
            {count !== null ? (
              <span className="rounded-full bg-[var(--color-surface-2)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--color-fg)]">
                {count}
              </span>
            ) : null}
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <MaximizeToggle />
            <button
              type="button"
              data-action="close-project-memory-map"
              data-appmcp-hint="Collapse the project memory map"
              aria-label="Collapse project memory map"
              onClick={onClose}
              className="inline-flex h-6 w-6 items-center justify-center rounded-md text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)]"
            >
              <XIcon size={14} />
            </button>
          </div>
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3">
          <label className="flex items-center gap-2 text-xs text-[var(--color-muted)]">
            <input
              type="checkbox"
              data-component="ProjectMemorySignalsToggle"
              data-appmcp-hint="Show or hide intent signals (one per chat message) on this project's memory map"
              checked={showSignals}
              onChange={(e) => {
                setShowSignals(e.target.checked);
                setQueryResult(null);
              }}
            />
            Show intent signals
          </label>

          {loading ? (
            <div
              data-component="ProjectMemoryGraphLoading"
              className="h-48 animate-pulse rounded-2xl border border-[var(--color-border)] bg-[var(--color-bg)]"
            />
          ) : error ? (
            <p
              data-component="ProjectMemoryGraphError"
              className="text-xs text-[var(--color-muted)]"
            >
              {error}
            </p>
          ) : !projection || projection.points.length === 0 ? (
            <p
              data-component="ProjectMemoryGraphEmpty"
              className="text-xs text-[var(--color-muted)]"
            >
              Nothing is mapped for this project yet. Memories filed under this
              project, its documents, and linked memories appear here after the
              nightly map refresh.
            </p>
          ) : (
            <>
              <MemoryMap
                projection={projection}
                queryResult={queryResult}
                showLegendButton
                fullWidth
              />

              <div className="space-y-2">
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={queryText}
                    onChange={(e) => setQueryText(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void place.run();
                    }}
                    placeholder="Place a query on the map…"
                    aria-label="Place a query on this project's memory map"
                    data-appmcp-hint="Enter text to place a query on this project's memory map and highlight nearest items"
                    className="min-w-0 flex-1 rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-2.5 py-1.5 text-xs text-[var(--color-fg)]"
                  />
                  <ActionButton
                    onAction={() => place.run()}
                    disabled={queryLoading || !queryText.trim()}
                    data-appmcp-hint="Place the typed query on this project's memory map"
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-[var(--color-accent)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-accent-fg)] disabled:opacity-40"
                  >
                    {queryLoading ? (
                      <>
                        <Spinner />
                        <span className="sr-only">Placing your query…</span>
                      </>
                    ) : (
                      "Place"
                    )}
                  </ActionButton>
                </div>

                {queryError ? (
                  <p
                    data-component="ProjectMemoryQueryError"
                    className="text-xs text-[var(--color-accent)]"
                  >
                    {queryError}
                  </p>
                ) : null}

                {queryResult ? (
                  <div
                    data-component="ProjectMemoryQueryResult"
                    className="space-y-1.5 rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] p-2 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-[var(--color-fg)]">
                        {queryResult.degraded ? "Nearest by meaning" : "Nearest on map"}
                      </span>
                      <button
                        type="button"
                        data-appmcp-hint="Clear the placed query from the project memory map"
                        onClick={() => setQueryResult(null)}
                        className="text-[var(--color-muted)] underline hover:text-[var(--color-fg)]"
                      >
                        Clear
                      </button>
                    </div>
                    {queryResult.nearest.length === 0 ? (
                      <p className="text-[var(--color-muted)]">No nearby items in this project.</p>
                    ) : (
                      <ul className="space-y-1">
                        {queryResult.nearest.map((n) => {
                          const pt = pointById.get(n.id);
                          return (
                            <li
                              key={n.id}
                              className="flex items-start justify-between gap-2 text-[var(--color-fg)]"
                            >
                              <span className="line-clamp-2 min-w-0 flex-1">
                                {pt?.label || pt?.document_title || pt?.topic || n.id.slice(0, 8)}
                              </span>
                              <span className="shrink-0 tabular-nums text-[var(--color-muted)]">
                                {n.score.toFixed(2)}
                              </span>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>
                ) : null}
              </div>
            </>
          )}
        </div>
      </div>
    </Maximizable>
  );
}
