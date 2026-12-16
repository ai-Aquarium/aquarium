"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { Sheet } from "@/components/ui/Sheet";
import { useActivityFinished } from "@/components/ui/useActivityFinished";
import { useActivityRunning } from "@/components/ui/useActivityRunning";
import { useStatusSummary } from "@/components/ui/useStatusSummary";
import { useToolPins } from "@/components/tools/useToolPins";
import { useProjectPins } from "@/components/projects/useProjectPins";
import type { ToolsHealthResponse } from "@/components/tools/toolsModel";
import { useIdleRedirect } from "@/lib/aquarium/useIdleRedirect";
import { useNeedsYou } from "@/lib/landing/needsYou";
import { useNeedsYouCountsByProfile } from "@/lib/landing/needsYouCounts";
import {
  attentionErrorKey,
  incomingSender,
  incomingTitle,
  useIncomings,
  useIncomingsAttention,
  useIncomingsAttentionByProfile,
} from "@/lib/landing/incomings";
import { switchSessionProfile } from "@/components/ProfileSwitcher";
import { UNDO_MS, useUndoToast } from "@/components/ui/UndoToast";
import { useT } from "@/i18n";
import type { ProfileRole } from "@/lib/api/my-profiles";
import type { IncomingItem, ProfileSummary, ProjectPinsResponse, Role, Tool } from "@/types";

import { AgentPicker } from "./AgentPicker";
import { ChatsDrawer, ChatsSidebar, useLeftPanelTab, type LeftTabsSlot } from "./chats";
import { chatsApi, landingChatHref } from "./chats/chatsApi";
import { highlightTermOf, type MessageSearchHit } from "./chats/MessageSearch";
import { displayTitle, type LandingSession } from "./chats/model";
import { LandingChatView } from "./LandingChatView";
import { LandingComposer } from "./LandingComposer";
import { IncomingsPanel, LandingIncomingView } from "./incomings";
import { LandingLayout } from "./LandingLayout";
import { hasPinnedTools, ProjectsView, ToolsView, TopBarView, usePinnedTools, useTopBarsOpen } from "./topbar";
import { targetProfileParam, useLandingAgents } from "./useLandingAgents";
import { useLandingPanels } from "./useLandingPanels";
import { LandingWorkPanel, type NeedsYouFeed } from "./work";
import { needsYouCount, tallyOf } from "./work/NeedsYouPanel";
import { useSuggestedTasks } from "@/components/suggested-tasks/useSuggestedTasks";
import { readViewing } from "@/lib/viewing";

/** What the row or hit that opened a chat already knew about it. */
interface OpenedChat {
  id: string;
  title?: string | null;
  highlight?: string;
}

/**
 * The interactive landing page. One needs-you poll feeds the top-bar badge,
 * the mobile banner, the greeting, the panel, the tab-title count and the app
 * badge, so they can never disagree; likewise one activity poll feeds the
 * running strip, the mobile activity strip and "Working in the background". A chat picked in the sidebar, the
 * drawer or message search opens in the centre column (`/?chat=<id>`, a
 * history push, so Back returns to the composer and a reload re-opens it).
 * The sidebar's Incomings tab (plan A.1) works the same way: a row opens in
 * the centre (`/?incoming=<id>`); on phones the drawer's rows go to
 * `/inbox/<id>?from=landing`. `/?panel=incomings` selects the tab.
 */
