/**
 * The run card an agent's reply ends with after starting a project run from
 * the chat (`hermes projects run` prints the line):
 * `[run card: <slug> <run ref> v<rev> activated?]`, on its own line.
 */
export interface RunCardRef {
  slug: string;
  /** `P8-R2`. */
  ref: string;
  runNo: number;
  rev: number;
  /** This run made its plan revision active. */
  activated: boolean;
}

const CARD_LINE =
  /^[ \t]*\[run card: ([A-Za-z0-9][A-Za-z0-9_-]*) ([Pp][1-9]\d*-[Rr]([1-9]\d*)) v([1-9]\d*)( activated)?\][ \t]*$/;

/** The reply without its run card lines, and the runs they named. */
export function splitRunCards(text: string): { text: string; cards: RunCardRef[] } {
  if (!text.includes("[run card: ")) return { text, cards: [] };
  const cards: RunCardRef[] = [];
  const kept: string[] = [];
  let fence = false;
  for (const line of text.split("\n")) {
    if (/^\s*(```|~~~)/.test(line)) fence = !fence;
    const m = fence ? null : CARD_LINE.exec(line);
    if (!m) {
      kept.push(line);
      continue;
    }
    const ref = m[2].toUpperCase();
    if (!cards.some((c) => c.ref === ref)) {
      cards.push({
        slug: m[1],
        ref,
        runNo: Number(m[3]),
        rev: Number(m[4]),
        activated: Boolean(m[5]),
      });
    }
  }
  return { text: kept.join("\n").replace(/\n+$/, ""), cards };
}
