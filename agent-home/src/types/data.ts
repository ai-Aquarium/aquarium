/** Data dictionary (plan 2026-11-14-001): Supabase data sources and what their tables mean. */

export type DataAccess = "read" | "propose" | "manage";
export type DataGrantLevel = "read" | "propose";
export type DictionaryStatus = "approved" | "draft" | "not_described";

export interface SchemaDriftItem {
  table: string;
  change: "added" | "removed" | "columns";
  detail?: { columns?: string[]; added?: string[]; removed?: string[] };
}

/** Engine of a connected database (`kind: "connection"`, plan Phase 7). */
export type DataEngine = "mssql" | "mysql" | "postgres" | "sqlite";

/** Whether the agent can reach a source right now. */
export interface DataSourceHealth {
  state: "ok" | "attention" | "untested" | "builtin";
  checked_at?: string | null;
  detail?: string | null;
}

/** Hermes' hourly check of a connection source (it also keeps the connection open). */
export interface DataSourceHealthCheck {
  status: "ok" | "failed" | null;
  error?: string | null;
  checked_at?: string | null;
}

export interface DataSource {
  id: string;
  kind: "app" | "site" | "connection";
  health?: DataSourceHealth | DataSourceHealthCheck | null;
  /** Schemas the first study covers (connection sources). */
  study_schemas?: string[];
  name: string;
  owner_user_id: string;
  site_id: string | null;
  /** Engine behind the source; connection sources also carry their Settings connection. */
  engine?: "postgres" | "mssql" | "mysql" | "sqlite";
  connection?: string | null;
  ref?: string | null;
  access: DataAccess;
  status?: DictionaryStatus;
  approved_version?: number | null;
  approved_at?: string | null;
  tables_described?: number;
  draft_version?: number | null;
  draft_changes?: number;
  schema_checked_at?: string | null;
  schema_drift?: SchemaDriftItem[];
  /** The person may run Improve dictionary: the source's owner, an admin or the box owner. */
  can_improve?: boolean;
  /** An Improve dictionary run is going on this source now. */
  improving?: boolean;
  /** Aquarium data only: the box owner or an admin, who see the Admin queries list. */
  sees_admin_queries?: boolean;
}

/** The Admin queries list's outcome filter; Hermes maps each to the outcomes it records. */
export type AdminQueryFilter = "ran" | "denied" | "refused" | "failed";

/** One `site_db.admin_query` request: who asked, the (redacted) SQL and how it ended. */
export interface AdminQuery {
  id: string;
  user_id: string;
  role: string;
  session_id: string;
  /** The chat to open, only when the viewer may open it; null hides the link. */
  chat_id: string | null;
  chat_title: string | null;
  /** ok, denied, timeout, blocked, notify_failed, refused, invalid or failed. */
  outcome: string;
  sql: string;
  reason: string;
  ms: number;
  rows: number;
  truncated: boolean;
  created_at: string | null;
}

export interface AdminQueryPage {
  queries: AdminQuery[];
  total: number;
  keep_days: number;
}

export type ImproveTool = "joins" | "mine" | "eval";

export interface ImproveTools {
  joins: { available: boolean };
  mine: { available: boolean; queries: number };
  eval: { available: boolean; questions: number };
}

export interface ImproveRun {
  id: string;
  source_id: string;
  tools: ImproveTool[];
  schemas: string[];
  started_by: string;
  status: "running" | "done" | "failed" | "stopped";
  step: ImproveTool | null;
  progress: { done: number; total: number } | null;
  results: {
    joins?: { error?: string; confirmed?: number; likely?: number; left_out?: { from: string; to: string; containment: number | null }[]; left_out_count?: number; draft_version?: number | null };
    mine?: { error?: string; queries?: number; metrics?: number; examples?: number; draft_version?: number | null };
    eval?: { error?: string; questions?: number; with?: number; without?: number; lift?: number; broken?: number };
  };
  started_at: number;
  finished_at: number | null;
}

export interface ImproveState {
  run: ImproveRun | null;
  tools: ImproveTools;
}

export interface EvalQuestion {
  id: string;
  question: string;
  expected: string;
  created_at: string | null;
}

export interface DictionaryEntry {
  meaning: string;
  row: string;
  grain: string;
  /** Set when the schema check found this table no longer matches the dictionary. */
  stale?: boolean;
  columns: Record<string, string>;
  joins: { to: string; on: string; note: string }[];
  metrics: { name: string; definition: string; sql: string }[];
  examples: { question: string; sql: string }[];
}

export interface DictionaryEntries {
  tables: Record<string, DictionaryEntry>;
  glossary: { term: string; definition: string }[];
}

export interface DictionaryChange {
  table: string;
  origin: string;
  by: string;
  note: string;
}

export interface DictionaryVersion {
  version: number;
  status: "draft" | "approved" | "superseded" | "rejected";
  based_on: number | null;
  changes: DictionaryChange[];
  proposed_by: string;
  proposed_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  entries?: DictionaryEntries;
  changed_tables?: string[];
  /** Changes whenever the draft's content does; Approve sends it back. */
  revision?: string | null;
}

export interface DataSourceDoc {
  source: DataSource;
  approved: DictionaryVersion | null;
  draft?: DictionaryVersion | null;
  schema_drift?: SchemaDriftItem[];
}

export interface DataGrant {
  user_id: string;
  grant: DataGrantLevel;
  granted_by: string;
  created_at: string | null;
}
