"use client";

import Link from "next/link";
import { useState } from "react";

import { ActionButton } from "@/components/projects/ActionButton";
import { useProjectAction } from "@/components/projects/useProjectAction";
import { matchAppQueuePositions, useMyQueuePositions } from "@/components/queue/useMyQueuePositions";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useUndoToast } from "@/components/ui/UndoToast";
import { useT } from "@/i18n/client";
import type { Tool } from "@/types";

import { AppCard, isApprovalPending, itemFromTool, type PromoteResult } from "./AppCard";
import { IconPicker } from "./IconPicker";
import { MakeItLiveDialog } from "./MakeItLiveDialog";
import {
  appApiPath,
  askAgentHref,
  canManageApp,
  displayName,
  openUrl,
  type AppKind,
  type HealthState,
  type Viewer,
} from "./toolsModel";

type Danger = "archive" | "purge" | "delete";

const BTN =
  "flex min-h-[44px] w-full items-center rounded-xl px-3 text-left text-sm hover:bg-[var(--color-border)]/40";

/**
 * The per-app action sheet. Members act on their own apps with no approval
 * step (decision 9); archive, purge and delete each take exactly one explicit
 * confirmation, and those buttons carry `data-appmcp-deny` so an app's MCP
 * agent can never press them.
 */
