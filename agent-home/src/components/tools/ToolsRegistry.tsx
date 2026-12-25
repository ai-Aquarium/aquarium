"use client";

import Link from "next/link";
import { useState } from "react";

import { Pill } from "@/components/ui/Pill";
import { useT } from "@/i18n/client";
import { saveToolPins } from "@/lib/tools/pins";
import { useAction } from "@/lib/use-action";
import type { Tool, ToolsResponse } from "@/types";

import { AdoptExternalDialog } from "./AdoptExternalDialog";
import { AppGrid } from "./AppGrid";
import { AppIcon } from "./AppIcon";
import { ExternalGlyph, HouseGlyph } from "./AppKindBadge";
import { QuotaStrip, type AppQuotaSummary } from "./QuotaStrip";
import { ToolActionsSheet } from "./ToolActionsSheet";
import { useToolPins } from "./useToolPins";
import {
  deriveHealth,
  displayName,
  healthByName,
  providerOf,
  sectionOf,
  type AppHealth,
  type ToolsHealthResponse,
  type Viewer,
} from "./toolsModel";

/**
 * Home → Tools v2 (FG-33 §7): "Internal apps" (local apps, with Previews as a
 * sub-group), "External apps" (hosted elsewhere) and "Helpers & services"
 * (everything else, as text rows, which is also where unknown kinds fall back).
 * The list is already C2-scoped upstream: the caller's own apps plus shared ones.
 */
export type ToolsPageData = ToolsResponse &
  ToolsHealthResponse & {
    quota?: AppQuotaSummary | null;
    builds?: Array<{ name: string; run_id?: string | null; project_slug?: string | null }>;
  };

function HelperRow({ tool }: { tool: Tool }) {
  const t = useT("tools");
  return (
    <li data-component="ToolRow">
      <div className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{displayName(tool)}</span>
          <Pill tone={tool.enabled ? "success" : "muted"}>{tool.enabled ? t("helper.on") : t("helper.off")}</Pill>
        </div>
        <p className="mt-1 text-xs text-[var(--color-muted)]">
          {t.has(`helperKind.${tool.kind}`) ? t(`helperKind.${tool.kind}`) : tool.kind} ·{" "}
          {tool.visibility === "shared" ? t("helper.shared") : t("helper.private")}
        </p>
      </div>
    </li>
  );
}

function Section({
  id,
  title,
  hint,
  icon,
  action,
  children,
}: {
  id: string;
  title: string;
  hint?: string;
  icon?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section data-component="ToolsSection" data-section={id} aria-labelledby={`tools-${id}`} className="flex flex-col gap-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id={`tools-${id}`} className="flex items-center gap-1.5 text-base font-semibold">
            {icon ? <span className="inline-flex text-[var(--color-muted)]">{icon}</span> : null}
            <span>{title}</span>
          </h2>
          {hint ? <p className="text-xs text-[var(--color-muted)]">{hint}</p> : null}
        </div>
        {action ?? null}
      </div>
      {children}
    </section>
  );
}

