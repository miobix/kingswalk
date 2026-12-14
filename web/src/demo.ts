import type { Alarm, Detail, GraphNode, Procedure } from "./api";

type Event = { t: number; event: "alarm" | "triage"; data: Alarm };
type RunTrend = { plant_id: string; run_id: string; samples: number[]; series: Record<string, number[]> };
export type Scenario = {
  name: string; title: string; kind: "flood" | "pick"; alarms: Alarm[]; details: Record<string, Detail>;
  trends: Record<string, RunTrend>; graph: Record<string, GraphNode>; procedures: Record<string, Procedure>;
  events?: Event[]; default: string[];
};
export type Demo = { plant: unknown; scenarios: Scenario[] };
export type View = "highlights" | "picks" | "flood";

export async function loadDemo(fetchJson: (path: string) => Promise<unknown>): Promise<Demo> {
  const index = (await fetchJson("demo/index.json")) as { scenarios: { name: string }[] };
  return {
    plant: await fetchJson("demo/plant.json"),
    scenarios: (await Promise.all(index.scenarios.map((s) => fetchJson(`demo/${s.name}.json`)))) as Scenario[],
  };
}

const find = <T>(demo: Demo, pick: (s: Scenario) => T | undefined, what: string): T => {
  for (const s of demo.scenarios) {
    const hit = pick(s);
    if (hit !== undefined) return hit;
  }
  throw new Error(`not in the recording: ${what}`);
};

/** What the API would have answered, from the recording; anything not recorded throws, so a gap is loud. */
export function answer(demo: Demo, url: string): unknown {
  const u = new URL(url, "http://recorded");
  const path = decodeURIComponent(u.pathname);
  let m: RegExpMatchArray | null;
  if (path === "/plant") return demo.plant;
  if (path === "/agent") return { available: false, busy: false };
  if ((m = path.match(/^\/alarms\/(.+)$/))) return find(demo, (s) => s.details[m![1]], url);
  if ((m = path.match(/^\/graph\/(.+)$/))) return find(demo, (s) => s.graph[m![1]], url);
  if ((m = path.match(/^\/procedures\/(.+)$/))) return find(demo, (s) => s.procedures[m![1]], url);
  if ((m = path.match(/^\/plants\/([^/]+)\/trend$/))) {
    const run = u.searchParams.get("run"), start = Number(u.searchParams.get("start")), end = Number(u.searchParams.get("end"));
    const tags = (u.searchParams.get("signals") ?? "").split(",");
    const t = find(demo, (s) => s.trends[`${m![1]}/${run}`], url);
    const keep = t.samples.map((s, i) => (s >= start && s <= end ? i : -1)).filter((i) => i >= 0);
    if (!keep.length) throw new Error(`not in the recording: ${url}`);
    return {
      plant_id: t.plant_id, run_id: t.run_id, samples: keep.map((i) => t.samples[i]),
      series: Object.fromEntries(tags.map((g) => {
        if (!t.series[g]) throw new Error(`not in the recording: ${g} in ${url}`);
        return [g, keep.map((i) => t.series[g][i])];
      })),
    };
  }
  throw new Error(`not in the recording: ${url}`);
}

/** The alarms the list shows at flood time t: picks always, the flood's as they arrive; `full` lifts the default cut. */
export function alarmsAt(demo: Demo, view: View, t: number, full: boolean): Alarm[] {
  const out: Alarm[] = [];
  for (const s of demo.scenarios) {
    if ((view === "picks" && s.kind !== "pick") || (view === "flood" && s.kind !== "flood")) continue;
    const keep = full ? null : new Set(s.default);
    const arrived = s.kind === "flood" ? new Set((s.events ?? []).filter((e) => e.event === "alarm" && e.t <= t).map((e) => e.data.public_id)) : null;
    out.push(...s.alarms.filter((a) => (!keep || keep.has(a.public_id)) && (!arrived || arrived.has(a.public_id))));
  }
  return out;
}

export const duration = (demo: Demo) => Math.max(0, ...demo.scenarios.flatMap((s) => (s.events ?? []).map((e) => e.t)));
export const hasFlood = (demo: Demo, view: View) => view !== "picks" && demo.scenarios.some((s) => s.kind === "flood");
