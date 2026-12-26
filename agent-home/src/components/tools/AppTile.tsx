"use client";

import { useState } from "react";

import { useT } from "@/i18n/client";
import { cloneSourceOfTool } from "@/lib/clone/provenance";
import type { Tool } from "@/types";

import { AppIcon } from "./AppIcon";
import { ToolActionsSheet } from "./ToolActionsSheet";
import {
  deriveHealth,
  displayName,
  isReady,
  openUrl,
  providerOf,
  type AppHealth,
  type AppKind,
  type Viewer,
} from "./toolsModel";

/**
 * One grid tile. A ready app opens in a new tab; anything else (building,
 * off, failed) opens the actions sheet. Long-press / the "…" button opens
 * the sheet too, so every action stays reachable.
 */
export function AppTile({
  tool,
  kind,
  health: raw,
  viewer,
  pinned,
  pinBusy = false,
  onTogglePin,
}: {
  tool: Tool;
  kind: AppKind;
  health?: AppHealth | null;
  viewer: Viewer | null;
  pinned?: boolean;
  pinBusy?: boolean;
  onTogglePin?: (toolId: string) => void;
}) {
  const t = useT("tools");
  const [open, setOpen] = useState(false);
  const health = deriveHealth(tool, raw);
  const provider = providerOf(tool, raw);
  const name = displayName(tool);
  const url = openUrl(tool);
  const ready = isReady(tool, health);
  const status = t(`health.${health}`);
  const cloneSource = cloneSourceOfTool(tool);
  const label =
    kind === "external"
      ? t("tile.openExternal", { name, provider: t(`provider.${provider}`), status })
      : t("tile.openLocal", { name, status });
  const body = (
    <>
      <AppIcon tool={tool} kind={kind} provider={provider} health={health} />
      <span className="line-clamp-2 w-full break-words text-center text-xs leading-tight">
        {name}
        {kind === "external" ? (
          <span aria-hidden="true" data-external-arrow className="ml-0.5">
            ↗
          </span>
        ) : null}
      </span>
      {cloneSource?.site ? (
        <span
          data-testid="tile-cloned-from"
          className="line-clamp-1 w-full truncate text-center text-[10px] leading-tight text-[var(--color-muted)]"
        >
          {t("clone.clonedFrom", { site: cloneSource.site })}
        </span>
      ) : null}
    </>
  );
  const tileClass =
    "flex min-h-[44px] min-w-[44px] w-full flex-col items-center gap-1.5 rounded-xl p-1 focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-accent)]";
  return (
    <li
      data-component="AppTile"
      data-kind={kind}
      data-health={health}
      className="relative"
      onContextMenu={(e) => {
        e.preventDefault();
        setOpen(true);
      }}
    >
      {ready && url ? (
        <a href={url} target="_blank" rel="noopener noreferrer" aria-label={label} className={tileClass}>
          {body}
        </a>
      ) : (
        <button type="button" aria-label={label} className={tileClass} onClick={() => setOpen(true)}>
          {body}
        </button>
      )}
      <button
        type="button"
        aria-label={t("tile.actions", { name })}
        onClick={() => setOpen(true)}
        className="absolute left-0 top-0 h-6 w-6 rounded-full text-xs text-[var(--color-muted)] opacity-70 hover:opacity-100 lg:!min-h-0"
      >
        …
      </button>
      {kind === "local" && onTogglePin ? (
        <button
          type="button"
          data-action="toggle-pin"
          data-pinned={pinned ? "true" : "false"}
          aria-pressed={Boolean(pinned)}
          aria-label={pinned ? t("tile.unpin", { name }) : t("tile.pin", { name })}
          title={pinned ? t("tile.unpin", { name }) : t("tile.pin", { name })}
          data-appmcp-hint={pinned ? "Unpin internal app from Home" : "Pin internal app to Home"}
          disabled={pinBusy}
          onClick={() => onTogglePin(tool.id)}
          className={`absolute right-0 top-0 inline-flex h-6 w-6 items-center justify-center rounded-full text-xs transition-opacity disabled:opacity-50 lg:!min-h-0 ${
            pinned
              ? "bg-[var(--color-accent)] text-[var(--color-accent-fg)] opacity-100"
              : "text-[var(--color-muted)] opacity-70 hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)] hover:opacity-100"
          }`}
        >
          <svg width="12" height="12" viewBox="0 0 16 16" fill={pinned ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
            <path d="M5.5 2.5h5l-.75 4 2 2v1.25h-3.25V14l-.5.75-.5-.75V9.75H4.25V8.5l2-2-.75-4Z" strokeLinejoin="round" />
          </svg>
        </button>
      ) : null}
      {open ? (
        <ToolActionsSheet
          tool={tool}
          kind={kind}
          health={health}
          viewer={viewer}
          pinned={pinned}
          pinBusy={pinBusy}
          onTogglePin={kind === "local" ? onTogglePin : undefined}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </li>
  );
}
