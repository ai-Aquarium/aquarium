"use client";

import { useCallback, useEffect, useState, type ComponentType } from "react";

import type { ComposerDraft } from "@/components/chat/Composer";
import { useIsDesktop } from "@/components/projects/chat/ProjectChatDock";
import {
  ProjectChatPanel,
  type ProjectChatData,
} from "@/components/projects/chat/ProjectChatPanel";
import {
  PROJECT_LEFT_SIZE_KEY,
  PROJECT_RIGHT_SIZE_KEY,
  ProjectChatSizeControl,
  ProjectThreePanelLayout,
  type LeftTabMeta,
  type ProjectLeftTab,
  type ProjectPhoneDrawer,
} from "@/components/projects/layout/ProjectThreePanelLayout";
import { useThreePanels } from "@/components/ui/useThreePanels";
import { ProjectLog } from "@/components/projects/log/ProjectLog";
import { Sheet } from "@/components/ui/Sheet";
import { useT } from "@/i18n";

import { AddToProjectSheet } from "@/components/projects/AddToProjectSheet";
import { EditBriefSheet } from "@/components/projects/EditBriefSheet";
import { ProjectCategoryTag } from "@/components/projects/categories/ProjectCategoryTag";
import { useProjectCategories } from "@/components/projects/categories/useProjectCategories";
import { ProjectPinButton } from "@/components/projects/ProjectPinButton";
import { ProjectLifecycleMenu } from "@/components/projects/ProjectLifecycleMenu";
import { ProjectStatusHeader } from "@/components/projects/ProjectStatusHeader";
import { RefBadge } from "@/components/refs/RefBadge";
import { nextAction } from "@/components/projects/dashboard/nextAction";
import {
  extraFindings,
  isRunnable,
  readinessItems,
  type ReadinessItem,
} from "@/components/projects/readiness";
import { revealTarget } from "@/components/projects/revealTarget";
import { durationLabel, tokenCountLabel } from "@/components/projects/format";
import { StartRunSheet } from "@/components/projects/StartRunSheet";
import { SummariseSheet } from "@/components/projects/SummariseSheet";
import {
  CADENCE_GLYPH,
  CADENCE_LABEL,
  HEALTH_LABEL,
} from "@/components/projects/ProjectRow";
import { BusyRegion } from "@/components/ui/BusyRegion";
import { Pill, type Tone } from "@/components/ui/Pill";
import { useRefresh } from "@/components/ui/useRefresh";
import { useProjectEvents } from "@/components/projects/useProjectEvents";
import { ChangeRequestSheet } from "@/components/projects/changes/ChangeRequestSheet";
import { CardsStep } from "@/components/projects/cards/CardsStep";
import { DashboardTab } from "@/components/projects/tabs/DashboardTab";
import { RunsWorkspace } from "@/components/projects/execution/RunsWorkspace";
import { InputsTab } from "@/components/projects/tabs/InputsTab";
import { ScopeTab } from "@/components/projects/tabs/ScopeTab";
import { ChatQuestionsCard } from "@/components/projects/scope/ChatQuestionsCard";
import { ChatUnderstandingCard } from "@/components/projects/scope/ChatUnderstandingCard";
import {
  agreedUnderstanding,
  emptyClarifyState,
  latestRound,
  scopeView,
} from "@/components/projects/scope/clarify";
import { useClarifyState } from "@/components/projects/scope/useClarifyState";
import { useScopeActions } from "@/components/projects/scope/useScopeActions";
import { IterationsTab } from "@/components/projects/tabs/IterationsTab";
import { RequirementsDoc } from "@/components/projects/requirements/RequirementsDoc";
import { OutputsTab } from "@/components/projects/tabs/OutputsTab";
import { PlanStep } from "@/components/projects/plan/PlanStep";
import { usePlanDraftState } from "@/components/projects/plan/usePlanDraftState";
import {
  SHEET_PARTS,
  STEP_PARTS,
  resolveTabParam,
  type ProjectStep,
  type SheetPart,
} from "@/components/projects/tabs/sections";
import { groupInputLinks, inputCount } from "@/components/projects/inputs/inputKinds";
import { revisionState } from "@/components/projects/playbook/revisions";
import { boardTasks } from "@/components/projects/board/model";
import type { CoAuthorContext } from "@/components/projects/chat/ProjectChatPanel";
import { SettingsTab } from "@/components/projects/tabs/SettingsTab";
import { useProjectSkillCandidateCount } from "@/components/projects/skills/store";
import { SkillsTab } from "@/components/projects/tabs/SkillsTab";
import {
  PROJECT_TAB_LABEL,
  type ProjectTab,
  type ProjectTabProps,
} from "@/components/projects/tabs/types";
import type {
  ClarifyState,
  ProjectBoardView,
  ProjectDetail,
  ProjectDirectivesResponse,
  ProjectDoctorDetail,
  ProjectHealth,
  ProjectPlaybookResponse,
  ProjectUsage,
} from "@/types";
import { useTimeLabel } from "@/components/projects/useTimeLabel";
import { currentRunTasks } from "@/components/projects/dashboard/derive";

