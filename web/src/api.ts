import { useEffect, useState } from "react";
import { answer, type Demo } from "./demo";
import { STATIC } from "./mode";

export type Priority = "high" | "medium";

export type Alarm = {
  alarm_id: string;
  public_id: string;
  plant_id: string;
  run_id: string;
  plant_code: string;
  source: string;
  onset_sample: number;
  raised_sample: number;
  priority: Priority;
  signals: string[];
  stored_at: string;
  fault_class?: number | null;
};

export type Triage = {
  alarm_id: string;
  path: string;
  window_samples: number;
  fault_class: number | null;
  confidence: number | null;
  explanation: string | null;
  citations?: { kind: string; ref: string }[];
  stored_at: string;
};

export type Citation = {
  kind: "procedure" | "graph" | "trend";
  ref: string;
  href: string;
  title?: string;
  mean_z?: number;
  pipe_hops?: number;
  actions?: string[];
  causes?: string[];
};

export type Detail = Alarm & { triage: Triage[]; citations: Citation[]; citations_error: string | null };
export type Signal = { tag: string; name: string; unit: string | null; mu: number; sd: number };
export type Plant = { signals: Signal[]; faults: Record<string, string>; byTag: Record<string, Signal> };
export type Trend = { samples: number[]; series: Record<string, number[]> };
type Walk = { nodes: { id: string; hops: number }[] };
export type GraphNode = { node: string; up: Walk; down: Walk };
export type Procedure = { id: string; title: string; consequence: string; operator_action: string[]; cause_candidates: string[] };

export const LIST_LIMIT = 200;

let recording: Demo | null = null;
export const setRecording = (d: Demo) => {
  recording = d;
};

export async function get<T>(url: string): Promise<T> {
  if (STATIC) {
    try {
      return answer(recording!, url) as T;
    } catch (e) {
      console.error(String(e));
      throw e;
    }
  }
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export const alarmPath = (id: string) => id.split("/").map(encodeURIComponent).join("/");

export function useFetch<T>(url: string | null, version = 0): { data: T | null; error: string | null } {
  const [state, setState] = useState<{ data: T | null; error: string | null }>({ data: null, error: null });
  useEffect(() => {
    if (!url) return;
    let live = true;
    get<T>(url).then((data) => live && setState({ data, error: null }), (e) => live && setState({ data: null, error: String(e) }));
    return () => {
      live = false;
    };
  }, [url, version]);
  return state;
}

export function usePlant(): Plant | null {
  const { data } = useFetch<Omit<Plant, "byTag">>("/plant");
  if (!data) return null;
  return { ...data, byTag: Object.fromEntries(data.signals.map((s) => [s.tag, s])) };
}

const rank = (a: Alarm) => (a.priority === "high" ? 0 : 1);
export const byUrgency = (a: Alarm, b: Alarm) => rank(a) - rank(b) || b.stored_at.localeCompare(a.stored_at);

/** The newest alarms, kept current from the server-sent stream; triageSeen bumps when a triage row arrives. */
export function useLiveAlarms() {
  const [alarms, setAlarms] = useState<Alarm[]>([]);
  const [triageSeen, setTriageSeen] = useState<Record<string, number>>({});

  useEffect(() => {
    get<Alarm[]>(`/alarms?limit=${LIST_LIMIT}`).then(setAlarms, () => {});
    const es = new EventSource("/stream/alarms");
    es.addEventListener("alarm", (e) => {
      const a = JSON.parse((e as MessageEvent).data) as Alarm;
      if (a.plant_id === "eval") return; // agent-eval replays, left out of /alarms too
      setAlarms((xs) => (xs.some((x) => x.alarm_id === a.alarm_id) ? xs : [a, ...xs].slice(0, LIST_LIMIT)));
    });
    es.addEventListener("triage", (e) => {
      const t = JSON.parse((e as MessageEvent).data) as Triage;
      setTriageSeen((s) => ({ ...s, [t.alarm_id]: (s[t.alarm_id] ?? 0) + 1 }));
      setAlarms((xs) => xs.map((x) => (x.alarm_id === t.alarm_id && t.fault_class != null ? { ...x, fault_class: t.fault_class } : x)));
    });
    return () => es.close();
  }, []);

  return { alarms, triageSeen };
}
