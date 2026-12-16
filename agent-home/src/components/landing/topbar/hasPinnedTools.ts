import { sectionOf } from "@/components/tools/toolsModel";
import type { Tool } from "@/types";

/** Whether `ToolsView` would show a tile: a pinned app that runs on this box. */
export function hasPinnedTools(tools: Tool[] | undefined, pins: string[]): boolean {
  if (!tools?.length || !pins.length) return false;
  const pinned = new Set(pins);
  return tools.some((t) => pinned.has(t.id) && sectionOf(t) === "local");
}