const HEALTH_TONE: Record<ProjectHealth, Tone> = {
  ok: "success",
  attention: "warning",
  stalled: "danger",
};

const TOOL_BTN =
  "rounded-lg border border-[var(--color-border)] px-3 py-1 text-xs disabled:opacity-50";

const PRIMARY_BTN =
  "rounded-lg bg-[var(--color-accent)] px-3 py-1.5 text-xs font-semibold text-[var(--color-accent-fg)] disabled:opacity-50";

const TAB_COMPONENT: Record<ProjectTab, ComponentType<ProjectTabProps>> = {
  dashboard: DashboardTab,
  runs: RunsWorkspace,
  scope: ScopeTab,
  board: CardsStep,
  outputs: OutputsTab,
  iterations: IterationsTab,
  inputs: InputsTab,
  reqdoc: RequirementsDoc,
  plan: PlanStep,
  settings: SettingsTab,
  skills: SkillsTab,
};

/** What the docked project chat opens with (loaded by the page). */
export type ProjectChat = ProjectChatData;

/**
 * `/projects/[slug]` — the one place (§13): a slim header, then a sticky
 * journey bar (the one next button) over the live status bar, an
 * then Planning / Execution / Log (2026-11-22 redesign) with the project chat
 * docked on the right (a tab of its own on a phone). Skills and Settings live
 * in the ⋯ sheet; old `?tab=` links map onto the section that now holds them. Fan-out safe by construction — each separately-fetched resource
 * arrives as `| null` and its panel says "unavailable" instead of failing
 * the page (§16).
 */