function BuildingTiles({ builds }: { builds: NonNullable<ToolsPageData["builds"]> }) {
  const t = useT("tools");
  if (!builds.length) return null;
  return (
    <ul data-component="BuildingTiles" className="grid grid-cols-4 gap-2 sm:grid-cols-6 lg:grid-cols-8">
      {builds.map((b) => (
        <li key={b.name}>
          <Link
            href={b.project_slug && b.run_id ? `/projects/${b.project_slug}/runs/${b.run_id}` : "/projects"}
            className="flex min-h-[44px] flex-col items-center gap-1.5"
            aria-label={t("tile.building", { name: b.name })}
          >
            <span className="h-16 w-16 animate-pulse rounded-[22%] bg-[var(--color-border)]" aria-hidden="true" />
            <span className="line-clamp-2 text-center text-xs">{b.name}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

function EmptyApps() {
  const t = useT("tools");
  return (
    <div data-component="ToolsEmpty" className="flex flex-col gap-2 rounded-2xl border border-dashed border-[var(--color-border)] p-4">
      <p className="text-sm text-[var(--color-muted)]">{t("empty.body")}</p>
      <div className="flex flex-wrap gap-2">
        <Link
          className="inline-flex min-h-[44px] items-center rounded-xl bg-[var(--color-accent)] px-4 text-sm text-[var(--color-accent-fg)]"
          href={`/chat?draft=${encodeURIComponent(t("empty.localPrompt"))}`}
        >
          {t("empty.local")}
        </Link>
        <Link
          className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--color-border)] px-4 text-sm"
          href={`/chat?draft=${encodeURIComponent(t("empty.externalPrompt"))}`}
        >
          {t("empty.external")}
        </Link>
      </div>
    </div>
  );
}

function PreviewTile({
  tool,
  health: raw,
  viewer,
  pinned,
  pinBusy,
  onTogglePin,
}: {
  tool: Tool;
  health?: AppHealth | null;
  viewer: Viewer | null;
  pinned?: boolean;
  pinBusy?: boolean;
  onTogglePin?: (toolId: string) => void;
}) {
  const t = useT("tools");
  const [open, setOpen] = useState(false);
  const health = deriveHealth(tool, raw);
  const name = displayName(tool);
  const isAsleep = tool.state === "asleep";

  return (
    <li data-component="PreviewTile" data-app-name={tool.name} data-state={tool.state ?? "preview"}>
      <button
        type="button"
        data-action="open-preview-actions"
        data-appmcp-hint={`Open preview actions for ${name}`}
        aria-label={t("tile.actions", { name })}
        onClick={() => setOpen(true)}
        className={`flex min-h-[44px] w-28 flex-col items-center gap-1.5 rounded-2xl border p-2.5 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] ${
          open
            ? "border-[var(--color-accent)] bg-[var(--color-accent)]/10"
            : "border-transparent hover:border-[var(--color-border)] hover:bg-[var(--color-surface-2)]/60"
        }`}
      >
        <AppIcon tool={tool} kind="local" provider={providerOf(tool)} health={isAsleep ? "off" : "dev"} />
        <span
          className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${
            isAsleep
              ? "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-muted)]"
              : "border-[var(--color-accent)]/40 bg-[var(--color-accent)]/15 text-[var(--color-accent)]"
          }`}
        >
          {isAsleep ? t("appCard.stateAsleepShort") : t("appCard.statePreview")}
        </span>
        <span className="line-clamp-2 w-full break-words text-center text-xs font-medium leading-tight text-[var(--color-fg)]">
          {name}
        </span>
      </button>
      {open ? (
        <ToolActionsSheet
          tool={tool}
          kind="local"
          health={health}
          viewer={viewer}
          pinned={pinned}
          pinBusy={pinBusy}
          onTogglePin={onTogglePin}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </li>
  );
}

function PreviewsSection({
  tools,
  health,
  viewer,
  pinnedIds,
  pinBusy,
  onTogglePin,
}: {
  tools: Tool[];
  health: Map<string, AppHealth>;
  viewer: Viewer | null;
  pinnedIds?: Set<string>;
  pinBusy?: boolean;
  onTogglePin?: (toolId: string) => void;
}) {
  const t = useT("tools");
  if (!tools.length) return null;
  return (
    <section
      data-component="ToolsSection"
      data-section="previews"
      aria-labelledby="tools-previews"
      className="flex flex-col gap-3 rounded-2xl border border-[var(--color-accent)]/35 bg-[var(--color-surface)] p-4"
    >
      <div className="flex flex-col gap-1">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="tools-previews" className="text-xs font-semibold uppercase tracking-wider text-[var(--color-muted)]">
            {t("section.previews")}
          </h2>
          <span className="inline-flex items-center rounded-full border border-[var(--color-accent)]/40 bg-[var(--color-accent)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-accent)]">
            {t("section.previewsReady", { count: tools.length })}
          </span>
        </div>
        <p className="text-xs text-[var(--color-muted)]">{t("section.previewsHint")}</p>
      </div>
      <ul data-component="PreviewsGrid" className="flex flex-wrap gap-3">
        {tools.map((tool) => (
          <PreviewTile
            key={tool.id}
            tool={tool}
            health={health.get(tool.name)}
            viewer={viewer}
            pinned={pinnedIds?.has(tool.id)}
            pinBusy={pinBusy}
            onTogglePin={onTogglePin}
          />
        ))}
      </ul>
    </section>
  );
}

export function ToolsRegistry({
  data,
  viewer = null,
  initialPins,
}: {
  data: ToolsPageData;
  viewer?: Viewer | null;
  initialPins?: string[] | null;
}) {
  const t = useT("tools");
  const [adoptOpen, setAdoptOpen] = useState(false);
  const canAdopt = Boolean(viewer && viewer.role !== "viewer");
  const toolPins = useToolPins(initialPins);
  const pinAction = useAction(async (toolId: string) => {
    const current = toolPins.pins;
    const next = current.includes(toolId)
      ? current.filter((id) => id !== toolId)
      : [...current, toolId];
    await saveToolPins(next);
  });
  if (!data.configured) {
    return (
      <div data-component="ToolsRegistry" className="flex flex-col gap-4">
        <p className="text-sm text-[var(--color-muted)]">{t("notConfigured")}</p>
      </div>
    );
  }
  const health = healthByName(data);
  const isArchived = (tool: Tool) =>
    tool.state === "archived" || tool.lifecycle_state === "archived";
  const previews = data.tools.filter(
    (tool) => tool.preview_only === true && !isArchived(tool) && sectionOf(tool) !== "external",
  );
  const local = data.tools.filter(
    (tool) => sectionOf(tool) === "local" && (tool.preview_only !== true || isArchived(tool)),
  );
  const external = data.tools.filter((tool) => sectionOf(tool) === "external");
  const helpers = data.tools.filter((tool) => sectionOf(tool) === "helper" && tool.preview_only !== true);
  const builds = data.builds ?? [];
  const noApps = !previews.length && !local.length && !external.length && !builds.length;
  return (
    <div data-component="ToolsRegistry" className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <p className="text-sm text-[var(--color-muted)]">{t("intro")}</p>
        <QuotaStrip quota={data.quota} previewCount={previews.length} />
      </div>
      {noApps ? <EmptyApps /> : null}
      {previews.length || local.length || builds.length ? (
        <Section
          id="local"
          title={t("section.local")}
          hint={t("section.localHint")}
          icon={<HouseGlyph size={15} />}
        >
          <PreviewsSection
            tools={previews}
            health={health}
            viewer={viewer}
            pinnedIds={data.mode === "dev" && toolPins.available ? new Set(toolPins.pins) : undefined}
            pinBusy={data.mode === "dev" ? pinAction.pending : undefined}
            onTogglePin={
              data.mode === "dev" && toolPins.available ? (id) => void pinAction.run(id) : undefined
            }
          />
          <BuildingTiles builds={builds} />
          {local.length ? (
            <div className="flex flex-col gap-2">
              {previews.length ? (
                <h3 className="text-xs font-medium text-[var(--color-muted)]">{t("section.live")}</h3>
              ) : null}
              <AppGrid
                tools={local}
                kind="local"
                health={health}
                viewer={viewer}
                label={t("section.local")}
                pinnedIds={toolPins.available ? new Set(toolPins.pins) : undefined}
                pinBusy={pinAction.pending}
                onTogglePin={toolPins.available ? (id) => void pinAction.run(id) : undefined}
              />
            </div>
          ) : null}
        </Section>
      ) : null}
      {external.length || canAdopt ? (
        <Section
          id="external"
          title={t("section.external")}
          hint={t("section.externalHint")}
          icon={<ExternalGlyph size={15} />}
          action={
            canAdopt ? (
              <button
                type="button"
                data-action="adopt-external"
                aria-label="Adopt external solution"
                data-appmcp-hint="Open dialog to adopt an externally hosted solution"
                onClick={() => setAdoptOpen(true)}
                className="min-h-[36px] rounded-xl border border-[var(--color-border)] px-3 text-xs font-medium hover:bg-[var(--color-surface-2)]"
              >
                + Adopt external solution
              </button>
            ) : null
          }
        >
          {external.length ? (
            <AppGrid tools={external} kind="external" health={health} viewer={viewer} label={t("section.external")} />
          ) : (
            <p className="text-xs text-[var(--color-muted)]">
              No externally hosted solutions adopted yet.
            </p>
          )}
        </Section>
      ) : null}
      {adoptOpen ? (
        <AdoptExternalDialog
          onClose={() => setAdoptOpen(false)}
        />
      ) : null}
      <Section id="helpers" title={t("section.helpers")}>
        {helpers.length ? (
          <ul data-component="ToolList" className="grid grid-cols-1 gap-2 lg:grid-cols-2">
            {helpers.map((tool) => (
              <HelperRow key={tool.id} tool={tool} />
            ))}
          </ul>
        ) : (
          <p className="text-sm text-[var(--color-muted)]">{t("helper.none")}</p>
        )}
        <p className="text-xs text-[var(--color-muted)]">
          {t("helper.settingsHint")}{" "}
          <Link href="/settings/tools" className="text-[var(--color-accent)] underline">
            {t("helper.settingsLink")}
          </Link>
        </p>
      </Section>
    </div>
  );
}
