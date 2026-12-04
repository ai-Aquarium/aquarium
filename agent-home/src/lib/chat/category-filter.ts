"use client";

import { usePersistentState } from "@/lib/use-persistent-state";

import { CHAT_CATEGORY_ORDER, type ChatCategory } from "./categorize";

/** localStorage key for the ticked chat categories (All chats, chat sidebar, drawer). */
export const CHAT_CATEGORIES_KEY = "aquarium:chat-categories:v1";

/** Ticked until the user changes it: only chats people start themselves. Kanban,
 * Scheduled and Triage chats are started by the agent. */
export const DEFAULT_CHAT_CATEGORIES: readonly ChatCategory[] = ["others"];

export function parseChatCategories(raw: string): readonly ChatCategory[] {
  const value: unknown = JSON.parse(raw);
  if (!Array.isArray(value)) throw new Error("not a list");
  // "daily" was retired into Others.
  return CHAT_CATEGORY_ORDER.filter(
    (c) => value.includes(c) || (c === "others" && value.includes("daily")),
  );
}

export function serializeChatCategories(value: readonly ChatCategory[]): string {
  return JSON.stringify(value);
}

/** The ticked chat categories, remembered on this device. */
export function useChatCategories() {
  return usePersistentState<readonly ChatCategory[]>(
    CHAT_CATEGORIES_KEY,
    DEFAULT_CHAT_CATEGORIES,
    parseChatCategories,
    serializeChatCategories,
  );
}