export function ProjectDetailView({
  project,
  board,
  playbook,
  directives,
  doctor = null,
  callerUserId,
  isInstanceAdmin,
  initialTab,
  chat,
  people,
}: {
  project: ProjectDetail;
  board: ProjectBoardView | null;
  playbook: ProjectPlaybookResponse | null;
  directives: ProjectDirectivesResponse | null;
  /** Server-side findings the local checklist cannot see (§9.2). */
  doctor?: ProjectDoctorDetail | null;
  /** The signed-in principal's user id — the lifecycle gate (§13). */
  callerUserId: string;
  /** Box-wide owner/admin outranks the per-project matrix (§11). */
  isInstanceAdmin: boolean;
  /** From `?tab=`; see `resolveTabParam` (anything unknown opens Planning). */
  initialTab?: string;
  /** The docked chat's conversations; without it the dock says chat is unavailable. */
  chat?: ProjectChat;
  /** Display names by user id, for who made a plan version. */
  people?: Record<string, string>;
}) {
  const timeLabel = useTimeLabel();
  const { refresh, refreshing } = useRefresh();
  const [addOpen, setAddOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const { categories } = useProjectCategories();
  const [summariseOpen, setSummariseOpen] = useState(false);

  const callerRole =
    project.members.find((member) => member.user_id === callerUserId)?.role ??
    null;
  const canLead =
    isInstanceAdmin ||
    project.owner_user_id === callerUserId ||
    callerRole === "lead";
  const canAct = canLead || callerRole === "member";

  const readiness = readinessItems(project, playbook);
  const runnable = isRunnable(readiness);
  const findings = extraFindings(doctor, readiness);
  const hasPlan =
    Boolean(playbook?.active) || (playbook?.revisions?.length ?? 0) > 0;
  const planDraft = usePlanDraftState(project.slug, {
    enabled: !project.archived && playbook != null && !hasPlan,
    version: playbook,
  });
  const agentWriting = planDraft.status === "running" ? "plan" : null;

  // §12 live updates: a run promoted in the background becomes visible
  // without a manual reload — the poller refreshes when the event head
  // moves (E3).
  useProjectEvents(project.slug);

  const blockedCount =
    board?.columns
      .flatMap((column) => column.tasks)
      .filter((task) => task.status === "blocked").length ?? 0;

  const t = useT("projects");
  const tExec = useT("execution");
  const [target] = useState(() => resolveTabParam(initialTab));
  const [leftTab, setLeftTab] = useState<ProjectLeftTab>(
    target.view === "plan" || target.view === "cards" ? target.view : "requirements",
  );
  const [phoneDrawer, setPhoneDrawer] = useState<ProjectPhoneDrawer>(null);
  const panels = useThreePanels({
    leftKey: PROJECT_LEFT_SIZE_KEY,
    rightKey: PROJECT_RIGHT_SIZE_KEY,
    initialMaximized: target.view === "runs" ? "right" : null,
  });
  const { setLeftSize, setRightSize, unmaximize } = panels;
  const [sheet, setSheet] = useState<SheetPart | null>(target.sheet ?? null);
  const [sheetPart, setSheetPart] = useState<SheetPart>(
    target.sheet ?? "skills",
  );
  const desktop = useIsDesktop();
  // The step the chat co-authors: Runs while that panel is in front.
  const activeStep: ProjectStep =
    panels.rightSize === "maximized" || phoneDrawer === "runs" ? "runs" : leftTab;
  const writeTabParam = (value: string | null) => {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    if (!value || value === "requirements") url.searchParams.delete("tab");
    else url.searchParams.set("tab", value);
    window.history.replaceState(null, "", url.toString());
  };
  const scrollTo = (part: ProjectTab) => {
    if (typeof window === "undefined") return;
    window.requestAnimationFrame(() =>
      document
        .getElementById(`project-section-${part}`)
        ?.scrollIntoView({ block: "start" }),
    );
  };
  // Scroll to a deep-linked section part if `?tab=` named one.
  useEffect(() => {
    if (target.part) scrollTo(target.part);
  }, [target]);
  // "Discuss in chat" (a run comparison): fill the centre chat's composer.
  const [startRunOpen, setStartRunOpen] = useState(false);
  const [composerDraft, setComposerDraft] = useState<ComposerDraft | undefined>(undefined);
  const selectLeftTab = useCallback((next: ProjectLeftTab) => {
    setLeftTab(next);
    writeTabParam(next);
  }, []);
  const showRuns = useCallback(() => {
    if (desktop) setRightSize("maximized");
    else setPhoneDrawer("runs");
  }, [desktop, setRightSize, setPhoneDrawer]);
  const [initialClarify] = useState<ClarifyState | null>(() =>
    project.clarify?.status === "not_started" ? emptyClarifyState(project.clarify) : null,
  );
  const clarifyHandle = useClarifyState(project.slug, {
    initial: initialClarify,
    version: project,
  });
  const scopeActions = useScopeActions(project.slug, clarifyHandle.apply);
  const clarifyView = clarifyHandle.state ? scopeView(clarifyHandle.state) : null;
  const questionsInChat = Boolean(
    clarifyHandle.state &&
      clarifyHandle.state.job.status !== "running" &&
      (clarifyView === "open" || clarifyView === "answered") &&
      latestRound(clarifyHandle.state),
  );
  const openChat = useCallback(() => {
    unmaximize();
    setPhoneDrawer(null);
  }, [unmaximize, setPhoneDrawer]);
  // An old tab name (a readiness link, a dashboard card): open its panel
  // and scroll to it, or open the ⋯ sheet on Skills / Settings / Log.
  const leftMinimized = panels.leftSize === "minimized";
  const selectTab = useCallback(
    (next: ProjectTab) => {
      if (
        next === "scope" &&
        (questionsInChat ||
          project.clarify?.status === "open" ||
          project.clarify?.status === "answered")
      ) {
        openChat();
        writeTabParam("scope");
        return;
      }
      const to = resolveTabParam(next);
      if (to.sheet) {
        setSheetPart(to.sheet);
        setSheet(to.sheet);
        return;
      }
      if (to.view === "runs") {
        showRuns();
      } else if (to.view === "chat") {
        unmaximize();
        setPhoneDrawer(null);
      } else {
        setLeftTab(to.view);
        if (!desktop) setPhoneDrawer("steps");
        else if (leftMinimized) setLeftSize("normal");
      }
      writeTabParam(to.part ?? to.view);
      if (to.part) scrollTo(to.part);
    },
    [
      desktop,
      leftMinimized,
      openChat,
      project.clarify?.status,
      questionsInChat,
      setLeftSize,
      showRuns,
      unmaximize,
    ],
  );
  // Open the tab that fixes a readiness gap, then scroll to and ring its field.
  const reveal = useCallback(
    (item: ReadinessItem) => {
      if (item.tab) selectTab(item.tab);
      if (item.target) revealTarget(item.target);
    },
    [selectTab],
  );
  const [changeOpen, setChangeOpen] = useState(false);
  const [changeText, setChangeText] = useState<string | undefined>(undefined);
  const openChange = (initialText?: string) => {
    setChangeText(initialText);
    setChangeOpen(true);
  };

  const triageCount =
    board?.columns
      .flatMap((column) => column.tasks)
      .filter((task) => task.status === "triage").length ?? 0;
  const skillCandidates = useProjectSkillCandidateCount(project.slug);
  const needsYou = blockedCount + triageCount;
  // "Open project" on a chat's project card (`?chat=open`): carry on in the
  // centre chat (no side panel in front of it).
  useEffect(() => {
    const id = window.setTimeout(() => {
      const url = new URL(window.location.href);
      if (url.searchParams.get("chat") !== "open") return;
      url.searchParams.delete("chat");
      window.history.replaceState(null, "", url.toString());
      unmaximize();
    }, 0);
    return () => window.clearTimeout(id);
  }, [unmaximize]);
  const discussInChat = (text: string) => {
    setComposerDraft((prev) => ({ text, seq: (prev?.seq ?? 0) + 1 }));
    unmaximize();
    setPhoneDrawer(null);
  };
  const tabProps: ProjectTabProps = {
    project,
    people,
    board,
    playbook,
    directives,
    doctor,
    callerUserId,
    canLead,
    readiness,
    runnable,
    onNavigate: selectTab,
    onChangeRequest: openChange,
    onDiscussInChat: discussInChat,
    clarify: {
      state: clarifyHandle.state,
      loadError: clarifyHandle.loadError,
      reload: clarifyHandle.reload,
      actions: scopeActions,
      openChat,
    },
  };
  const planUnderstanding =
    (clarifyHandle.state ? agreedUnderstanding(clarifyHandle.state) : null) ??
    project.clarify?.understanding ??
    null;
  const clarifyOverlay =
    questionsInChat && clarifyHandle.state ? (
      <ChatQuestionsCard
        state={clarifyHandle.state}
        actions={scopeActions}
        readOnly={!canLead || project.archived}
        onNavigate={selectTab}
      />
    ) : null;
  const activePlanRev = playbook?.active?.rev ?? null;
  const planAwaitingApproval =
    !playbook?.active ||
    (playbook.revisions ?? []).some((r) => revisionState(r, activePlanRev) === "proposed");
  const showUnderstanding =
    !clarifyOverlay && leftTab === "plan" && planAwaitingApproval && Boolean(planUnderstanding);
  const clarifySummary =
    scopeActions.draftRefusal || showUnderstanding ? (
      <div className="flex flex-col gap-2">
        {scopeActions.draftRefusal ? (
          <div
            role="alert"
            data-component="ChatDraftRefusal"
            className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200"
          >
            <span>{t("scopeChat.draftRefused", { detail: scopeActions.draftRefusal })}</span>
            <button
              type="button"
              className="underline"
              data-appmcp-hint="Open the project plan tab"
              onClick={() => {
                scopeActions.clearDraftRefusal();
                selectTab("plan");
              }}
            >
              {t("scopeChat.openPlan")}
            </button>
          </div>
        ) : null}
        {showUnderstanding && planUnderstanding ? (
          <ChatUnderstandingCard
            understanding={planUnderstanding}
            onSuggestEdit={!project.archived ? discussInChat : undefined}
          />
        ) : null}
      </div>
    ) : null;
  const inputGroups = groupInputLinks(project.links);
  // The current run's cards, not every run's (12 cards for a 6-step run 2).
  const cardCount = board
    ? currentRunTasks(project, board).length
    : (project.card_rollup?.total ?? 0);
  const leftMeta: Record<ProjectLeftTab, LeftTabMeta> = {
    requirements: {
      pill: inputCount(inputGroups) ? String(inputCount(inputGroups)) : undefined,
      warn: (project.clarify?.open_count ?? 0) > 0,
      note:
        (project.clarify?.open_count ?? 0) > 0
          ? `${project.clarify!.open_count} open questions`
          : undefined,
    },
    plan: {
      pill: playbook?.active ? `v${playbook.active.rev}` : undefined,
    },
    cards: {
      pill: cardCount ? String(cardCount) : undefined,
      warn: needsYou > 0,
    },
  };
  const action = nextAction(
    project,
    board,
    readiness,
    playbook,
    undefined,
    canLead,
    tExec,
  );

  const meta = [
    project.status,
    CADENCE_LABEL[project.cadence],
    project.schedule ??
      (project.pending_schedule
        ? t("pendingScheduleBadge", { schedule: project.pending_schedule })
        : undefined),
    project.schedule && project.schedule_paused
      ? t("schedulePause.badge").toLowerCase()
      : project.next_run_at != null
        ? `next ${timeLabel(project.next_run_at, "day")}`
        : undefined,
    project.autonomy,
  ]
    .filter(Boolean)
    .join(" · ");

  // The header's one ⋯ menu (was two): lifecycle actions + the More sheet.
  const openMore = () => {
    setSheetPart("skills");
    setSheet("skills");
  };
  const SheetSection = sheetPart === "log" ? null : TAB_COMPONENT[sheetPart];

  const latestRunNo = project.runs.length
    ? Math.max(...project.runs.map((r) => r.run_no))
    : null;
  const nInputs = inputCount(groupInputLinks(project.links));
  const stepDefs: Record<ProjectStep, { name: string; sees: string[]; suggestions: string[] }> = {
    requirements: {
      name: t("steps.requirements"),
      sees: [
        `${t("steps.requirements")} (${t("coauthor.editing")})`,
        `${nInputs} ${t("coauthor.sources")}`,
        playbook?.active ? `Plan v${playbook.active.rev} (${t("coauthor.readOnly")})` : "",
      ].filter(Boolean),
      suggestions: [t("coauthor.sug.req1"), t("coauthor.sug.req2"), t("coauthor.sug.req3")],
    },
    plan: {
      name: playbook?.active ? `Plan v${playbook.active.rev}` : t("steps.plan"),
      sees: [
        playbook?.active ? `Plan v${playbook.active.rev} (${t("coauthor.editing")})` : t("steps.plan"),
        `${nInputs} ${t("coauthor.sources")}`,
      ].filter(Boolean),
      suggestions: [t("coauthor.sug.plan1"), t("coauthor.sug.plan2"), t("coauthor.sug.plan3")],
    },
    cards: {
      name: t("steps.cards"),
      sees: [
        `${t("steps.cards")} (${t("coauthor.editing")})`,
        playbook?.active ? `Plan v${playbook.active.rev} (${t("coauthor.readOnly")})` : "",
      ].filter(Boolean),
      suggestions: [t("coauthor.sug.cards1"), t("coauthor.sug.cards2")],
    },
    runs: {
      name: latestRunNo ? `Runs · R${latestRunNo}` : t("steps.runs"),
      sees: [
        latestRunNo ? `Runs R1–R${latestRunNo} (${t("coauthor.readOnly")})` : t("steps.runs"),
        playbook?.active ? `Plan v${playbook.active.rev} (${t("coauthor.readOnly")})` : "",
      ].filter(Boolean),
      suggestions: [t("coauthor.sug.runs1"), t("coauthor.sug.runs2")],
    },
  };
  const stepDef = stepDefs[activeStep];
  const coAuthorContext: CoAuthorContext = {
    label: stepDef.name,
    stepName: stepDef.name,
    seesCount: stepDef.sees.length,
    seesList: stepDef.sees,
    suggestions: stepDef.suggestions,
  };
  const coAuthorNeedsYou =
    (chat?.timeline?.proposals?.filter((pp) => !pp.active).length ?? 0) +
    boardTasks(board).reduce((n, tk) => n + (tk.pending_approvals?.length ?? 0), 0);

  return (
    <div
      data-component="ProjectDetailView"
      data-active-view={activeStep}
      className="flex min-w-0 flex-col gap-4"
    >
      {/* ── Title band: full width, above both columns ─────────────────── */}
      <BusyRegion
        busy={refreshing}
        label={refreshing ? "Talking to the agent…" : undefined}
      >
        <div
          data-component="ProjectTitleCard"
          className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3 sm:p-4"
        >
        <header
          id="project-header"
          data-component="ProjectTitleBand"
        >
          <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
            {/* left: the page title with the tools directly beneath it */}
            <div className="flex min-w-0 flex-col gap-2">
              <p
                aria-hidden
                className="flex min-w-0 items-center gap-2 text-xl font-semibold tracking-tight text-[var(--color-fg)] lg:text-2xl"
              >
                {project.ref ? <RefBadge value={project.ref} /> : null}
                <span className="min-w-0 [overflow-wrap:anywhere]">
                  {project.name}
                </span>
              </p>
              {!project.archived ? (
                <div
                  data-component="ProjectToolbar"
                  role="toolbar"
                  aria-label="Project tools"
                  className="flex flex-wrap items-center gap-1.5"
                >
                  <button
                    type="button"
                    onClick={() => setAddOpen(true)}
                    className={TOOL_BTN}
                  >
                    Add
                  </button>
                  {canLead ? (
                    <button
                      type="button"
                      onClick={() => setEditOpen(true)}
                      className={TOOL_BTN}
                    >
                      Edit
                    </button>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => setSummariseOpen(true)}
                    className={TOOL_BTN}
                  >
                    {project.summary ? "Update summary" : "Summarise"}
                  </button>
                  {project.goal || project.usage || project.summary ? (
                    <details
                      data-component="ProjectAbout"
                      className="group min-w-[16rem] basis-full sm:basis-auto"
                    >
                      <summary className="cursor-pointer select-none text-xs font-medium text-[var(--color-muted)]">
                        About
                      </summary>
                      {project.goal ? (
                        <p className="mt-1 text-sm text-[var(--color-muted)]">
                          {project.goal}
                        </p>
                      ) : null}
                      {project.usage ? (
                        <ProjectUsageLine usage={project.usage} />
                      ) : null}
                      {project.summary ? (
                        <div
                          data-component="ProjectSummary"
                          className="mt-2 rounded-xl bg-[var(--color-surface-2)] px-3 py-2 text-sm"
                        >
                          <p className="italic">{project.summary}</p>
                          {project.summary_at != null ? (
                            <p className="mt-1 text-xs text-[var(--color-muted)]">
                              Summarised {timeLabel(project.summary_at, "ago")}
                            </p>
                          ) : null}
                        </div>
                      ) : null}
                    </details>
                  ) : null}
                </div>
              ) : null}
              {project.archived ? (
                <p className="text-sm text-[var(--color-muted)]">
                  This project is archived — restore it (⋯) to run it again.
                </p>
              ) : null}
            </div>

            {/* right: one meta line + one attention pill, actions beneath */}
            <div className="flex flex-col gap-2 sm:items-end">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  aria-hidden
                  className="text-lg leading-none text-[var(--color-muted)]"
                >
                  {CADENCE_GLYPH[project.cadence]}
                </span>
                <span className="text-sm text-[var(--color-muted)]">{meta}</span>
                <ProjectCategoryTag
                  categories={categories}
                  categoryId={project.category_id}
                />
                <Pill tone={HEALTH_TONE[project.health]}>
                  {HEALTH_LABEL[project.health]}
                  {needsYou > 0 ? ` · ${needsYou}` : ""}
                </Pill>
              </div>
              <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
                <button
                  type="button"
                  data-appmcp-hint="Opens the latest run's outputs"
                  onClick={() => selectTab("outputs")}
                  className={TOOL_BTN}
                >
                  {t("steps.latestOutputs")}
                </button>
                {hasPlan ? (
                  <button
                    type="button"
                    data-action="start-run"
                    data-appmcp-hint="Opens the dialog to start a new run"
                    onClick={() => setStartRunOpen(true)}
                    className={activeStep === "runs" ? PRIMARY_BTN : TOOL_BTN}
                  >
                    {t("steps.startRun")}
                  </button>
                ) : null}
                <ProjectPinButton projectId={project.id} name={project.name} />
                <ProjectLifecycleMenu
                  project={project}
                  callerUserId={callerUserId}
                  isInstanceAdmin={isInstanceAdmin}
                  onOpenMore={openMore}
                  badge={skillCandidates || undefined}
                />
              </div>
            </div>
          </div>
        </header>
        <ProjectStatusHeader
          project={project}
          board={board}
          action={action}
          readiness={readiness}
          runnable={runnable}
          findings={findings}
          canLead={canLead}
          canAct={canAct}
          onNavigate={selectTab}
          onReveal={reveal}
          onChangeRequest={openChange}
          agentWriting={agentWriting}
        />
        </div>
      </BusyRegion>

      {/* ── Three-panel workspace: Steps (left) · Chat (middle) · Runs (right) ── */}
      <ProjectThreePanelLayout
        leftTab={leftTab}
        onSelectLeftTab={selectLeftTab}
        leftMeta={leftMeta}
        leftSize={panels.leftSize}
        onLeftSizeChange={panels.setLeftSize}
        leftBadge={needsYou > 0 ? needsYou : cardCount > 0 ? cardCount : null}
        leftBadgeUrgent={needsYou > 0}
        rightSize={panels.rightSize}
        onRightSizeChange={panels.setRightSize}
        centerMaximized={panels.centerMaximized}
        runsCount={project.runs.length}
        onRestoreLayout={panels.restoreNormal}
        phoneDrawer={phoneDrawer}
        onPhoneDrawerChange={setPhoneDrawer}
        renderLeft={({ maximized }) => (
          <div className="flex min-w-0 flex-col gap-6">
            {STEP_PARTS[leftTab].map((part) => {
              const Section = TAB_COMPONENT[part];
              return (
                <section
                  key={part}
                  id={`project-section-${part}`}
                  data-section={part}
                  className="flex min-w-0 scroll-mt-4 flex-col gap-2"
                >
                  {part === "reqdoc" || part === "board" || part === "plan" ? null : (
                    <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
                      {part === "scope" ? t("brief") : PROJECT_TAB_LABEL[part]}
                    </h2>
                  )}
                  <Section
                    {...tabProps}
                    compact={!maximized}
                    onMaximize={() => panels.setLeftSize("maximized")}
                  />
                </section>
              );
            })}
          </div>
        )}
        center={
          <ProjectChatPanel
            embedded
            slug={project.slug}
            projectId={project.id}
            chat={chat ?? null}
            hidden={
              desktop
                ? panels.maximized === "left" || panels.maximized === "right"
                : phoneDrawer !== null
            }
            headerAction={
              <ProjectChatSizeControl
                maximized={panels.centerMaximized}
                onMaximizedChange={panels.setCenterMaximized}
              />
            }
            composerDraft={composerDraft}
            context={coAuthorContext}
            needsYou={coAuthorNeedsYou}
            playbook={playbook}
            clarifyOverlay={clarifyOverlay}
            clarifySummary={clarifySummary}
          />
        }
        renderRight={({ maximized }) => (
          <div className="flex min-w-0 flex-col gap-6">
            {(maximized ? STEP_PARTS.runs : (["runs"] as const)).map((part) => {
              const Section = TAB_COMPONENT[part];
              return (
                <section
                  key={part}
                  id={`project-section-${part}`}
                  data-section={part}
                  className="flex min-w-0 scroll-mt-4 flex-col gap-2"
                >
                  {part === "runs" ? null : (
                    <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted)]">
                      {PROJECT_TAB_LABEL[part]}
                    </h2>
                  )}
                  <Section
                    {...tabProps}
                    compact={!maximized}
                    onMaximize={() => panels.setRightSize("maximized")}
                  />
                </section>
              );
            })}
          </div>
        )}
      />

      {sheet ? (
        <Sheet
          title={t("more.title")}
          side
          wide
          component="ProjectMoreSheet"
          onClose={() => setSheet(null)}
        >
          <div
            role="tablist"
            aria-label={t("more.title")}
            className="mb-3 flex gap-1"
          >
            {SHEET_PARTS.map((part) => (
              <button
                key={part}
                type="button"
                role="tab"
                aria-selected={sheetPart === part}
                data-tab={part}
                onClick={() => setSheetPart(part)}
                className={`h-9 rounded-[var(--radius-md)] px-3 text-sm ${
                  sheetPart === part
                    ? "bg-[var(--color-surface-2)] font-semibold text-[var(--color-fg)]"
                    : "text-[var(--color-muted)] hover:text-[var(--color-fg)]"
                }`}
              >
                {part === "log" ? t("tabs.log") : PROJECT_TAB_LABEL[part]}
              </button>
            ))}
          </div>
          <section
            id={`project-section-${sheetPart}`}
            data-section={sheetPart}
            className="flex min-w-0 flex-col gap-2"
          >
            {sheetPart === "log" || SheetSection == null ? (
              <ProjectLog project={project} />
            ) : (
              <SheetSection {...tabProps} />
            )}
          </section>
        </Sheet>
      ) : null}

      {addOpen ? (
        <AddToProjectSheet
          onClose={() => {
            setAddOpen(false);
            refresh();
          }}
          fixedSlug={project.slug}
          fixedName={project.name}
        />
      ) : null}

      {summariseOpen ? (
        <SummariseSheet
          slug={project.slug}
          initial={project.summary ?? ""}
          onClose={() => {
            setSummariseOpen(false);
            refresh();
          }}
        />
      ) : null}

      {changeOpen ? (
        <ChangeRequestSheet
          project={project}
          playbook={playbook}
          directives={directives}
          initialText={changeText}
          onClose={() => {
            setChangeOpen(false);
            refresh();
          }}
        />
      ) : null}

      {startRunOpen ? (
        <StartRunSheet
          project={project}
          playbook={playbook}
          onClose={() => setStartRunOpen(false)}
          onStarted={showRuns}
        />
      ) : null}

      {editOpen ? (
        <EditBriefSheet
          project={project}
          onClose={() => {
            setEditOpen(false);
            refresh();
          }}
        />
      ) : null}
    </div>
  );
}

