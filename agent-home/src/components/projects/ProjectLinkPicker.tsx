"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { IDEMPOTENCY_HEADER, newIdempotencyKey } from "@/components/projects/useProjectAction";
import { AppKindIcon, AppKindPill } from "@/components/tools/AppKindBadge";
import { useT } from "@/i18n/client";
import { useAction } from "@/lib/use-action";
import type { PickerLinkResponse, PickerOptionsResponse, PickerProjectOption } from "@/types";

type LoadState =
  | { status: "loading" }
  | { status: "invalid"; detail: string }
  | { status: "not_allowed"; detail: string }
  | { status: "error"; detail: string }
  | { status: "ready"; data: PickerOptionsResponse };

/**
 * Validate a same-origin return URL client-side before offering "Cancel & return"
 * (mirrors backend `validate_picker_return_url` to prevent open redirects).
 */
export function isSafeAppReturnUrl(returnUrl: string, appSlug: string): boolean {
  const raw = returnUrl.trim();
  const slug = appSlug.trim();
  if (!raw || !slug || !raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) {
    return false;
  }
  for (let i = 0; i < raw.length; i += 1) {
    const code = raw.charCodeAt(i);
    if (code < 32 || code === 127) return false;
  }
  try {
    const parsed = new URL(raw, "https://aquarium.local");
    if (parsed.origin !== "https://aquarium.local") return false;
    const p = parsed.pathname;
    const prefixes = [`/apps/${slug}`, `/apps-dev/${slug}`];
    return prefixes.some((prefix) => p === prefix || p.startsWith(`${prefix}/`));
  } catch {
    return false;
  }
}

/**
 * Agent-home Project Picker (`/link-project`) per Figma frames 258-459 / 258-550 / 258-640 / 258-685.
 * Responsive at 390px mobile and 1280px desktop.
 */