export function ToolActionsSheet({
  tool,
  kind,
  health,
  viewer,
  pinned,
  pinBusy = false,
  onTogglePin,
  onClose,
}: {
  tool: Tool;
  kind: AppKind;
  health: HealthState;
  viewer: Viewer | null;
  pinned?: boolean;
  pinBusy?: boolean;
  onTogglePin?: (toolId: string) => void;
  onClose: () => void;
}) {
  const t = useT("tools");
  const action = useProjectAction<PromoteResult>();
  const postPromoteVisibility = useProjectAction();
  const postPromoteEnable = useProjectAction();
  const undo = useUndoToast();
  const [danger, setDanger] = useState<Danger | null>(null);
  const [picking, setPicking] = useState(false);
  const [promoteConfirm, setPromoteConfirm] = useState(false);
  const name = displayName(tool);
  const url = openUrl(tool);
  const manage = canManageApp(viewer, tool);
  const archived = tool.lifecycle_state === "archived" || tool.state === "archived";
  const running = health === "running" || health === "dev";
  const isDev = tool.mode === "dev" || tool.preview_only === true;
  const isPreviewOnly = tool.preview_only === true;
  const mode = isPreviewOnly ? "dev" : tool.mode;
  const myQueuePositions = useMyQueuePositions({ enabled: isPreviewOnly && !archived });
  const appQueuePositions = matchAppQueuePositions(myQueuePositions, tool.name);

  const post = (suffix: string, body: Record<string, unknown> = {}) =>
    void action.run(appApiPath(tool, suffix), { method: "POST", body: { mode, ...body } });

  const confirmDanger = () => {
    if (danger === "delete") {
      const qs = new URLSearchParams({ mode, confirm: tool.name });
      return action.run(`${appApiPath(tool)}?${qs.toString()}`, {
        method: "DELETE",
        onSuccess: () => onClose(),
      });
    }
    return action.run(appApiPath(tool, `/${danger}`), {
      method: "POST",
      body: { mode, confirm: tool.name },
      onSuccess: () => setDanger(null),
    });
  };

  return (
    <div
      data-component="ToolActionsSheet"
      role="dialog"
      aria-modal="true"
      aria-label={t("sheet.title", { name })}
      className="fixed inset-0 z-40 flex items-end justify-center bg-black/40 sm:items-center"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="max-h-[85vh] w-full max-w-md overflow-y-auto rounded-t-2xl bg-[var(--color-surface)] p-4 sm:rounded-2xl">
        <div className="mb-2 flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <h2 className="truncate text-base font-semibold">{name}</h2>
            {isPreviewOnly && !archived ? (
              <span className="inline-flex shrink-0 items-center rounded-full border border-[var(--color-accent)]/40 bg-[var(--color-accent)]/15 px-2.5 py-0.5 text-xs font-medium text-[var(--color-accent)]">
                {tool.state === "asleep" ? t("appCard.stateAsleepShort") : t("appCard.statePreview")}
              </span>
            ) : null}
          </div>
          <button type="button" className="min-h-[44px] min-w-[44px]" aria-label={t("sheet.close")} onClick={onClose}>
            ✕
          </button>
        </div>
        {isPreviewOnly && !archived ? (
          <div className="mb-3">
            <AppCard
              item={itemFromTool(tool, manage)}
              variant="compact"
              queuePositions={appQueuePositions}
              onPromoted={() => onClose()}
            />
          </div>
        ) : (
          <p className="mb-3 text-xs text-[var(--color-muted)]">
            {t(`kind.${kind}`)} · {t(`health.${health}`)}
            {isDev ? ` · ${t("sheet.devCopy")}` : ""}
          </p>
        )}
        <ul className="flex flex-col gap-1">
          {url && !isPreviewOnly && !archived ? (
            <li>
              <a className={BTN} href={url} target="_blank" rel="noopener noreferrer">
                {t("actions.open")}
                {kind === "external" ? " ↗" : ""}
              </a>
            </li>
          ) : null}
          {kind === "local" && onTogglePin ? (
            <li>
              <ActionButton
                busy={pinBusy || action.busy}
                className={BTN}
                data-appmcp-hint={pinned ? "Unpin internal app from Home" : "Pin internal app to Home"}
                onClick={() => onTogglePin(tool.id)}
              >
                {pinned ? t("actions.unpin") : t("actions.pin")}
              </ActionButton>
            </li>
          ) : null}
          <li>
            <Link className={BTN} href={`/tools/${encodeURIComponent(tool.name)}?mode=${mode}`}>
              {t("actions.details")}
            </Link>
          </li>
          <li>
            <Link className={BTN} href={askAgentHref(tool, t("actions.askPrompt"))}>
              {t("actions.ask")}
            </Link>
          </li>
          {manage && kind === "local" && !archived ? (
            <>
              <li>
                <ActionButton busy={action.busy} className={BTN} onClick={() => post(running ? "/stop" : "/start")}>
                  {running ? t("actions.stop") : t("actions.start")}
                </ActionButton>
              </li>
              {running ? (
                <li>
                  <ActionButton busy={action.busy} className={BTN} onClick={() => post("/restart")}>
                    {t("actions.restart")}
                  </ActionButton>
                </li>
              ) : null}
              {isDev ? (
                <li>
                  <ActionButton busy={action.busy} className={BTN} onClick={() => post("/build")}>
                    {t("actions.build")}
                  </ActionButton>
                </li>
              ) : null}
            </>
          ) : null}
          {manage && kind === "external" && tool.dashboard_url ? (
            <li>
              <a className={BTN} href={tool.dashboard_url} target="_blank" rel="noopener noreferrer">
                {t("actions.console")} ↗
              </a>
            </li>
          ) : null}
          {manage && isDev && !isPreviewOnly && !archived ? (
            <li>
              <ActionButton
                busy={action.busy}
                className={BTN}
                data-appmcp-hint={`Review and make ${name} live`}
                onClick={() => setPromoteConfirm(true)}
              >
                {t("actions.promote")}
              </ActionButton>
            </li>
          ) : null}
          {manage ? (
            <>
              <li>
                <ActionButton
                  busy={action.busy}
                  className={BTN}
                  onClick={() => {
                    const next = !tool.enabled;
                    void action.run(appApiPath(tool, "/enabled"), {
                      method: "POST",
                      body: { enabled: next, mode },
                      onSuccess: () =>
                        undo.show(t(next ? "undo.shown" : "undo.hidden", { name }), () =>
                          action.run(appApiPath(tool, "/enabled"), { method: "POST", body: { enabled: !next, mode } }),
                        ),
                    });
                  }}
                >
                  {tool.enabled ? t("actions.hide") : t("actions.show")}
                </ActionButton>
              </li>
              <li>
                <ActionButton
                  busy={action.busy}
                  className={BTN}
                  onClick={() =>
                    void action.run(appApiPath(tool, "/visibility"), {
                      method: "PUT",
                      body: { visibility: tool.visibility === "shared" ? "private" : "shared", mode },
                    })
                  }
                >
                  {tool.visibility === "shared" ? t("actions.unshare") : t("actions.share")}
                </ActionButton>
              </li>
              <li>
                <button type="button" className={BTN} aria-expanded={picking} onClick={() => setPicking((p) => !p)}>
                  {t("actions.icon")}
                </button>
                {picking ? (
                  <div className="p-2">
                    <IconPicker tool={tool} onDone={() => setPicking(false)} />
                  </div>
                ) : null}
              </li>
              <li data-appmcp-deny="consent" className="mt-2 flex flex-col gap-1 border-t border-[var(--color-border)] pt-2">
                {archived ? (
                  <>
                    <ActionButton busy={action.busy} className={BTN} onClick={() => post("/restore")}>
                      {t("actions.restore")}
                    </ActionButton>
                    <button type="button" data-appmcp-deny="consent" className={`${BTN} text-[var(--color-danger)]`} onClick={() => setDanger("purge")}>
                      {t("actions.purge")}
                    </button>
                  </>
                ) : kind === "local" ? (
                  <button type="button" data-appmcp-deny="consent" className={BTN} onClick={() => setDanger("archive")}>
                    {t("actions.archive")}
                  </button>
                ) : null}
                <button type="button" data-appmcp-deny="consent" className={`${BTN} text-[var(--color-danger)]`} onClick={() => setDanger("delete")}>
                  {kind === "external" ? t("actions.unlink") : isPreviewOnly ? t("appCard.deletePreview") : t("actions.delete")}
                </button>
              </li>
            </>
          ) : null}
        </ul>
        {action.error && !danger ? (
          <p role="alert" className="mt-2 text-sm text-[var(--color-danger)]">
            {action.error}
          </p>
        ) : null}
      </div>
      {danger ? (
        <div data-appmcp-deny="consent">
          <ConfirmDialog
            title={t(`confirm.${danger}.title`, { name })}
            body={action.error ?? t(`confirm.${danger}.body${kind === "external" ? "External" : ""}`, { name })}
            confirmLabel={t(`confirm.${danger}.cta`)}
            cancelLabel={t("confirm.cancel")}
            busy={action.busy}
            onConfirm={confirmDanger}
            onCancel={() => {
              action.clearError();
              setDanger(null);
            }}
          />
        </div>
      ) : null}
      {promoteConfirm ? (
        <MakeItLiveDialog
          target={{
            name: tool.name,
            displayName: name,
            previewPath: tool.preview_path ?? `/apps-dev/${encodeURIComponent(tool.name)}/`,
            livePath: tool.live_path ?? `/apps/${encodeURIComponent(tool.name)}/`,
            icon: tool.icon,
            iconColor: tool.icon_color,
            iconSource: tool.icon_source,
            iconAssetId: tool.icon_asset_id,
            initialVisibility: tool.visibility === "shared" ? "shared" : "private",
          }}
          busy={action.busy || postPromoteVisibility.busy || postPromoteEnable.busy}
          onConfirm={(visibility) => {
            setPromoteConfirm(false);
            void (async () => {
              const res = await action.run(appApiPath(tool, "/promote"), {
                method: "POST",
                body: { mode: "dev" },
                skipRefresh: true,
              });
              if (!res?.ok || isApprovalPending(res.data)) return;
              const visRes = await postPromoteVisibility.run(appApiPath(tool, "/visibility"), {
                method: "PUT",
                body: { visibility, mode: "prod" },
                skipRefresh: true,
              });
              if (!visRes?.ok) return;
              await postPromoteEnable.run(appApiPath(tool, "/enabled"), {
                method: "POST",
                body: { enabled: true, mode: "prod" },
              });
            })();
          }}
          onClose={() => setPromoteConfirm(false)}
        />
      ) : null}
      {undo.toast}
    </div>
  );
}
