import type { ReadinessItem } from "@/components/projects/readiness";
import type { ScopeActions } from "@/components/projects/scope/useScopeActions";
import type {
  ClarifyState,
  ProjectBoardView,
  ProjectDetail,
  ProjectDirectivesResponse,
  ProjectDoctorDetail,
  ProjectPlaybookResponse,
} from "@/types";

/** Shared clarify state + actions owned by ProjectDetailView so ScopeTab (left)
 * and ProjectChatPanel (middle) stay in sync. */
export interface ClarifyWorkspace {
  state: ClarifyState | null;
  loadError: string | null;
  reload: () => void;
  actions: ScopeActions;
  /** Focus the middle Project chat panel where questions live. */
  openChat: () => void;
}

/** The project page's tabs, in order. The Dashboard is the landing tab. */
export const PROJECT_TABS = [
  "dashboard",
  "runs",
  "scope",
  "board",
  "outputs",
  "iterations",
  "inputs",
  "reqdoc",
  "skills",
  "plan",
  "settings",
] as const;

export type ProjectTab = (typeof PROJECT_TABS)[number];

export const PROJECT_TAB_LABEL: Record<ProjectTab, string> = {
  dashboard: "Dashboard",
  runs: "Runs",
  scope: "Scope",
  board: "Board",
  outputs: "Outputs",
  iterations: "Iterations",
  inputs: "Inputs",
  reqdoc: "Requirements",
  skills: "Skills",
  plan: "Plan",
  settings: "Settings",
};

export function parseProjectTab(value: string | null | undefined): ProjectTab {
  return (PROJECT_TABS as readonly string[]).includes(value ?? "")
    ? (value as ProjectTab)
    : "dashboard";
}

/** Everything a tab may read. Every tab gets the same props. */
export interface ProjectTabProps {
  project: ProjectDetail;
  board: ProjectBoardView | null;
  playbook: ProjectPlaybookResponse | null;
  directives: ProjectDirectivesResponse | null;
  doctor: ProjectDoctorDetail | null;
  callerUserId: string;
  /** Display names by user id; an id missing here shows as given. */
  people?: Record<string, string>;
  /** Owner, lead or box admin. */
  canLead: boolean;
  readiness: ReadinessItem[];
  runnable: boolean;
  /** Switch tab (and update `?tab=`). */
  onNavigate: (tab: ProjectTab) => void;
  /** Open the "What's changed?" flow, optionally pre-filled. */
  onChangeRequest: (initialText?: string) => void;
  /** Put text into the project chat's composer and bring the chat up. */
  onDiscussInChat?: (text: string) => void;
  /** True when rendered inside a normal (narrow) side panel or phone drawer. */
  compact?: boolean;
  /** Maximize the host side panel to show the full-width view. */
  onMaximize?: () => void;
  /** Shared scope-questions workspace when rendered inside ProjectDetailView. */
  clarify?: ClarifyWorkspace;
}
