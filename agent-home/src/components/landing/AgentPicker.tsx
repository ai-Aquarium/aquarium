"use client";

import { useT } from "@/i18n";
import { CREATURE_IDS, creatureSprite, isCreatureId, type CreatureId } from "@/lib/aquarium/creatures";
import type { ProfileSummary } from "@/types";

import { profileLabel } from "./chats/NewChatButton";

/** Format a tile count badge: exact up to 999, capped at `999+`. */
function badgeText(count: number): string {
  return count > 999 ? "999+" : String(count);
}

/**
 * Creature id for a profile tile. Server-rendered `HomePage` and
 * `/api/auth/my-profiles` always supply the exact saved or Python-fallback
 * creature; this only guards client-only fixtures that omit `creature`.
 */
function tileCreature(profile: ProfileSummary): CreatureId {
  if (isCreatureId(profile.creature)) return profile.creature;
  let hash = 0;
  for (let i = 0; i < profile.name.length; i += 1) {
    hash = (hash * 31 + profile.name.charCodeAt(i)) >>> 0;
  }
  return CREATURE_IDS[hash % CREATURE_IDS.length];
}

export interface AgentPickerProps {
  /** Enrolled profiles to show (never empty; single profile still renders). */
  profiles: ProfileSummary[];
  /** Currently selected profile name in this panel. */
  value: string;
  /** Called when the user selects another agent tile. */
  onChange: (profile: string) => void;
  /** Optional per-profile count badge (e.g. waiting incomings or Needs you). */
  counts?: Record<string, number | null | undefined>;
  /** Accessible group label (e.g. "Agent for Chats and incomings"). */
  label: string;
  /** Stable slot identifier for tests (`left` | `right`). */
  panel: "left" | "right";
  /** Omit the internal micro-heading when the outer layout renders it beside the size control. */
  hideHeader?: boolean;
}

/**
 * Compact one-agent selector at the top of a landing side panel (PR B).
 * Shows each enrolled profile's Aquarium creature icon, display name, and
 * optional count badge. Stays visible with a single profile so it is always
 * clear which agent the panel is showing.
 */
export function AgentPicker({
  profiles,
  value,
  onChange,
  counts,
  label,
  panel,
  hideHeader = false,
}: AgentPickerProps) {
  const t = useT("landing");
  if (profiles.length === 0) return null;
  const multi = profiles.length > 1;

  return (
    <div
      data-component="AgentPicker"
      data-panel={panel}
      className="flex shrink-0 flex-col gap-1.5"
    >
      {hideHeader ? null : (
        <div className="flex items-center justify-between gap-2 px-0.5">
          <span className="text-[10px] font-semibold uppercase leading-[14px] tracking-[0.06em] text-[var(--color-muted)]">
            {t("agentPicker.heading")}
          </span>
          <span className="text-[11px] leading-[14px] text-[var(--color-muted)]">
            {multi ? t("agentPicker.tapToSwitch") : t("agentPicker.onlyAgent")}
          </span>
        </div>
      )}
      <div
        role="radiogroup"
        aria-label={label}
        className="flex gap-1.5 overflow-x-auto pb-0.5"
      >
        {profiles.map((p) => {
          const selected = p.name === value;
          const name = profileLabel(p.name, profiles);
          const creature = tileCreature(p);
          const rawCount = counts?.[p.name];
          const count = typeof rawCount === "number" && rawCount > 0 ? rawCount : 0;

          return (
            <button
              key={p.name}
              type="button"
              role="radio"
              aria-checked={selected}
              data-agent-tile={p.name}
              data-selected={selected ? "true" : undefined}
              data-appmcp-hint={
                multi
                  ? `Show ${panel === "left" ? "chats and incomings" : "Needs you items"} for agent ${name}`
                  : `Showing agent ${name}`
              }
              title={name}
              onClick={() => {
                if (multi && !selected) onChange(p.name);
              }}
              className={`relative flex min-w-[74px] max-w-[148px] flex-1 flex-col items-center gap-1 rounded-[var(--radius-lg)] border px-2 py-2 text-center transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] lg:!min-h-0 ${
                selected
                  ? "border-[var(--color-accent)] bg-[var(--color-accent)]/15 text-[var(--color-fg)]"
                  : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-fg)]"
              } ${multi ? "cursor-pointer" : "cursor-default"}`}
            >
              {count > 0 ? (
                <span
                  data-slot="agent-count"
                  aria-label={t("agentPicker.countLabel", { count })}
                  className={`absolute right-1.5 top-1.5 rounded-full px-1.5 text-[10px] font-bold leading-4 tabular-nums ${
                    selected
                      ? "bg-[var(--color-danger)] text-white"
                      : "bg-[var(--color-surface-2)] text-[var(--color-muted)]"
                  }`}
                >
                  {badgeText(count)}
                </span>
              ) : null}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={creatureSprite(creature)}
                alt=""
                width={28}
                height={28}
                className="size-7 shrink-0 object-contain"
              />
              <span className="w-full truncate text-[11px] font-medium leading-[14px]">
                {name}
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
