import type { Alarm, Plant } from "./api";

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

export function listText(xs: string[]): string {
  return xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`;
}

/** One line for an alarm in the list. */
export function alarmLine(a: Alarm, plant: Plant): string {
  const first = plant.byTag[a.signals[0]]?.name ?? a.signals[0];
  if (a.priority === "high") return `${first} near its trip limit`;
  return a.signals.length > 1 ? `${first} and ${a.signals.length - 1} more` : first;
}

const TAG = /XM(?:EAS|V)\(\d+\)/g;

/** Signal tags in order of first mention: their position is the number shown in text, trends and diagram. */
export const citedTags = (text: string) => [...new Set(text.match(TAG) ?? [])];

/** The explanation split so each tag mention can carry its marker. */
export function splitByTags(text: string): { text: string; tag?: string }[] {
  const out: { text: string; tag?: string }[] = [];
  let last = 0;
  for (const m of text.matchAll(TAG)) {
    const end = m.index! + m[0].length;
    out.push({ text: text.slice(last, end), tag: m[0] });
    last = end;
  }
  out.push({ text: text.slice(last) });
  return out;
}

export const faultName = (plant: Plant, f: number) => {
  const n = plant.faults[String(f)];
  return !n || n === "Unknown" ? `an unknown fault (IDV ${f})` : `${lower(n)} (IDV ${f})`;
};