export function ProjectLinkPicker({
  app,
  item,
  name,
  returnUrl,
  initialData,
  fetchImpl = fetch,
  onNavigate = (url: string) => {
    window.location.assign(url);
  },
}: {
  app: string;
  item: string;
  name: string;
  returnUrl: string;
  /** Optional preloaded state for deterministic tests/screenshots. */
  initialData?: PickerOptionsResponse | null;
  fetchImpl?: typeof fetch;
  onNavigate?: (url: string) => void;
}) {
  const t = useT("tools");
  const cleanApp = app.trim();
  const cleanItem = item.trim();
  const cleanName = (name || item).trim();
  const cleanReturn = returnUrl.trim();
  const returnSafe = isSafeAppReturnUrl(cleanReturn, cleanApp);

  const [loadState, setLoadState] = useState<LoadState>(() => {
    if (!cleanApp || !cleanItem || !cleanReturn || !returnSafe) {
      return { status: "invalid", detail: t("picker.invalidParamsBody") };
    }
    if (initialData) return { status: "ready", data: initialData };
    return { status: "loading" };
  });

  const [query, setQuery] = useState("");
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [commitError, setCommitError] = useState<string | null>(null);
  const idempotencyKeysRef = useRef<Map<string, string>>(new Map());

  const fetchOptions = useCallback(async (): Promise<LoadState> => {
    if (!cleanApp || !cleanItem || !cleanReturn || !returnSafe) {
      return { status: "invalid", detail: t("picker.invalidParamsBody") };
    }
    try {
      const qs = new URLSearchParams({
        app: cleanApp,
        item: cleanItem,
        name: cleanName,
        return: cleanReturn,
      });
      const res = await fetchImpl(`/api/app-link/options?${qs.toString()}`, {
        cache: "no-store",
      });
      const body = (await res.json().catch(() => ({}))) as Partial<PickerOptionsResponse> & {
        detail?: string;
      };
      if (res.status === 403) {
        return {
          status: "not_allowed",
          detail: body.detail || t("picker.notAllowedBody", { app: cleanApp }),
        };
      }
      if (res.status === 400) {
        return {
          status: "invalid",
          detail: body.detail || t("picker.invalidParamsBody"),
        };
      }
      if (!res.ok || !body.app || !Array.isArray(body.projects)) {
        return {
          status: "error",
          detail: body.detail || t("picker.errorBody"),
        };
      }
      return { status: "ready", data: body as PickerOptionsResponse };
    } catch {
      return { status: "error", detail: t("picker.errorBody") };
    }
  }, [cleanApp, cleanItem, cleanName, cleanReturn, returnSafe, fetchImpl, t]);

  const loadOptions = useCallback(async () => {
    setLoadState({ status: "loading" });
    setCommitError(null);
    const next = await fetchOptions();
    setLoadState(next);
  }, [fetchOptions]);

  useEffect(() => {
    if (initialData) return;
    if (!cleanApp || !cleanItem || !cleanReturn || !returnSafe) return;
    let cancelled = false;
    void fetchOptions().then((next) => {
      if (!cancelled) setLoadState(next);
    });
    return () => {
      cancelled = true;
    };
  }, [initialData, cleanApp, cleanItem, cleanReturn, returnSafe, fetchOptions]);

  const commitAction = useAction(
    async (action: "create_and_link" | "link", projectSlug?: string) => {
      const attemptSlot = action === "create_and_link" ? "create" : `link:${projectSlug ?? ""}`;
      setBusyKey(attemptSlot);
      setCommitError(null);
      let idempotencyKey = idempotencyKeysRef.current.get(attemptSlot);
      if (!idempotencyKey) {
        idempotencyKey = newIdempotencyKey();
        idempotencyKeysRef.current.set(attemptSlot, idempotencyKey);
      }
      try {
        const res = await fetchImpl("/api/app-link", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            [IDEMPOTENCY_HEADER]: idempotencyKey,
          },
          body: JSON.stringify({
            action,
            app: cleanApp,
            item_id: cleanItem,
            item_name: cleanName,
            project_slug: projectSlug,
            return_url: cleanReturn,
          }),
        });
        const body = (await res.json().catch(() => ({}))) as Partial<PickerLinkResponse> & {
          detail?: string;
        };
        if (res.status === 403) {
          setLoadState({
            status: "not_allowed",
            detail: body.detail || t("picker.notAllowedBody", { app: cleanApp }),
          });
          return;
        }
        if (!res.ok || !body.return_url) {
          setCommitError(body.detail || t("picker.errorBody"));
          return;
        }
        onNavigate(body.return_url);
      } catch {
        setCommitError(t("picker.errorBody"));
      } finally {
        setBusyKey(null);
      }
    },
  );

  const commit = (action: "create_and_link" | "link", projectSlug?: string) =>
    commitAction.run(action, projectSlug);

  const appDisplayName =
    loadState.status === "ready" ? loadState.data.app.display_name || cleanApp : cleanApp;

  const canCreate = loadState.status === "ready" && loadState.data.can_create !== false;

  const projects = useMemo(
    () => (loadState.status === "ready" ? loadState.data.projects : []),
    [loadState],
  );

  const filteredProjects = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter((p) =>
      [p.name, p.slug, p.goal, p.short_ref ?? ""].join(" ").toLowerCase().includes(q),
    );
  }, [projects, query]);

  const runSummary = (p: PickerProjectOption) => {
    if (p.run_count === 0) return t("picker.noRunsYet");
    if (p.run_count === 1) return t("picker.runsCountOne");
    return t("picker.runsCount", { count: p.run_count });
  };

  return (
    <main
      data-component="ProjectLinkPicker"
      className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-6 sm:py-10"
    >
      <div className="flex flex-col gap-4 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:p-6">
        {/* Header naming the app & item */}
        {cleanApp ? (
          <div className="flex items-start gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 p-3.5">
            <AppKindIcon
              name={cleanApp}
              displayName={appDisplayName}
              kind="internal"
              size={40}
            />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-sm font-semibold text-[var(--color-fg)] sm:text-base">
                  {t("picker.linkingHeader", { item: cleanName || cleanItem, app: appDisplayName })}
                </h1>
                <AppKindPill kind="internal" />
              </div>
              <p className="mt-1 text-xs text-[var(--color-muted)]">{t("picker.sandboxHint")}</p>
            </div>
          </div>
        ) : null}

        {/* Loading state */}
        {loadState.status === "loading" ? (
          <div className="flex flex-col gap-3 py-4" role="status" aria-live="polite">
            <div className="h-16 animate-pulse rounded-xl bg-[var(--color-surface-2)]" />
            <div className="h-11 animate-pulse rounded-xl bg-[var(--color-surface-2)]" />
            <div className="h-14 animate-pulse rounded-xl bg-[var(--color-surface-2)]" />
          </div>
        ) : null}

        {/* Invalid params state */}
        {loadState.status === "invalid" ? (
          <div
            data-testid="picker-invalid-state"
            role="alert"
            className="flex flex-col gap-3 rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 p-4"
          >
            <h2 className="text-sm font-semibold text-[var(--color-danger)]">
              {t("picker.invalidParamsTitle")}
            </h2>
            <p className="text-xs text-[var(--color-fg)]">{loadState.detail}</p>
            <div>
              <Link
                href="/tools"
                data-appmcp-hint="Go back to Tools"
                className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 text-sm font-medium text-[var(--color-fg)]"
              >
                {t("picker.backToTools")}
              </Link>
            </div>
          </div>
        ) : null}

        {/* Not-allowed state */}
        {loadState.status === "not_allowed" ? (
          <div
            data-testid="picker-not-allowed-state"
            role="alert"
            className="flex flex-col gap-3 rounded-xl border border-[var(--color-warn)]/40 bg-[var(--color-attention-bg)] p-4"
          >
            <h2 className="text-sm font-semibold text-[var(--color-warn-text)]">
              {t("picker.notAllowedTitle")}
            </h2>
            <p className="text-xs text-[var(--color-fg)]">{loadState.detail}</p>
            <div className="flex flex-wrap gap-2">
              {returnSafe ? (
                <button
                  type="button"
                  data-action="cancel-return"
                  data-appmcp-hint="Return to app without linking"
                  onClick={() => onNavigate(cleanReturn)}
                  className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 text-sm font-medium text-[var(--color-fg)]"
                >
                  {t("picker.returnToApp", { app: appDisplayName })}
                </button>
              ) : null}
              <Link
                href="/tools"
                data-appmcp-hint="Go back to Tools"
                className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 text-sm font-medium text-[var(--color-fg)]"
              >
                {t("picker.backToTools")}
              </Link>
            </div>
          </div>
        ) : null}

        {/* Load error state */}
        {loadState.status === "error" ? (
          <div
            data-testid="picker-error-state"
            role="alert"
            className="flex flex-col gap-3 rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 p-4"
          >
            <h2 className="text-sm font-semibold text-[var(--color-danger)]">
              {t("picker.errorTitle")}
            </h2>
            <p className="text-xs text-[var(--color-fg)]">{loadState.detail}</p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                data-action="retry-load"
                data-appmcp-hint="Retry loading Aquarium Projects"
                onClick={() => void loadOptions()}
                className="inline-flex min-h-[44px] items-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)]"
              >
                {t("picker.tryAgain")}
              </button>
              {returnSafe ? (
                <button
                  type="button"
                  data-action="cancel-return"
                  data-appmcp-hint="Return to app without linking"
                  onClick={() => onNavigate(cleanReturn)}
                  className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 text-sm font-medium text-[var(--color-fg)]"
                >
                  {t("picker.returnToApp", { app: appDisplayName })}
                </button>
              ) : null}
            </div>
          </div>
        ) : null}

        {/* Ready state */}
        {loadState.status === "ready" ? (
          <>
            {commitError ? (
              <div
                data-testid="picker-commit-error"
                role="alert"
                className="rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-3.5 py-2.5 text-xs text-[var(--color-danger)]"
              >
                {commitError}
              </div>
            ) : null}

            {/* Empty state: no linkable projects yet */}
            {projects.length === 0 ? (
              <div
                data-testid="picker-empty-state"
                className="flex flex-col items-center gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/50 p-6 text-center"
              >
                <h2 className="text-sm font-semibold text-[var(--color-fg)]">
                  {t("picker.emptyTitle")}
                </h2>
                <p className="max-w-md text-xs text-[var(--color-muted)]">
                  {t("picker.emptyBody", { item: cleanName, app: appDisplayName })}
                </p>
                {canCreate ? (
                  <button
                    type="button"
                    disabled={busyKey !== null}
                    data-action="create-and-link"
                    data-appmcp-hint={`Create Aquarium Project ${cleanName} and link it`}
                    onClick={() => void commit("create_and_link")}
                    className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-5 text-sm font-semibold text-[var(--color-accent-fg)] disabled:opacity-60"
                  >
                    {busyKey === "create"
                      ? t("picker.creating")
                      : `+ ${t("picker.emptyCreateAction", { item: cleanName })}`}
                  </button>
                ) : null}
              </div>
            ) : (
              <>
                {/* Create & link banner */}
                {canCreate ? (
                  <div className="flex flex-col justify-between gap-3 rounded-xl border border-[var(--color-accent)]/50 bg-[var(--color-accent)]/10 p-4 sm:flex-row sm:items-center">
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-[var(--color-fg)]">
                        {t("picker.createTitle", { item: cleanName })}
                      </p>
                      <p className="mt-0.5 text-xs text-[var(--color-muted)]">
                        {t("picker.createSubtitle", { app: appDisplayName, item: cleanName })}
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={busyKey !== null}
                      data-action="create-and-link"
                      data-appmcp-hint={`Create new project ${cleanName} and link`}
                      onClick={() => void commit("create_and_link")}
                      className="inline-flex min-h-[44px] shrink-0 items-center justify-center rounded-xl bg-[var(--color-accent)] px-4 text-sm font-semibold text-[var(--color-accent-fg)] disabled:opacity-60"
                    >
                      {busyKey === "create" ? t("picker.creating") : `+ ${t("picker.createAction")}`}
                    </button>
                  </div>
                ) : null}

                {/* Search box */}
                <div className="relative">
                  <input
                    type="search"
                    data-appmcp-hint="Search Aquarium Projects to link"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={t("picker.searchPlaceholder")}
                    aria-label={t("picker.searchPlaceholder")}
                    className="min-h-[44px] w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 text-sm text-[var(--color-fg)] placeholder:text-[var(--color-muted)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"
                  />
                </div>

                {/* No search results state */}
                {filteredProjects.length === 0 ? (
                  <div
                    data-testid="picker-no-results-state"
                    className="flex flex-col items-center gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/50 p-6 text-center"
                  >
                    <h2 className="text-sm font-semibold text-[var(--color-fg)]">
                      {t("picker.noResultsTitle", { query: query.trim() })}
                    </h2>
                    <p className="max-w-md text-xs text-[var(--color-muted)]">
                      {t("picker.noResultsBody")}
                    </p>
                    {canCreate ? (
                      <button
                        type="button"
                        disabled={busyKey !== null}
                        data-action="create-and-link-no-results"
                        data-appmcp-hint={`Create and link ${cleanName}`}
                        onClick={() => void commit("create_and_link")}
                        className="inline-flex min-h-[44px] items-center justify-center rounded-xl bg-[var(--color-accent)] px-5 text-sm font-semibold text-[var(--color-accent-fg)] disabled:opacity-60"
                      >
                        {busyKey === "create"
                          ? t("picker.creating")
                          : `+ ${t("picker.noResultsCreateAction", { item: cleanName })}`}
                      </button>
                    ) : null}
                  </div>
                ) : (
                  <div className="flex flex-col gap-2">
                    <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
                      {t("picker.existingHeading")}
                    </h2>
                    <ul className="flex flex-col gap-2">
                      {filteredProjects.map((project) => {
                        const rowBusy = busyKey === `link:${project.slug}`;
                        return (
                          <li
                            key={project.id}
                            data-testid="picker-project-row"
                            data-project-slug={project.slug}
                            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/40 p-3.5"
                          >
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-2">
                                {project.short_ref ? (
                                  <span className="rounded-md bg-[var(--color-surface-2)] px-1.5 py-0.5 font-mono text-[11px] font-medium text-[var(--color-muted)]">
                                    {project.short_ref}
                                  </span>
                                ) : null}
                                <span className="truncate text-sm font-semibold text-[var(--color-fg)]">
                                  {project.name}
                                </span>
                                {project.already_linked ? (
                                  <span className="rounded-full border border-[var(--color-success)]/40 bg-[var(--color-success)]/15 px-2 py-0.5 text-[11px] font-medium text-[var(--color-success)]">
                                    {t("picker.linkedBadge")}
                                  </span>
                                ) : null}
                              </div>
                              <p className="mt-0.5 truncate text-xs text-[var(--color-muted)]">
                                {runSummary(project)}
                                {project.goal ? ` · ${project.goal}` : ""}
                              </p>
                            </div>
                            <button
                              type="button"
                              disabled={busyKey !== null}
                              data-action="link-existing-project"
                              data-appmcp-hint={`Link ${project.name}`}
                              onClick={() => void commit("link", project.slug)}
                              className="inline-flex min-h-[40px] shrink-0 items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 text-xs font-semibold text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] disabled:opacity-50"
                            >
                              {rowBusy ? t("picker.linking") : t("picker.linkAction")}
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                )}
              </>
            )}

            {/* Footer: privacy reassurance + Cancel & return */}
            <div className="flex flex-col-reverse items-stretch justify-between gap-2 border-t border-[var(--color-border)] pt-3 sm:flex-row sm:items-center">
              <p className="text-xs text-[var(--color-muted)]">{t("picker.privacyNote")}</p>
              <button
                type="button"
                disabled={busyKey !== null}
                data-action="cancel-return"
                data-appmcp-hint="Cancel linking and return to the app"
                onClick={() => onNavigate(cleanReturn)}
                className="inline-flex min-h-[44px] items-center justify-center rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 text-sm font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)] disabled:opacity-50"
              >
                {projects.length === 0
                  ? t("picker.cancelAndReturnToApp", { app: appDisplayName })
                  : t("picker.cancelAndReturn")}
              </button>
            </div>
          </>
        ) : null}
      </div>
    </main>
  );
}
