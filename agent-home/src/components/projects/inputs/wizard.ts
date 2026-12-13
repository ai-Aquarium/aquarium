/**
 * Pure input-tally helpers shared by the one-screen New project form.
 */

export interface InputsTally {
  files: number;
  memories: number;
  links: number;
}

export function hasAnyInput(tally: InputsTally): boolean {
  return tally.files + tally.memories + tally.links > 0;
}

/** "2 files · 1 memory · 1 link or note", or null when there is nothing. */
export function inputsSummary(tally: InputsTally): string | null {
  const parts: string[] = [];
  if (tally.files) parts.push(`${tally.files} file${tally.files === 1 ? "" : "s"}`);
  if (tally.memories) {
    parts.push(`${tally.memories} memor${tally.memories === 1 ? "y" : "ies"}`);
  }
  if (tally.links) {
    parts.push(`${tally.links} link${tally.links === 1 ? "" : "s"} or note${tally.links === 1 ? "" : "s"}`);
  }
  return parts.length ? parts.join(" · ") : null;
}
