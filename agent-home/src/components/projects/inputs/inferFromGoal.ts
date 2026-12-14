import type { ProjectCadence } from "@/types";

/** Server limits from `hermes_cli/projects_db.py` (`GOAL_MAX_CHARS`, `NAME_MAX_CHARS`). */
export const GOAL_MAX_CHARS = 160;
export const NAME_MAX_CHARS = 60;
const OUTPUT_MAX_CHARS = 120;

export type CadencePresetId =
  | "one_off"
  | "daily"
  | "weekdays"
  | "weekly_mon"
  | "weekly_tue"
  | "weekly_wed"
  | "weekly_thu"
  | "weekly_fri"
  | "weekly_sat"
  | "weekly_sun"
  | "monthly"
  | "standing";

export interface CadencePreset {
  id: CadencePresetId;
  cadence: ProjectCadence;
}

export const CADENCE_PRESETS: readonly CadencePreset[] = [
  { id: "one_off", cadence: "one_off" },
  { id: "daily", cadence: "repeatable" },
  { id: "weekdays", cadence: "repeatable" },
  { id: "weekly_mon", cadence: "repeatable" },
  { id: "weekly_tue", cadence: "repeatable" },
  { id: "weekly_wed", cadence: "repeatable" },
  { id: "weekly_thu", cadence: "repeatable" },
  { id: "weekly_fri", cadence: "repeatable" },
  { id: "weekly_sat", cadence: "repeatable" },
  { id: "weekly_sun", cadence: "repeatable" },
  { id: "monthly", cadence: "repeatable" },
  { id: "standing", cadence: "standing" },
] as const;

export interface InferredCadence {
  preset: CadencePresetId;
  cadence: ProjectCadence;
  /** 24-hour clock string like "9:00" or "16:30". */
  time: string;
  /** True when a cadence phrase was detected in the goal text. */
  inferred: boolean;
}

export function cadenceForPreset(preset: CadencePresetId): ProjectCadence {
  return CADENCE_PRESETS.find((p) => p.id === preset)?.cadence ?? "one_off";
}

const PRESET_CRON_TAIL: Partial<Record<CadencePresetId, string>> = {
  daily: "* * *",
  weekdays: "* * 1-5",
  weekly_sun: "* * 0",
  weekly_mon: "* * 1",
  weekly_tue: "* * 2",
  weekly_wed: "* * 3",
  weekly_thu: "* * 4",
  weekly_fri: "* * 5",
  weekly_sat: "* * 6",
  monthly: "1 * *",
};

/**
 * Convert a repeatable preset + 24-hour clock time (e.g. `"weekly_mon"`, `"9:00"`)
 * into a 5-field cron expression accepted by `cron/jobs.py::parse_schedule`.
 * Returns `null` for non-repeatable presets (`one_off`, `standing`).
 */
export function cronScheduleForPreset(
  preset: CadencePresetId,
  time = "9:00",
): string | null {
  const tail = PRESET_CRON_TAIL[preset];
  if (!tail) return null;
  const match = time.trim().match(/^(\d{1,2}):(\d{2})$/);
  const rawHour = match ? Number(match[1]) : 9;
  const rawMinute = match ? Number(match[2]) : 0;
  const hour = rawHour >= 0 && rawHour <= 23 ? rawHour : 9;
  const minute = rawMinute >= 0 && rawMinute <= 59 ? rawMinute : 0;
  return `${minute} ${hour} ${tail}`;
}

