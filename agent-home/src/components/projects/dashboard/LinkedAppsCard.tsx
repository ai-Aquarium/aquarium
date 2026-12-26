"use client";

import { useState } from "react";

import { useProjectAction } from "@/components/projects/useProjectAction";
import { AppKindIcon, AppKindPill, ExternalGlyph, HouseGlyph, type ResolvedAppKind } from "@/components/tools/AppKindBadge";
import { QueuePositionChip } from "@/components/tools/QueuePositionChip";
import { useT } from "@/i18n/client";
import type { ProjectDetail, ProjectLinkedApp } from "@/types";

function resolveKind(app: ProjectLinkedApp): ResolvedAppKind {
  if (app.app_kind === "external" || app.hosting === "external" || app.link_kind === "external_app") {
    return "external";
  }
  return "internal";
}

function appHref(app: ProjectLinkedApp, kind: ResolvedAppKind): string | null {
  if (kind === "external") return app.url ?? app.live_path ?? null;
  return app.live_path ?? app.preview_path ?? `/apps-dev/${encodeURIComponent(app.name)}/`;
}

function displayHost(url: string): string {
  try {
    const u = new URL(url);
    return `${u.hostname}${u.pathname === "/" ? "" : u.pathname}`;
  } catch {
    return url;
  }
}

/**
 * Project Overview → Linked apps card (Figma 258-3 / 258-179).
 * Renders item-level internal app links ("Project Dashboard · CEDD"), whole-app
 * links, and project-scoped External apps, each with its 28px icon + corner badge
 * + explicit "Internal app" / "External app" text pill.
 */
