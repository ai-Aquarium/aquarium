"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";

import { ActionButton } from "@/components/ui/ActionButton";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Pill } from "@/components/ui/Pill";
import { primaryButtonClass, secondaryButtonClass } from "@/components/ui/Sheet";
import { useRefresh } from "@/components/ui/useRefresh";
import { useT } from "@/i18n";
import type { DirectoryEntry } from "@/types";
import type { SiteDesign, SiteGrant, SiteRun, SiteSource, SiteTable } from "@/types/sites";

import { DataTab } from "./DataTab";
import { DesignTab } from "./DesignTab";
import { LiveSignIn } from "./LiveSignIn";
import { LoginsCard } from "./LoginsCard";
import { RunsTab } from "./RunsTab";
import { ScheduleTab } from "./ScheduleTab";
import { SharingTab } from "./SharingTab";
import {
  JSON_HEADERS,
  SITE_STATUS_TONE,
  SITE_TABS,
  designEntities,
  formatWhen,
  personName,
  pickDesigns,
  readJson,
  sitePath,
  type SiteTab,
} from "./format";

/**
 * One site: header (status, owner, pause/resume) over the five tabs. What a
 * person can change follows their grant — read grantees see, admins manage;
 * the server enforces the same rule on every route.
 */
export function SiteDetail({
  site,
  designs,
  tables,
  runs,
  grants,
  directory,
  me,
  initialTab,
  dataSourceId = null,
}: {
  /** This site's data source in Data (dictionary, access, questions). */
  dataSourceId?: string | null;
  site: SiteSource;
  designs: SiteDesign[];
  tables: SiteTable[];
  runs: SiteRun[];
  /** Null when the viewer only has read access (the grants route is admin-only). */
  grants: SiteGrant[] | null;
  directory: DirectoryEntry[];
  me: string;
  initialTab: SiteTab;
}) {
  const t = useT("sites");
  const router = useRouter();
  const pathname = usePathname() ?? `/sites/${site.id}`;
  const { refresh } = useRefresh();
  const canManage = site.access === "admin";
  const tabs = SITE_TABS.filter((x) => x !== "sharing" || (canManage && grants !== null));
  const [tab, setTab] = useState<SiteTab>(tabs.includes(initialTab) ? initialTab : "design");
  const [error, setError] = useState<string | null>(null);
  const [live, setLive] = useState<{ login?: string } | null>(null);
  const named = (site.logins?.length ?? 0) > 0;
  const isOwner = site.owner_user_id === me;
  const session = site.session ?? null;
  const people = Object.fromEntries(directory.map((p) => [p.user_id, p.display || p.user_id]));
  const { approved, proposed } = pickDesigns(designs);

  function select(next: SiteTab) {
    setTab(next);
    router.replace(`${pathname}?tab=${next}`, { scroll: false });
  }

  async function setPaused(paused: boolean) {
    setError(null);
    try {
      await readJson(
        await fetch(sitePath(site.id), {
          method: "PATCH",
          headers: JSON_HEADERS,
          body: JSON.stringify({ status: paused ? "paused" : "active" }),
        }),
      );
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div data-component="SiteDetail" className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Pill tone={SITE_STATUS_TONE[site.status] ?? "muted"}>{t(`status.${site.status}`)}</Pill>
        <a href={site.base_url} target="_blank" rel="noreferrer" className="truncate text-[var(--color-accent)] underline">
          {site.base_url}
        </a>
        <span className="text-[var(--color-muted)]">
          · {t("detail.owner", { who: site.owner_user_id === me ? t("list.you") : personName(people, site.owner_user_id) })}
        </span>
        {named ? null : session?.expired_at ? (
          <Pill tone="warning">● {t("detail.signInNeeded")}</Pill>
        ) : session ? (
          <Pill tone="success">● {t("detail.signedIn", { when: formatWhen(session.checked_at ?? session.saved_at) })}</Pill>
        ) : (
          <span className="text-[var(--color-muted)]">
            · {site.login_saved ? t("detail.loginSaved") : site.login_url ? t("detail.loginMissing") : t("detail.publicOnly")}
          </span>
        )}
        <span className="text-[var(--color-muted)]">· {t(`access.${site.access ?? "read"}`)}</span>
        {isOwner && site.login_url && !named ? (
          <button
            type="button"
            className={session && !session.expired_at ? `${secondaryButtonClass} ml-auto` : `${primaryButtonClass} ml-auto`}
            onClick={() => setLive({})}
            data-appmcp-hint="Open the server's browser to sign in to this site by hand"
          >
            {session ? t("detail.signInAgain") : t("detail.signInLive")}
          </button>
        ) : null}
        {canManage && (site.status === "active" || site.status === "paused") ? (
          <ActionButton
            className={`${secondaryButtonClass} ml-auto`}
            onAction={() => setPaused(site.status === "active")}
          >
            {site.status === "active" ? t("detail.pause") : t("detail.resume")}
          </ActionButton>
        ) : null}
      </div>
      {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}
      <LoginsCard
        site={site}
        isOwner={isOwner}
        perLogin={(approved ?? proposed)?.design?.per_login === true}
        onSignIn={(login) => setLive(login ? { login } : {})}
      />
      {live ? (
        <LiveSignIn
          siteId={site.id}
          host={hostOf(site.login_url ?? site.base_url)}
          login={live.login}
          onClose={() => setLive(null)}
          onSaved={() => {
            setLive(null);
            refresh();
          }}
        />
      ) : null}
      {proposed && tab !== "design" ? (
        <InlineAlert
          tone="warn"
          action={
            <button type="button" className="text-xs underline" onClick={() => select("design")}>
              {t("detail.review")}
            </button>
          }
        >
          {t("detail.proposalWaiting", { version: proposed.version })}
        </InlineAlert>
      ) : null}
      <div role="tablist" aria-label={t("detail.tabsLabel")} className="flex gap-1 overflow-x-auto border-b border-[var(--color-border)]">
        {tabs.map((x) => (
          <button
            key={x}
            type="button"
            role="tab"
            aria-selected={tab === x}
            onClick={() => select(x)}
            className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm ${
              tab === x ? "border-[var(--color-accent)] font-medium" : "border-transparent text-[var(--color-muted)]"
            }`}
          >
            {t(`tabs.${x}`)}
            {x === "design" && proposed ? <span className="ml-1 text-[var(--color-warn-text)]">●</span> : null}
          </button>
        ))}
      </div>
      <div role="tabpanel">
        {tab === "design" ? <DesignTab siteId={site.id} designs={designs} canManage={canManage} people={people} /> : null}
        {tab === "data" && dataSourceId ? (
          <div className="mb-3">
            <InlineAlert tone="info">
              {t("detail.inData")}{" "}
              <Link href={`/data/${dataSourceId}?tab=dictionary`} className="font-medium underline">
                {t("detail.openDictionary")}
              </Link>
              {" · "}
              <Link href={`/chat?new=1&source=${encodeURIComponent(dataSourceId)}`} className="font-medium underline">
                {t("detail.askInChat")}
              </Link>
            </InlineAlert>
          </div>
        ) : null}
        {tab === "data" ? <DataTab siteId={site.id} tables={tables} logins={site.logins} /> : null}
        {tab === "sharing" && grants && dataSourceId ? (
          <p className="mb-3 text-[13px] text-[var(--color-muted)]">
            {t("sharing.separate")}{" "}
            <Link href={`/data/${dataSourceId}?tab=access`} className="font-medium text-[var(--color-accent)] hover:underline">
              {t("sharing.dataAccess")}
            </Link>
          </p>
        ) : null}
        {tab === "runs" ? (
          <RunsTab
            siteId={site.id}
            runs={runs}
            tables={tables}
            canManage={canManage}
            canRefresh={approved !== null}
            defaultMode={site.default_refresh_mode}
          />
        ) : null}
        {tab === "sharing" && grants ? (
          <SharingTab siteId={site.id} ownerId={site.owner_user_id} grants={grants} directory={directory} me={me} />
        ) : null}
        {tab === "schedule" ? (
          <ScheduleTab site={site} entities={designEntities(approved ?? proposed)} canManage={canManage} />
        ) : null}
      </div>
    </div>
  );
}

function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}