export function LandingClient({
  profiles,
  currentProfile,
  accountName,
  accountRole,
  accountRoles,
  storageEnabled = false,
  tools,
  toolHealth,
  initialToolPins,
  initialProjectPins,
}: {
  profiles: ProfileSummary[];
  currentProfile: string;
  accountName?: string | null;
  /** The signed-in principal's role in the current profile. */
  accountRole?: Role | null;
  /** Its role in every profile it is actively enrolled in. */
  accountRoles?: ProfileRole[];
  /** Attachments can be uploaded from the inline chat's composer. */
  storageEnabled?: boolean;
  /** Visible apps for the landing-page pinned ToolsView bar. */
  tools?: Tool[];
  toolHealth?: ToolsHealthResponse["health"];
  /** Initial server-read pins (null/undefined falls back to client fetch). */
  initialToolPins?: string[] | null;
  /** Initial server-read project pins (null/undefined falls back to client fetch). */
  initialProjectPins?: ProjectPinsResponse | null;
}) {
  const status = useStatusSummary();
  const activity = useActivityRunning();
  const finished = useActivityFinished(activity.items);
  const toolPins = useToolPins(initialToolPins);
  const projectPins = useProjectPins(initialProjectPins);
  const topBars = useTopBarsOpen("home");
  const showToolsBar = toolPins.available && hasPinnedTools(tools, toolPins.pins);
  const showProjectsBar = projectPins.available && projectPins.projects.length > 0;
  // Home's server read skips health for a fast first paint; the rows fetched
  // after carry it, so a running pinned app's tile opens the app, not details.
  const pinnedTools = usePinnedTools(toolPins.pins, showToolsBar && !toolHealth);
  const [sessionProfile, setSessionProfile] = useState(currentProfile);
  const { agents, leftProfile, setLeftProfile, rightProfile, setRightProfile } =
    useLandingAgents(profiles, sessionProfile);
  const multiAgent = agents.length > 1;
  const agentNames = useMemo(() => agents.map((p) => p.name), [agents]);
  const leftTarget = targetProfileParam(leftProfile, sessionProfile);
  const rightTarget = targetProfileParam(rightProfile, sessionProfile);

  // Box-wide Needs you drives the top-bar badge, tab title, app badge, and greeting.
  const needsYou = useNeedsYou();
  const suggested = useSuggestedTasks();
  const tally = tallyOf(needsYou);
  const needsYouTotal = needsYouCount(needsYou.count, needsYou.items, suggested, tally);

  // When multiple agents are enrolled, the right panel reads the selected agent's
  // Needs you + suggested tasks independently of the signed-in session.
  const panelNeedsYou = useNeedsYou({
    profile: rightProfile,
    mirrorDocument: false,
    enabled: multiAgent,
  });
  const panelSuggested = useSuggestedTasks(
    multiAgent ? `profile=${encodeURIComponent(rightProfile)}` : "",
    multiAgent,
  );
  const activeNeedsYou = multiAgent ? panelNeedsYou : needsYou;
  const activeSuggested = multiAgent ? panelSuggested : suggested;
  const panelTally = tallyOf(activeNeedsYou);
  const panelNeedsYouCount = needsYouCount(
    activeNeedsYou.count,
    activeNeedsYou.items,
    activeSuggested,
    panelTally,
  );
  const rightCountsRaw = useNeedsYouCountsByProfile(multiAgent ? agentNames : []);
  const rightAgentCounts = useMemo(
    () => ({
      ...rightCountsRaw,
      [rightProfile]: activeNeedsYou.loading ? rightCountsRaw[rightProfile] ?? null : panelNeedsYouCount,
    }),
    [rightCountsRaw, rightProfile, activeNeedsYou.loading, panelNeedsYouCount],
  );

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [needsYouOpen, setNeedsYouOpen] = useState(false);
  const panels = useLandingPanels();

  const { refresh: refreshAllNeedsYou } = needsYou;
  const { refresh: refreshPanelNeedsYou } = panelNeedsYou;
  const feed: NeedsYouFeed = useMemo(
    () => ({
      items: activeNeedsYou.items,
      count: activeNeedsYou.count,
      newIds: new Set(activeNeedsYou.newIds),
      loaded: !activeNeedsYou.loading,
      stale: activeNeedsYou.stale,
      refresh: async () => {
        await Promise.all(
          multiAgent
            ? [refreshPanelNeedsYou(), refreshAllNeedsYou()]
            : [refreshAllNeedsYou()],
        );
      },
    }),
    [
      activeNeedsYou.items,
      activeNeedsYou.count,
      activeNeedsYou.newIds,
      activeNeedsYou.loading,
      activeNeedsYou.stale,
      multiAgent,
      refreshPanelNeedsYou,
      refreshAllNeedsYou,
    ],
  );

  const openNeedsYou = () => {
    needsYou.markSeen();
    // Desktop shows the panel beside the composer; phones open it as a sheet.
    if (window.matchMedia("(min-width: 1024px)").matches) {
      const reveal = () =>
        document.getElementById("needs-you-heading")?.scrollIntoView({ behavior: "smooth", block: "start" });
      if (panels.tasksSize === "minimized" || panels.chatsSize === "maximized") {
        panels.setTasksSize("normal");
        requestAnimationFrame(reveal);
      } else {
        reveal();
      }
    } else {
      setNeedsYouOpen(true);
    }
  };

  const params = useSearchParams();
  const chatId = params?.get("chat") || null;
  const incomingId = chatId ? null : params?.get("incoming") || null;
  const panelParam = params?.get("panel");
  const chatProfile = params?.get("profile") || sessionProfile;
  const [opened, setOpened] = useState<OpenedChat | null>(null);
  const openedChat = opened?.id === chatId ? opened : null;
  const [renamed, setRenamed] = useState<{ id: string; title: string } | null>(null);
  const [chatBusy, setChatBusy] = useState(false);
  useIdleRedirect({ blocked: Boolean(chatId) && chatBusy });

  const openChat = (id: string, profile: string, meta: Omit<OpenedChat, "id">) => {
    const href =
      profile === "default" && sessionProfile !== "default"
        ? `/?chat=${encodeURIComponent(id)}&profile=default`
        : landingChatHref(id, profile);
    // Opening a chat belonging to another profile switches the signed-in session
    // profile just as before, while selecting an agent tile does not.
    if (profile && profile !== sessionProfile) {
      void switchSessionProfile(profile).then((res) => {
        if (res.ok) setSessionProfile(profile);
      });
    }
    // A second press (or Enter) on the open chat adds no history entry.
    if (window.location.pathname + window.location.search !== href) {
      window.history.pushState(null, "", href);
    }
    setOpened({ id, ...meta });
    if (panels.maximized) panels.unmaximize();
  };
  const openSession = (s: LandingSession) =>
    openChat(s.id, s.profile ?? leftProfile, { title: displayTitle(s).text });
  const openMessageHit = (hit: MessageSearchHit) =>
    openChat(hit.session_id, leftProfile, {
      title: hit.title,
      highlight: highlightTermOf(hit.snippet),
    });
  // Back follows the logical parent (Home's composer), never browser history.
  const closeChat = () => window.history.pushState(null, "", "/");

  const ti = useT("incomings");
  const tl = useT("landing");
  const tn = useT("needsYou");
  const [storedTab, storeTab] = useLeftPanelTab();
  // `/?panel=incomings` shows the tab until the user picks one themselves.
  const [tabPicked, setTabPicked] = useState(false);
  const deepLinked = panelParam === "incomings" && !tabPicked;
  const leftTab = deepLinked ? "incomings" : storedTab;
  const pickTab = (tab: typeof storedTab) => {
    setTabPicked(true);
    storeTab(tab);
  };
  useEffect(() => {
    if (panelParam !== "incomings") return;
    // Phones have no sidebar: the deep link opens the drawer on the tab.
    const frame = window.requestAnimationFrame(() => {
      if (!window.matchMedia("(min-width: 1024px)").matches) setDrawerOpen(true);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [panelParam]);
  const attention = useIncomingsAttention(leftProfile, leftTarget);
  const leftCountsRaw = useIncomingsAttentionByProfile(
    multiAgent ? agentNames : [],
    sessionProfile,
  );
  const leftAgentCounts = useMemo(() => {
    const out: Record<string, number | null> = {};
    for (const [k, v] of Object.entries(leftCountsRaw)) out[k] = v.count;
    out[leftProfile] = attention.count ?? out[leftProfile] ?? null;
    return out;
  }, [leftCountsRaw, leftProfile, attention.count]);
  const incomings = useIncomings({
    profile: leftProfile,
    queryProfile: leftTarget,
    enabled: leftTab === "incomings" || Boolean(incomingId),
  });
  const [openedIncoming, setOpenedIncoming] = useState<IncomingItem | null>(null);
  const [incomingError, setIncomingError] = useState<string | null>(null);
  const undo = useUndoToast();
  useEffect(() => {
    if (!incomingError) return;
    const timer = window.setTimeout(() => setIncomingError(null), UNDO_MS);
    return () => window.clearTimeout(timer);
  }, [incomingError]);

  const openIncoming = (item: IncomingItem) => {
    const href = `/?incoming=${encodeURIComponent(item.id)}`;
    if (window.location.pathname + window.location.search !== href) {
      window.history.pushState(null, "", href);
    }
    setOpenedIncoming(item);
    if (panels.maximized) panels.unmaximize();
  };
  const markIncomingDone = async (item: IncomingItem) => {
    setIncomingError(null);
    if (incomingId === item.id) closeChat();
    const res = await incomings.clear(item, "done");
    if (!res.ok) {
      setIncomingError(ti(attentionErrorKey(res)));
      return;
    }
    const who = incomingSender(item) || incomingTitle(item) || item.ref || item.id;
    undo.show(ti("toast.done", { who }), async () => {
      const back = await incomings.reopen(item);
      if (!back.ok) setIncomingError(ti(attentionErrorKey(back)));
    });
  };

  const leftTabs: LeftTabsSlot = {
    tab: leftTab,
    onTabChange: pickTab,
    count: attention.count,
    urgent: attention.urgent,
    renderIncomings: ({ onNavigate, inDrawer }) => (
      <IncomingsPanel
        incomings={incomings}
        activeId={inDrawer ? null : incomingId}
        onOpen={
          inDrawer
            ? leftProfile !== sessionProfile
              ? (item) => {
                  openIncoming(item);
                  onNavigate?.();
                }
              : undefined
            : openIncoming
        }
        onDone={(item) => void markIncomingDone(item)}
        onNavigate={onNavigate}
      />
    ),
  };

  const chats = {
    profile: leftTarget,
    selectedProfile: leftProfile,
    sessionProfile,
    hideNewChatPicker: true,
    profiles: agents,
    activeSessionId: chatId,
    userChatsOnly: true,
    highlightLatest: true,
    messageSearch: (q: string, signal: AbortSignal) =>
      chatsApi.searchMessages(q, signal, leftTarget, readViewing()),
    onOpenMessageHit: openMessageHit,
    onOpenChat: openSession,
    onRenamed: (s: LandingSession, title: string) => setRenamed({ id: s.id, title }),
  };

  const agentHeader = (
    <div className="flex min-w-0 items-baseline gap-2">
      <span className="text-[10px] font-semibold uppercase leading-[14px] tracking-[0.06em] text-[var(--color-muted)]">
        {tl("agentPicker.heading")}
      </span>
      <span className="truncate text-[11px] leading-[14px] text-[var(--color-muted)]">
        {multiAgent ? tl("agentPicker.tapToSwitch") : tl("agentPicker.onlyAgent")}
      </span>
    </div>
  );

  const leftAgentPickerDesktop = (
    <AgentPicker
      profiles={agents}
      value={leftProfile}
      onChange={setLeftProfile}
      counts={leftAgentCounts}
      label={tl("agentPicker.leftGroup")}
      panel="left"
      hideHeader
    />
  );

  const leftAgentPickerDrawer = (
    <AgentPicker
      profiles={agents}
      value={leftProfile}
      onChange={setLeftProfile}
      counts={leftAgentCounts}
      label={tl("agentPicker.leftGroup")}
      panel="left"
    />
  );

  const rightAgentPickerDesktop = (
    <AgentPicker
      profiles={agents}
      value={rightProfile}
      onChange={setRightProfile}
      counts={rightAgentCounts}
      label={tl("agentPicker.rightGroup")}
      panel="right"
      hideHeader
    />
  );

  const rightAgentPickerSheet = (
    <AgentPicker
      profiles={agents}
      value={rightProfile}
      onChange={setRightProfile}
      counts={rightAgentCounts}
      label={tl("agentPicker.rightGroup")}
      panel="right"
    />
  );

  const rightCountSuffix =
    multiAgent && !needsYou.loading
      ? tl("agentPicker.ofTotal", { total: needsYouTotal })
      : undefined;

  return (
    <>
      <LandingLayout
        topBar={
          <>
            <TopBarView
              status={status}
              activity={activity}
              finished={finished}
              needsYou={{
                count: needsYou.loading ? null : needsYouTotal,
                blocking: needsYou.bySeverity.blocking,
                items: needsYou.items,
                stale: needsYou.stale,
              }}
              onOpenNeedsYou={openNeedsYou}
              accountName={accountName}
              accountRole={accountRole}
              accountRoles={accountRoles}
              currentProfile={sessionProfile}
              bars={topBars}
              hasPinned={showProjectsBar || showToolsBar}
              pinned={
                <>
                  {showProjectsBar ? <ProjectsView projects={projectPins.projects} /> : null}
                  {showToolsBar && tools ? (
                    <ToolsView
                      tools={pinnedTools.length > 0 ? pinnedTools : tools}
                      health={toolHealth}
                      pins={toolPins.pins}
                    />
                  ) : null}
                </>
              }
            />
          </>
        }
        sidebarHeader={agentHeader}
        sidebar={<ChatsSidebar {...chats} leftTabs={leftTabs} agentPicker={leftAgentPickerDesktop} />}
        main={
          chatId ? (
            <LandingChatView
              key={`${chatProfile}:${chatId}:${openedChat?.highlight ?? ""}`}
              sessionId={chatId}
              profile={chatProfile}
              title={openedChat?.title}
              renamedTitle={renamed?.id === chatId ? renamed.title : undefined}
              highlight={openedChat?.highlight}
              storageEnabled={storageEnabled}
              visible={!panels.maximized}
              onBusyChange={setChatBusy}
              onClose={closeChat}
            />
          ) : incomingId ? (
            <LandingIncomingView
              key={`${leftProfile}:${incomingId}`}
              id={incomingId}
              profile={leftTarget}
              item={openedIncoming?.id === incomingId ? openedIncoming : incomings.items.find((i) => i.id === incomingId)}
              onClose={closeChat}
              onDone={(item) => void markIncomingDone(item)}
            />
          ) : (
            <LandingComposer
              profiles={agents}
              currentProfile={sessionProfile}
              needsYouCount={needsYouTotal}
              name={accountName}
              onOpenChat={openSession}
              storageEnabled={storageEnabled}
            />
          )
        }
        asideHeader={agentHeader}
        aside={
          <LandingWorkPanel
            agentPicker={rightAgentPickerDesktop}
            profile={rightTarget}
            countSuffix={rightCountSuffix}
            needsYou={feed}
            activity={activity}
            canStart={accountRole !== "viewer"}
            suggested={activeSuggested}
            tally={panelTally}
          />
        }
        chats={{
          size: panels.chatsSize,
          onSizeChange: panels.setChatsSize,
          badge: attention.count,
          badgeUrgent: attention.urgent > 0,
        }}
        tasks={{
          size: panels.tasksSize,
          onSizeChange: panels.setTasksSize,
          badge: activeNeedsYou.loading ? null : panelNeedsYouCount,
          badgeUrgent: activeNeedsYou.bySeverity.blocking > 0,
        }}
        onRestoreLayout={panels.restoreNormal}
        dock={
          <div className="flex gap-2">
            <button
              type="button"
              data-action="open-chats"
              onClick={() => setDrawerOpen(true)}
              className="flex h-11 flex-1 items-center justify-center gap-1.5 rounded-[var(--radius-lg)] border border-[var(--color-border)] bg-[var(--color-surface)] text-sm font-medium"
            >
              Chats
              {attention.count ? (
                <span
                  data-slot="incomings-count"
                  aria-label={ti("tabs.countLabel", { count: attention.count })}
                  className={`rounded-full px-1.5 text-[10px] font-bold leading-4 tabular-nums ${
                    attention.urgent > 0
                      ? "bg-[var(--color-danger)] text-white"
                      : "bg-[var(--color-warn)] text-[var(--color-bg)]"
                  }`}
                >
                  {attention.count >= 99 ? "99+" : attention.count}
                </span>
              ) : null}
            </button>
            <Link
              href="/chat?new=1"
              data-action="new-chat"
              className="flex h-11 flex-1 items-center justify-center rounded-[var(--radius-lg)] bg-[var(--color-accent)] text-sm font-medium text-[var(--color-accent-fg)]"
            >
              + New chat
            </Link>
          </div>
        }
      />
      {needsYouOpen ? (
        <Sheet title={tn("heading")} component="NeedsYouSheet" onClose={() => setNeedsYouOpen(false)}>
          <LandingWorkPanel
            agentPicker={rightAgentPickerSheet}
            profile={rightTarget}
            countSuffix={rightCountSuffix}
            needsYou={feed}
            activity={activity}
            canStart={accountRole !== "viewer"}
            suggested={activeSuggested}
            tally={panelTally}
          />
        </Sheet>
      ) : null}
      <ChatsDrawer
        {...chats}
        leftTabs={leftTabs}
        agentPicker={leftAgentPickerDrawer}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
      />
      {undo.toast}
      {incomingError ? (
        <div className="pointer-events-none fixed inset-x-0 bottom-[calc(var(--coral-clearance)+var(--safe-bottom)+4rem)] z-[60] flex justify-center px-4 lg:bottom-20">
          <p
            role="alert"
            data-component="IncomingsErrorToast"
            className="pointer-events-auto w-full max-w-md rounded-[var(--radius-lg)] border border-[var(--color-danger)] bg-[var(--color-surface-2)] px-4 py-2 text-sm text-[var(--color-fg)] shadow-lg"
          >
            {incomingError}
          </p>
        </div>
      ) : null}
    </>
  );
}
