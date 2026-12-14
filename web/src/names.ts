import type { Alarm, Plant, Triage } from "./api";
import type { T } from "./i18n";

export const UNITS = ["REACTOR", "STRIPPER", "SEPARATOR", "CONDENSER", "COMPRESSOR"] as const;
export const UNIT_NAME: Record<string, string> = {
  REACTOR: "Reactor", STRIPPER: "Stripper", SEPARATOR: "Separator", CONDENSER: "Condenser", COMPRESSOR: "Compressor",
};
export const UNIT_TAG: Record<string, string> = {
  REACTOR: "R-100", STRIPPER: "C-100", SEPARATOR: "V-100", CONDENSER: "E-100", COMPRESSOR: "K-100",
};

export const unitsOf = (a: Alarm, plant: Plant) =>
  [...new Set(a.signals.map((s) => plant.byTag[s]?.unit).filter((u): u is string => !!u))];

export const lower = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);

export function listText(xs: string[], t: T): string {
  return xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} ${t("and")} ${xs[xs.length - 1]}`;
}

/** One line for an alarm in the list. */
export function alarmLine(a: Alarm, plant: Plant, t: T): string {
  const first = plant.byTag[a.signals[0]]?.name ?? a.signals[0];
  if (a.priority === "high") return t("{first} near its trip limit", { first });
  return a.signals.length > 1 ? t("{first} and {n} more", { first, n: a.signals.length - 1 }) : first;
}

/** The row of one path at the largest window. */
export const latest = (t: Triage[], path: string) => t.filter((r) => r.path === path).sort((a, b) => b.window_samples - a.window_samples)[0];

/** What section C shows for the language model: its text, nothing when the agent's answer carries the section, a note
 * that the explanation was shed (the queue was full), or a note that the model was off. */
export function explanationBlock(t: Triage[]): "text" | "none" | "shed" | "off" {
  if (latest(t, "llm")?.explanation) return "text";
  if (latest(t, "agent")) return "none";
  return latest(t, "shed") ? "shed" : "off";
}

/** The static demo has no agent to ask, so its Agent block shows only when the recording holds an agent answer. */
export const showAgent = (t: Triage[], isStatic: boolean) => !isStatic || !!latest(t, "agent");

export type OpenTrack = { id: string | null; listed: boolean };

/** Follows the open alarm against the list: `close` when it was in the list and has left it (a replay restart), not
 * when it was opened from a link to an alarm the list never held. */
export function trackOpen(prev: OpenTrack, selected: string | null, ids: Set<string>): { next: OpenTrack; close: boolean } {
  const listed = selected !== null && ids.has(selected);
  const was = prev.id === selected && prev.listed;
  return { next: { id: selected, listed: listed || was }, close: selected !== null && was && !listed };
}

const TAG = /XM(?:EAS|V)\(\d+\)/g;

/** Signal tags in order of first mention: their position is the number shown in text, trends and diagram. */
export const citedTags = (text: string) => [...new Set(text.match(TAG) ?? [])];

/** The explanation split so each tag mention carries its marker; brackets and punctuation around a tag stay with it. */
export function splitByTags(text: string): { text: string; tag?: { lead: string; tag: string; tail: string } }[] {
  const out: { text: string; tag?: { lead: string; tag: string; tail: string } }[] = [];
  let last = 0;
  for (const m of text.matchAll(/(\(?)(XM(?:EAS|V)\(\d+\))([)\].,;:]*)/g)) {
    out.push({ text: text.slice(last, m.index), tag: { lead: m[1], tag: m[2], tail: m[3] } });
    last = m.index! + m[0].length;
  }
  out.push({ text: text.slice(last) });
  return out;
}

export const faultName = (plant: Plant, f: number) => {
  const n = plant.faults[String(f)];
  return !n || n === "Unknown" ? `IDV ${f} (Unknown)` : `${lower(n)} (IDV ${f})`;
};