const WEEKDAY_PATTERNS: readonly { pattern: RegExp; preset: CadencePresetId }[] = [
  { pattern: /\b(?:(?:every|each)\s+mondays?|on\s+mondays)\b|\bmondays\b|\bevery\s+mon\b/i, preset: "weekly_mon" },
  { pattern: /\b(?:(?:every|each)\s+tuesdays?|on\s+tuesdays)\b|\btuesdays\b|\bevery\s+tues?\b/i, preset: "weekly_tue" },
  { pattern: /\b(?:(?:every|each)\s+wednesdays?|on\s+wednesdays)\b|\bwednesdays\b|\bevery\s+wed\b/i, preset: "weekly_wed" },
  { pattern: /\b(?:(?:every|each)\s+thursdays?|on\s+thursdays)\b|\bthursdays\b|\bevery\s+thurs?\b/i, preset: "weekly_thu" },
  { pattern: /\b(?:(?:every|each)\s+fridays?|on\s+fridays)\b|\bfridays\b|\bevery\s+fri\b/i, preset: "weekly_fri" },
  { pattern: /\b(?:(?:every|each)\s+saturdays?|on\s+saturdays)\b|\bsaturdays\b|\bevery\s+sat\b/i, preset: "weekly_sat" },
  { pattern: /\b(?:(?:every|each)\s+sundays?|on\s+sundays)\b|\bsundays\b|\bevery\s+sun\b/i, preset: "weekly_sun" },
];

const WEEKDAYS_PATTERN =
  /\b(?:every|each)\s+(?:weekday|business\s+day|working\s+day)\b|\bweekdays\b|\bmon(?:day)?\s*(?:to|through|-|–)\s*fri(?:day)?\b/i;

const DAILY_PATTERN =
  /\b(?:every|each)\s+(?:day|morning|afternoon|evening|night)\b|\bdaily\b|\bonce\s+a\s+day\b/i;

const WEEKLY_PATTERN = /\b(?:every|each)\s+week\b|\bweekly\b|\bonce\s+a\s+week\b/i;

const MONTHLY_PATTERN =
  /\b(?:every|each)\s+month\b|\bmonthly\b|\bonce\s+a\s+month\b|\b(?:1st|first|end)\s+of\s+(?:every|each)\s+month\b/i;

const STANDING_PATTERN =
  /\b(?:ongoing|continuously|standing\s+duty|24\/7|as\s+they\s+arrive|whenever\s+(?:a|an|new)\b|keep\s+watching)\b/i;

/** Parse an explicit time like "at 8:30", "at 5pm", "at 14:00", or a time-of-day word. */
function parseTimeOfDay(text: string): string {
  const clock = text.match(/\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b/i);
  if (clock) {
    let hour = Number(clock[1]);
    const minute = clock[2] ?? "00";
    const meridiem = clock[3]?.toLowerCase();
    if (meridiem === "pm" && hour >= 1 && hour <= 11) hour += 12;
    if (meridiem === "am" && hour === 12) hour = 0;
    if (hour >= 0 && hour <= 23 && Number(minute) >= 0 && Number(minute) <= 59) {
      return `${hour}:${minute}`;
    }
  }
  if (/\b(?:every|each)\s+afternoon\b/i.test(text)) return "14:00";
  if (/\b(?:every|each)\s+evening\b/i.test(text)) return "18:00";
  if (/\b(?:every|each)\s+night\b/i.test(text)) return "21:00";
  return "9:00";
}

/**
 * Infer how often a project should run from plain-English goal text.
 *
 * Returns `{ preset: "one_off", cadence: "one_off", time: "9:00", inferred: false }`
 * when no schedule hint is present.
 */
export function inferCadenceFromGoal(text: string): InferredCadence {
  const raw = text.trim();
  if (!raw) {
    return { preset: "one_off", cadence: "one_off", time: "9:00", inferred: false };
  }
  const time = parseTimeOfDay(raw);

  // Specific weekday beats generic "weekly" and "daily" (e.g. "Every Monday morning").
  for (const { pattern, preset } of WEEKDAY_PATTERNS) {
    if (pattern.test(raw)) {
      return { preset, cadence: "repeatable", time, inferred: true };
    }
  }
  if (WEEKDAYS_PATTERN.test(raw)) {
    return { preset: "weekdays", cadence: "repeatable", time, inferred: true };
  }
  if (DAILY_PATTERN.test(raw)) {
    return { preset: "daily", cadence: "repeatable", time, inferred: true };
  }
  if (WEEKLY_PATTERN.test(raw)) {
    return { preset: "weekly_mon", cadence: "repeatable", time, inferred: true };
  }
  if (MONTHLY_PATTERN.test(raw)) {
    return { preset: "monthly", cadence: "repeatable", time, inferred: true };
  }
  if (STANDING_PATTERN.test(raw)) {
    return { preset: "standing", cadence: "standing", time: "9:00", inferred: true };
  }
  return { preset: "one_off", cadence: "one_off", time: "9:00", inferred: false };
}