/**
 * "Used so far: 1h 37m over 2 runs · 1.45M tokens" — the project's basic
 * cost at a glance. Tokens are what the model read and wrote; prompt text
 * re-read from the provider's cache is billed far cheaper, so it is shown
 * apart instead of inflating the total.
 */
export function ProjectUsageLine({ usage }: { usage: ProjectUsage }) {
  const runs = `${usage.runs} run${usage.runs === 1 ? "" : "s"}`;
  const tokens = usage.tokens;
  return (
    <p
      data-component="ProjectUsage"
      className="mt-1 text-xs text-[var(--color-muted)]"
    >
      <span className="font-medium text-[var(--color-fg)]">Used so far:</span>{" "}
      {usage.runs === 0
        ? "no runs yet"
        : `${durationLabel(usage.run_seconds)} over ${runs}`}
      {" · "}
      {tokens == null ? (
        "tokens not recorded"
      ) : (
        <span
          title={`${tokens.input_tokens.toLocaleString()} read, ${tokens.output_tokens.toLocaleString()} written, ${tokens.cache_read_tokens.toLocaleString()} re-read from cache, in ${tokens.calls.toLocaleString()} model calls`}
        >
          {tokenCountLabel(tokens.total)} tokens
          {tokens.total > 0
            ? ` (${tokenCountLabel(tokens.input_tokens)} read, ${tokenCountLabel(tokens.output_tokens)} written)`
            : ""}
          {tokens.cache_read_tokens > 0
            ? ` + ${tokenCountLabel(tokens.cache_read_tokens)} re-read from cache`
            : ""}
        </span>
      )}
    </p>
  );
}