export function LinkedAppsCard({
  project,
  callerUserId,
  canLead,
  fetchImpl,
}: {
  project: ProjectDetail;
  callerUserId?: string | null;
  canLead?: boolean;
  fetchImpl?: typeof fetch;
}) {
  const t = useT("tools");
  const [apps, setApps] = useState<ProjectLinkedApp[]>(project.linked_apps ?? []);
  const [addOpen, setAddOpen] = useState(false);
  const [extName, setExtName] = useState("");
  const [extUrl, setExtUrl] = useState("");
  const [unlinkingKey, setUnlinkingKey] = useState<string | null>(null);
  const action = useProjectAction(fetchImpl);

  const callerRole = callerUserId
    ? project.members?.find((m) => m.user_id === callerUserId)?.role
    : undefined;
  const canEdit =
    (Boolean(project.can_write) || Boolean(canLead) || callerRole === "member") &&
    !project.archived;

  // Hide completely only when there are no linked apps and the viewer cannot add one.
  if (apps.length === 0 && !canEdit) return null;

  const handleUnlink = async (app: ProjectLinkedApp, rowKey: string) => {
    setUnlinkingKey(rowKey);
    try {
      if (app.link_kind === "tool_item" && app.item_id) {
        const res = await action.run("/api/app-link", {
          method: "DELETE",
          body: {
            app: app.name,
            item_id: app.item_id,
            project_slug: project.slug,
          },
        });
        if (res?.ok) {
          setApps((prev) =>
            prev.filter(
              (a) => !(a.link_kind === "tool_item" && a.name === app.name && a.item_id === app.item_id),
            ),
          );
        }
      } else if (app.link_kind === "external_app" && app.url) {
        const res = await action.run(
          `/api/projects/${encodeURIComponent(project.slug)}/external-apps`,
          {
            method: "DELETE",
            body: { url: app.url },
          },
        );
        if (res?.ok) {
          setApps((prev) =>
            prev.filter((a) => !(a.link_kind === "external_app" && a.url === app.url)),
          );
        }
      }
    } finally {
      setUnlinkingKey(null);
    }
  };

  const handleAddExternal = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedName = extName.trim();
    const trimmedUrl = extUrl.trim();
    if (!trimmedName || !trimmedUrl) return;
    const res = await action.run(
      `/api/projects/${encodeURIComponent(project.slug)}/external-apps`,
      {
        method: "POST",
        body: { name: trimmedName, url: trimmedUrl },
      },
    );
    if (res?.ok) {
      setApps((prev) => [
        ...prev.filter((a) => !(a.link_kind === "external_app" && a.url === trimmedUrl)),
        {
          name: trimmedName,
          display_name: trimmedName,
          hosting: "external",
          app_kind: "external",
          link_kind: "external_app",
          url: trimmedUrl,
          preview_path: null,
          live_path: trimmedUrl,
          state: "live",
          can_promote: false,
        },
      ]);
      setExtName("");
      setExtUrl("");
      setAddOpen(false);
    }
  };

  return (
    <section
      data-component="LinkedAppsCard"
      aria-labelledby="project-linked-apps-heading"
      className="flex flex-col gap-3 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2
            id="project-linked-apps-heading"
            className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]"
          >
            {t("linkedApps.title")}
          </h2>
          <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-[var(--color-surface-2)] px-1.5 text-[11px] font-medium text-[var(--color-muted)]">
            {apps.length}
          </span>
        </div>
        {canEdit ? (
          <button
            type="button"
            data-action="add-external-app"
            data-appmcp-hint="Link an external app to this project"
            onClick={() => setAddOpen((v) => !v)}
            className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-border)]/40"
          >
            + {t("linkedApps.addExternal")}
          </button>
        ) : null}
      </div>

      {addOpen ? (
        <form
          onSubmit={(e) => void handleAddExternal(e)}
          className="flex flex-col gap-2.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 p-3"
        >
          <div className="flex flex-col gap-1">
            <label htmlFor="ext-app-name" className="text-xs font-medium text-[var(--color-muted)]">
              {t("linkedApps.externalNameLabel")}
            </label>
            <input
              id="ext-app-name"
              type="text"
              required
              data-appmcp-hint="External app display name"
              value={extName}
              onChange={(e) => setExtName(e.target.value)}
              placeholder={t("linkedApps.externalNamePlaceholder")}
              className="min-h-[40px] rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-sm text-[var(--color-fg)]"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="ext-app-url" className="text-xs font-medium text-[var(--color-muted)]">
              {t("linkedApps.externalUrlLabel")}
            </label>
            <input
              id="ext-app-url"
              type="url"
              required
              pattern="https://.*"
              data-appmcp-hint="External app HTTPS URL"
              value={extUrl}
              onChange={(e) => setExtUrl(e.target.value)}
              placeholder={t("linkedApps.externalUrlPlaceholder")}
              className="min-h-[40px] rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-sm text-[var(--color-fg)]"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              type="submit"
              disabled={action.busy}
              data-action="save-external-app"
              data-appmcp-hint="Save external app link on this project"
              className="inline-flex min-h-[40px] items-center rounded-xl bg-[var(--color-accent)] px-4 text-xs font-semibold text-[var(--color-accent-fg)] disabled:opacity-60"
            >
              {action.busy ? t("linkedApps.savingExternal") : t("linkedApps.saveExternal")}
            </button>
            <button
              type="button"
              disabled={action.busy}
              data-appmcp-hint="Cancel adding external app"
              onClick={() => setAddOpen(false)}
              className="inline-flex min-h-[40px] items-center rounded-xl border border-[var(--color-border)] px-3 text-xs font-medium text-[var(--color-muted)]"
            >
              {t("linkedApps.cancel")}
            </button>
          </div>
        </form>
      ) : null}

      {action.error ? (
        <p role="alert" className="rounded-xl border border-[var(--color-danger)]/40 bg-[var(--color-danger)]/10 px-3 py-2 text-xs text-[var(--color-danger)]">
          {action.error}
        </p>
      ) : null}

      {apps.length === 0 ? (
        <p className="text-xs text-[var(--color-muted)]">{t("linkedApps.empty")}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {apps.map((app, idx) => {
            const kind = resolveKind(app);
            const href = appHref(app, kind);
            const isItemLink = app.link_kind === "tool_item" && Boolean(app.item_name || app.item_id);
            const title = isItemLink
              ? `${app.display_name || app.name} · ${app.item_name || app.item_id}`
              : app.display_name || app.name;
            const subtitle = isItemLink
              ? t("linkedApps.linkedFromItem", {
                  item: app.item_name || app.item_id || "",
                  path: href ?? "",
                })
              : kind === "external" && href
                ? displayHost(href)
                : href ?? "";
            const rowKey = `${app.link_kind ?? "tool"}:${app.name}:${app.item_id ?? app.url ?? idx}`;
            const canUnlink =
              canEdit &&
              (app.link_kind === "tool_item" || app.link_kind === "external_app");
            const isUnlinking = unlinkingKey === rowKey;

            return (
              <li
                key={rowKey}
                data-component="LinkedAppRow"
                data-app-kind={kind}
                data-link-kind={app.link_kind ?? "tool"}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/40 p-3"
              >
                <div className="flex min-w-0 flex-1 items-center gap-3">
                  <AppKindIcon
                    name={app.name}
                    displayName={app.display_name || app.name}
                    kind={kind}
                    size={28}
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-sm font-semibold text-[var(--color-fg)]">
                        {title}
                      </span>
                      <AppKindPill kind={kind} />
                    </div>
                    {subtitle ? (
                      <p className="mt-0.5 truncate text-xs text-[var(--color-muted)]">{subtitle}</p>
                    ) : null}
                    {app.clone_source?.site ? (
                      <p
                        data-testid="linked-app-cloned-from"
                        className="mt-0.5 truncate text-xs text-[var(--color-muted)]"
                      >
                        {t("clone.clonedFrom", { site: app.clone_source.site })}
                      </p>
                    ) : null}
                    {app.queue_position ? (
                      <div className="mt-1">
                        <QueuePositionChip queue={app.queue_position} />
                      </div>
                    ) : null}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {href ? (
                    <a
                      href={href}
                      target="_blank"
                      rel="noopener noreferrer"
                      data-action="open-linked-app"
                      data-appmcp-hint={`Open ${title}`}
                      className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-xs font-medium text-[var(--color-fg)] hover:bg-[var(--color-surface-2)]"
                    >
                      {kind === "external" ? <ExternalGlyph size={12} /> : <HouseGlyph size={12} />}
                      <span>{t("linkedApps.open")}</span>
                      {kind === "external" ? <span aria-hidden="true">↗</span> : null}
                    </a>
                  ) : null}
                  {canUnlink ? (
                    <button
                      type="button"
                      disabled={isUnlinking || action.busy}
                      data-action="unlink-linked-app"
                      data-appmcp-hint={`Unlink ${title} from this project`}
                      onClick={() => void handleUnlink(app, rowKey)}
                      className="inline-flex min-h-[36px] items-center rounded-xl border border-[var(--color-border)] px-3 text-xs font-medium text-[var(--color-muted)] hover:text-[var(--color-danger)] disabled:opacity-50"
                    >
                      {isUnlinking ? t("linkedApps.unlinking") : t("linkedApps.unlink")}
                    </button>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