function trimOnWordBoundary(text: string, maxChars: number): string {
  const clean = text.trim();
  const chars = Array.from(clean);
  if (chars.length <= maxChars) return clean;
  const slice = chars.slice(0, maxChars).join("");
  const lastSpace = slice.lastIndexOf(" ");
  if (lastSpace >= Math.floor(slice.length * 0.5)) {
    return slice.slice(0, lastSpace).replace(/[,:;—–-]+$/, "").trim();
  }
  return slice.trim();
}

function capitalize(text: string): string {
  if (!text) return "";
  return text[0].toUpperCase() + text.slice(1);
}

const LEADING_CADENCE_PREFIX =
  /^(?:(?:every|each)\s+(?:(?:mon|tues?|wed|thurs?|fri|sat|sun)(?:day)?s?|weekday|business\s+day|working\s+day|day|morning|afternoon|evening|night|week|month)|on\s+(?:mon|tues?|wed|thurs?|fri|sat|sun)(?:day)?s?|daily|weekly|monthly|weekdays)(?:\s+(?:morning|afternoon|evening|night))?(?:\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)?(?:\s+on\s+the\s+\d+(?:st|nd|rd|th))?[\s,:;—–-]+/i;

/**
 * Derive a short, editable project name (≤ 60 chars) from the goal text,
 * stripping leading cadence prefixes like "Every Monday, ".
 */
export function inferNameFromGoal(text: string): string {
  const singleLine = text.replace(/\s+/g, " ").trim();
  if (!singleLine) return "";
  const stripped = singleLine.replace(LEADING_CADENCE_PREFIX, "").trim() || singleLine;

  let clause = stripped;
  for (const sep of [".", "—", ":", ";"]) {
    const idx = clause.indexOf(sep);
    if (idx > 0) {
      clause = clause.slice(0, idx);
      break;
    }
  }
  clause = clause.trim();
  if (clause.length > NAME_MAX_CHARS) {
    const andIdx = clause.toLowerCase().indexOf(" and ");
    if (andIdx >= 12 && andIdx <= NAME_MAX_CHARS) {
      clause = clause.slice(0, andIdx).trim();
    }
  }
  return capitalize(trimOnWordBoundary(clause, NAME_MAX_CHARS));
}

const DELIVERABLE_VERB =
  /\b(?:email|send|deliver|produce|write|draft|create|compile|generate|prepare|publish|post|share|build|export)\s+(?:(?:a|an|the|our)\s+)?([^.;\n]+)/i;

/**
 * Derive a first deliverable output title from the goal text (e.g.
 * "email a one-page comparison to the sales team" → "One-page comparison to the sales team").
 */
export function inferOutputFromGoal(text: string): string {
  const singleLine = text.replace(/\s+/g, " ").trim();
  if (!singleLine) return "";
  const match = singleLine.match(DELIVERABLE_VERB);
  if (match && match[1]) {
    const candidate = match[1].replace(/[,.!?]+$/, "").trim();
    if (candidate.length >= 3) {
      return capitalize(trimOnWordBoundary(candidate, OUTPUT_MAX_CHARS));
    }
  }
  return inferNameFromGoal(singleLine);
}

/**
 * Produce the ≤ 160-char goal sentence required by `POST /api/projects`
 * while the full text is sent as `description`.
 */
export function goalSentenceFromText(text: string): string {
  const singleLine = text.replace(/\s+/g, " ").trim();
  if (Array.from(singleLine).length <= GOAL_MAX_CHARS) return singleLine;
  const firstPeriod = singleLine.indexOf(".");
  if (firstPeriod >= 10 && Array.from(singleLine.slice(0, firstPeriod + 1)).length <= GOAL_MAX_CHARS) {
    return singleLine.slice(0, firstPeriod + 1).trim();
  }
  return trimOnWordBoundary(singleLine, GOAL_MAX_CHARS);
}
