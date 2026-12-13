"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useRefresh } from "@/components/ui/useRefresh";
import type { ProjectPlaybookDraftState } from "@/types";

export const PLAN_DRAFT_POLL_MS = 2000;

export interface PlanDraftHandle {
  status: ProjectPlaybookDraftState["status"];
  detail: string | null;
  startedAt: number | null;
  rev: number | null;
  reload: () => void;
}

/**
 * Watches `GET /api/projects/:slug/playbook/draft`: checks on mount (and
 * whenever `version` changes), polls while the agent is writing a plan, and
 * calls `router.refresh()` once the draft finishes so the new revision
 * appears without a manual page reload.
 */
export function usePlanDraftState(
  slug: string,
  {
    enabled = true,
    version,
    knownRevs,
    pollMs = PLAN_DRAFT_POLL_MS,
    fetchImpl,
  }: {
    enabled?: boolean;
    version?: unknown;
    /** Revision numbers already present in the rendered playbook; if a completed draft rev is missing, refresh once. */
    knownRevs?: number[];
    pollMs?: number;
    fetchImpl?: typeof fetch;
  } = {},
): PlanDraftHandle {
  const [state, setState] = useState<ProjectPlaybookDraftState>({ status: "idle" });
  const [reloads, setReloads] = useState(0);
  const { refresh } = useRefresh();
  const seenRunningRef = useRef(false);
  const refreshedRevRef = useRef<number | null>(null);
  const hasKnownRevs = knownRevs !== undefined;
  const knownRevsKey = knownRevs ? knownRevs.join(",") : "";
  const path = `/api/projects/${encodeURIComponent(slug)}/playbook/draft`;

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const doFetch = fetchImpl ?? fetch;
    const knownSet = hasKnownRevs
      ? new Set(knownRevsKey ? knownRevsKey.split(",").map(Number) : [])
      : null;

    const poll = async () => {
      try {
        const res = await doFetch(path, { cache: "no-store" });
        if (cancelled) return;
        if (!res.ok) {
          setState({ status: "idle" });
          return;
        }
        const data = (await res.json().catch(() => ({}))) as ProjectPlaybookDraftState;
        if (cancelled || !data || typeof data.status !== "string") return;
        if (data.status === "running") {
          seenRunningRef.current = true;
          setState(data);
          timer = setTimeout(() => void poll(), pollMs);
          return;
        }
        if (seenRunningRef.current) {
          seenRunningRef.current = false;
          setState(data);
          if (data.status === "done") {
            if (typeof data.rev === "number") refreshedRevRef.current = data.rev;
            refresh();
          }
        } else if (
          data.status === "done" &&
          typeof data.rev === "number" &&
          knownSet != null &&
          !knownSet.has(data.rev) &&
          refreshedRevRef.current !== data.rev
        ) {
          refreshedRevRef.current = data.rev;
          setState(data);
          refresh();
        } else {
          setState({ status: "idle" });
        }
      } catch {
        if (!cancelled) setState({ status: "idle" });
      }
    };

    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [enabled, fetchImpl, hasKnownRevs, knownRevsKey, path, pollMs, refresh, reloads, version]);

  const reload = useCallback(() => setReloads((n) => n + 1), []);

  return {
    status: state.status,
    detail: state.detail ?? null,
    startedAt: state.started_at ?? null,
    rev: typeof state.rev === "number" ? state.rev : null,
    reload,
  };
}
