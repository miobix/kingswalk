import { useEffect, useMemo, useState } from "react";
import { alarmPath, byUrgency, get, useFetch } from "./api";
import type { Alarm, Citation, Detail, GraphNode, Plant, Procedure, Trend, Triage } from "./api";
import { PlantDiagram, type Mark, type Shade, type Variant } from "./Diagram";
import { Trends, type TrendRow } from "./Trends";
import { UNITS, UNIT_NAME, UNIT_TAG, alarmLine, citedTags, faultName, listText, lower, splitByTags, unitsOf } from "./names";

type Nav = (to: string) => void;
const TREND_BEFORE = 30, TREND_AFTER = 60, MAX_TREND_SIGNALS = 8, TRACE_HOPS = 2;

export function PriorityIcon({ p, size = 18 }: { p: "high" | "medium" | null; size?: number }) {
  const d = p === "high" ? "M9 0L18 9L9 18L0 9Z" : p === "medium" ? "M9 1L18 17H0Z" : "M3 9H15";
  return <svg width={size} height={size} viewBox="0 0 18 18" aria-hidden="true" className={`prio ${p ?? "none"}`}><path d={d} /></svg>;
}


export function AlarmsPage({ alarms, plant, selected, navigate, triageSeen }: {
  alarms: Alarm[]; plant: Plant; selected: string | null; navigate: Nav; triageSeen: Record<string, number>;
}) {
  const [unit, setUnit] = useState<string | null>(null);
  const sorted = useMemo(() => [...alarms].sort(byUrgency), [alarms]);
  const perUnit = useMemo(() => Object.fromEntries(UNITS.map((u) => {
    const on = sorted.filter((a) => unitsOf(a, plant).includes(u));
    return [u, { n: on.length, high: on.some((a) => a.priority === "high") }];
  })), [sorted, plant]);
  const shown = unit ? sorted.filter((a) => unitsOf(a, plant).includes(unit)) : sorted;
  const cur = alarms.find((a) => a.public_id === selected);
  const detail = useFetch<Detail>(selected ? `/alarms/${alarmPath(selected)}` : null, cur ? triageSeen[cur.alarm_id] ?? 0 : 0);
  const d = selected && detail.data?.public_id === selected ? detail.data : null;
  useEffect(() => {  // an old link holding the stored id moves to the short one
    const x = detail.data;
    if (selected && x && x.alarm_id === selected && x.public_id !== selected) navigate(`/alarm/${x.public_id}`);
  }, [detail.data, selected]);

  const list = (
    <nav id="list" aria-labelledby="lh" className="panel list">
      <h2 id="lh" className="bar">Open alarms by unit</h2>
      <div className="unit-filter">
        {UNITS.filter((u) => perUnit[u].n).map((u) => (
          <button key={u} className={unit === u ? "btn on" : "btn"} aria-pressed={unit === u} onClick={() => setUnit(u)}>
            {UNIT_NAME[u]} <span className="n dim">{perUnit[u].n}</span>
          </button>
        ))}
        <button className={unit ? "btn" : "btn on"} aria-pressed={!unit} onClick={() => setUnit(null)}>All <span className="n dim">{sorted.length}</span></button>
      </div>
      <div className="muted small list-hint">
        {unit ? `${UNIT_NAME[unit]}: ${shown.length} of ${sorted.length}` : `All ${sorted.length}`} open alarms, highest priority first.
        {selected ? " Select the open one again to close it." : " Select one to open it."}
      </div>
      <div className="rows">
      {shown.map((a) => (
        <button key={a.alarm_id} className={a.public_id === selected ? "row sel" : "row"} aria-current={a.public_id === selected}
          onClick={() => navigate(a.public_id === selected ? "/" : `/alarm/${a.public_id}`)}>
          <PriorityIcon p={a.priority} />
          <span><b className="block">{alarmLine(a, plant)}</b><span className="muted small n">Plant {a.plant_code}, sample {a.raised_sample}</span>
            {a.plant_id === INJECTED && <span className="chip plain">Injected</span>}</span>
        </button>
      ))}
      {!shown.length && <p className="muted pad">No open alarms.</p>}
      </div>
    </nav>
  );
  return (
    <main className="page split">
      {list}
      <div className="content">
        {!selected ? <><OverviewPlant perUnit={perUnit} /><Status perUnit={perUnit} navigate={navigate} /><InjectPanel plant={plant} /></>
          : !d ? <Loading error={detail.error} navigate={navigate} />
          : <AlarmView key={d.alarm_id} d={d} plant={plant} navigate={navigate} />}
      </div>
    </main>
  );
}

function AlarmView({ d, plant, navigate }: { d: Detail; plant: Plant; navigate: Nav }) {
  const data = useAlarmData(d, plant);
  return <><SectionA d={d} plant={plant} navigate={navigate} data={data} /><DetailBody d={d} plant={plant} data={data} /></>;
}

function Loading({ error, navigate }: { error: string | null; navigate: Nav }) {
  return (
    <section className="panel">
      <h2 className="bar"><span className="step">A</span>Anomalies detected<CloseButton navigate={navigate} /></h2>
      <p className="pad">{error ? `This alarm could not be loaded: ${error}` : "Loading the alarm."}</p>
    </section>
  );
}

function CloseButton({ navigate }: { navigate: Nav }) {
  return (
    <button className="btn bar-btn" onClick={() => navigate("/")}>
      <svg width="14" height="14" aria-hidden="true"><path d="M2 2L12 12M12 2L2 12" stroke="currentColor" strokeWidth="2.5" /></svg>Close alarm
    </button>
  );
}

function OverviewPlant({ perUnit }: { perUnit: Record<string, { n: number; high: boolean }> }) {
  const [variant, setVariant] = useState<Variant>("thumbnail");
  const on = UNITS.filter((u) => perUnit[u].n);
  const shades: Shade[] = on.map((u) => ({
    unit: u, priority: perUnit[u].high ? "high" : "medium",
    label: `${perUnit[u].n} ${perUnit[u].n === 1 ? "alarm" : "alarms"}`,
  }));
  const urgent = on.filter((u) => perUnit[u].high);
  return (
    <section aria-labelledby="o1" className="panel">
      <h2 id="o1" className="bar">Plant overview
        <span className="bar-actions">
          <button className="btn bar-btn stack" aria-pressed={variant === "reference"} onClick={() => setVariant(variant === "thumbnail" ? "reference" : "thumbnail")}>
            <span className={variant === "thumbnail" ? "" : "hidden"}>See full plant</span>
            <span className={variant === "thumbnail" ? "hidden" : ""} aria-hidden={variant === "thumbnail"}>See simplified plant</span>
          </button>
        </span>
      </h2>
      <div className="pad">
        <p className="lead big">
          {on.length ? `${on.length} ${on.length === 1 ? "unit has" : "units have"} open alarms.` : "No open alarms."}
          {urgent.length > 0 && ` The most urgent are on the ${listText(urgent.map((u) => lower(UNIT_NAME[u])))}.`}
        </p>
        <PlantDiagram variant={variant} shades={shades}
          alt={`Plant ${variant === "thumbnail" ? "overview" : "diagram"}. ${shades.map((s) => `${UNIT_NAME[s.unit]}: ${s.label}, ${s.priority === "high" ? "at least one high" : "medium only"}`).join(". ") || "No unit has open alarms"}.`} />
        <div className="legend muted small">
          <span><svg width="26" height="16" aria-hidden="true"><rect x="2" y="2" width="22" height="12" rx="3" className="shade high" /></svg>At least one high priority alarm</span>
          <span><svg width="26" height="16" aria-hidden="true"><rect x="2" y="2" width="22" height="12" rx="3" className="shade medium" /></svg>Medium priority alarms only</span>
          <span><svg width="26" height="16" aria-hidden="true"><rect x="2" y="2" width="22" height="12" rx="3" className="shade none" /></svg>No open alarms</span>
        </div>
      </div>
    </section>
  );
}

function Status({ perUnit, navigate }: { perUnit: Record<string, { n: number; high: boolean }>; navigate: Nav }) {
  return (
    <section aria-labelledby="o2" className="panel">
      <h2 id="o2" className="bar">No alarm selected</h2>
      <div className="pad">
        <p className="lead">Select an alarm on the left to open it. Select it again, or close it, to come back here.</p>
        <table className="status">
          <caption>Plant status by unit</caption>
          <thead><tr><th scope="col">Unit</th><th scope="col">Open alarms</th><th scope="col">Highest priority</th></tr></thead>
          <tbody>
            {UNITS.map((u) => {
              const p = perUnit[u].n ? (perUnit[u].high ? "high" : "medium") : null;
              return (
                <tr key={u}>
                  <th scope="row">{UNIT_NAME[u]} <span className="muted small">{UNIT_TAG[u]}</span></th>
                  <td className="n">{perUnit[u].n}</td>
                  <td><span className="inline"><PriorityIcon p={p} size={16} />{p === "high" ? "High" : p === "medium" ? "Medium" : "None"}</span></td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p>New to this plant? <a href="/about" onClick={(e) => { e.preventDefault(); navigate("/about"); }}>Read about the plant</a>: what each unit does, what is measured and where the data comes from.</p>
      </div>
    </section>
  );
}

const INJECTED = "injected";
const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
type Injected = { run_id: string; plant_code: string; fault: number; onset: number; seed: number; samples: number; speed: number; status: string };
type Injections = { enabled: boolean; max_running: number; plants: Injected[] };

function InjectPanel({ plant }: { plant: Plant }) {
  const [tick, setTick] = useState(0);
  const { data } = useFetch<Injections>("/plants", tick);
  const [fault, setFault] = useState("4");
  const [onset, setOnset] = useState("160");
  const [seed, setSeed] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const running = data?.plants.filter((p) => p.status === "running").length ?? 0;
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setTick((n) => n + 1), 5000);
    return () => clearInterval(t);
  }, [running]);
  if (!data?.enabled) return null;

  async function start(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await fetch("/plants", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fault: Number(fault), onset: Number(onset), ...(seed ? { seed: Number(seed) } : {}) }) });
      const body = await r.json();
      if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : body.detail?.map((x: { msg: string }) => x.msg).join("; ") ?? r.status);
      setTick((n) => n + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const full = running >= data.max_running;
  return (
    <section aria-labelledby="o3" className="panel">
      <h2 id="o3" className="bar">Inject a fault</h2>
      <div className="pad">
        <p className="lead">Start a new simulated plant with a fault switched on part way through. It streams at 100 times real time (24 hours of plant time in about 15 minutes), and its alarms are tagged Injected in the list. At most {data.max_running} run at once.</p>
        <form className="inject" onSubmit={start}>
          <label>Fault<select value={fault} onChange={(e) => setFault(e.target.value)}>
            {Object.keys(plant.faults).map((n) => <option key={n} value={n}>{upper(faultName(plant, Number(n)))}</option>)}
          </select></label>
          <label>Fault starts after sample<input type="number" min={0} max={479} value={onset} onChange={(e) => setOnset(e.target.value)} required /></label>
          <label>Seed<input type="number" min={0} value={seed} placeholder="Random" onChange={(e) => setSeed(e.target.value)} /></label>
          <button className="btn" disabled={busy || full}>Start plant</button>
        </form>
        {full && <p className="muted">{data.max_running} injected plants are running; wait for one to finish.</p>}
        {error && <p>The plant could not be started: {error}</p>}
        {data.plants.length > 0 && (
          <table className="status">
            <caption>Injected plants</caption>
            <thead><tr><th scope="col">Plant</th><th scope="col">Fault</th><th scope="col">Starts after</th><th scope="col">Seed</th><th scope="col">Status</th></tr></thead>
            <tbody>{data.plants.map((p) => (
              <tr key={p.run_id}><th scope="row" className="n">{p.plant_code}</th><td>{upper(faultName(plant, p.fault))}</td>
                <td className="n">sample {p.onset}</td><td className="n">{p.seed}</td><td>{p.status === "running" ? "Running" : p.status === "done" ? "Finished" : p.status}</td></tr>
            ))}</tbody>
          </table>
        )}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- one alarm

const latest = (t: Triage[], path: string) => t.filter((r) => r.path === path).sort((a, b) => b.window_samples - a.window_samples)[0];
const explanationOf = (d: Detail) => latest(d.triage, "llm")?.explanation ?? "";

function useAlarmData(d: Detail, plant: Plant) {
  const cited = citedTags(explanationOf(d));
  // the explanation can name a signal that does not exist; it keeps its number but has no trend
  const tags = [...new Set([...d.signals, ...cited])].filter((t) => plant.byTag[t]).slice(0, MAX_TREND_SIGNALS);
  const span = `run=${encodeURIComponent(d.run_id)}&start=${Math.max(1, d.onset_sample - TREND_BEFORE)}&end=${d.raised_sample + TREND_AFTER}`;
  const trend = useFetch<Trend>(`/plants/${encodeURIComponent(d.plant_id)}/trend?${span}&signals=${tags.map(encodeURIComponent).join(",")}`);
  const rows: TrendRow[] = tags.map((t) => ({ tag: t, alarm: d.signals.includes(t), n: cited.includes(t) ? cited.indexOf(t) + 1 : undefined }));
  return { cited, rows, trend: trend.data, trendError: trend.error };
}

type AlarmData = ReturnType<typeof useAlarmData>;

function SectionA({ d, plant, navigate, data }: { d: Detail; plant: Plant; navigate: Nav; data: AlarmData }) {
  const { rows, trend } = data;
  const name = (t: string) => plant.byTag[t]?.name ?? t;
  const peak = (t: string) => {
    const v = trend?.series[t], s = plant.byTag[t];
    if (!v || !s || !trend) return 0;
    return Math.max(...v.filter((_, i) => trend.samples[i] >= d.onset_sample).map((y) => Math.abs((y - s.mu) / s.sd)), 0);
  };
  const out = trend ? d.signals.filter((t) => peak(t) > 3) : [];
  const key = trend ? [...d.signals].sort((a, b) => peak(b) - peak(a))[0] : d.signals[0];
  const inside = d.signals.filter((t) => !out.includes(t));
  const traced = trend ? key : null;
  const g1 = useFetch<GraphNode>(traced ? `/graph/${encodeURIComponent(traced)}` : null).data;
  const sensed = g1 && !g1.up.nodes.length ? g1.down.nodes.find((n) => n.hops === 1)?.id ?? null : null; // a sensor: trace its vessel
  const g2 = useFetch<GraphNode>(sensed ? `/graph/${encodeURIComponent(sensed)}` : null).data;
  const anchor = sensed ?? traced, graph = sensed ? g2 : g1;
  const named = (ts: string[]) => listText(ts.map((t) => `${lower(name(t))} ${t}`));

  let story: string;
  if (d.priority === "high") story = `${name(d.signals[0])} is close to its trip limit; the plant shuts down if it gets there.`;
  else if (!trend) story = "Reading the signals.";
  else if (!out.length) story = `No single signal left its normal range: ${named(d.signals)} moved together in a way normal operation does not explain.`;
  else story = `The ${named(out)} moved well outside ${out.length > 1 ? "their" : "its"} normal range.` +
    (inside.length ? ` The detector also counts the ${named(inside)}, though ${inside.length > 1 ? "each stays" : "it stays"} inside its normal range on its own.` : "");

  const marks: Mark[] = rows.map((r) => ({ tag: r.tag, alarm: r.alarm, n: r.n, name: lower(name(r.tag)) }));
  const near = new Set([anchor, ...(graph?.up.nodes.filter((n) => n.hops <= TRACE_HOPS).map((n) => n.id) ?? [])].filter(Boolean) as string[]);
  const trace = graph ? [`sense:${traced}>${anchor}`, ...[...near].flatMap((a) => [...near].map((b) => `pipe:${a}>${b}`))] : [];

  return (
    <section aria-labelledby="s1" className="panel">
      <h2 id="s1" className="bar"><span className="step">A</span>Anomalies detected
        <span className="bar-actions"><CloseButton navigate={navigate} /></span>
      </h2>
      <div className="pad">
        <div className="inline strong"><PriorityIcon p={d.priority} size={20} /><span className={d.priority}>{d.priority === "high" ? "High priority" : "Medium priority"}</span><span className="muted regular">Plant {d.plant_code}</span></div>
        <h1>Alarm detected at the {lower(name(key))}, {key}</h1>
        <p className="lead big">{story}</p>
        <PlantDiagram variant="reference" marks={marks} trace={trace}
          alt={`Plant diagram. Alarm signals ringed: ${d.signals.join(", ")}.${rows.some((r) => r.n) ? ` Signals named in the explanation numbered: ${rows.filter((r) => r.n).map((r) => `${r.n} ${r.tag}`).join(", ")}.` : ""}`} />
        <div className="legend muted small">
          <span><svg width="20" height="20" aria-hidden="true"><circle cx="10" cy="10" r="8" className="ring alarm" strokeWidth={2.5} /></svg>Signals the detector flagged</span>
          {rows.some((r) => r.n) && <span><span className="m">1</span>Signals named in the explanation (section C)</span>}
          {traced && graph && <span><svg width="26" height="10" aria-hidden="true"><path d="M0 5H26" className="trace-key" /></svg>Lines feeding {sensed ? `the ${lower(UNIT_NAME[sensed] ?? sensed)}, which ${traced} measures` : traced}</span>}
        </div>
      </div>
    </section>
  );
}

function DetailBody({ d, plant, data }: { d: Detail; plant: Plant; data: AlarmData }) {
  const { rows, trend, trendError } = data;
  const spec = d.triage.filter((t) => t.path === "specialist" && t.fault_class != null).sort((a, b) => a.window_samples - b.window_samples);
  const llm = latest(d.triage, "llm");
  const final = spec[spec.length - 1];
  const cited = citedTags(llm?.explanation ?? "");

  return (
    <>
      <section aria-labelledby="s2" className="panel">
        <h2 id="s2" className="bar"><span className="step">B</span>Sensor trends</h2>
        <div className="pad">
          {trend ? <Trends trend={trend} rows={rows} plant={plant} onset={d.onset_sample} raised={d.raised_sample} />
            : <p>{trendError ? `The trends could not be loaded: ${trendError}` : "Loading the trends."}</p>}
        </div>
      </section>

      <section aria-labelledby="s3" className="panel">
        <h2 id="s3" className="bar"><span className="step">C</span>Classifier and language model</h2>
        <div className="pad outputs">
          <div className="output">
            <h3>Fault classifier</h3>
            <p className="answer">{final?.fault_class != null ? `${faultName(plant, final.fault_class)[0].toUpperCase()}${faultName(plant, final.fault_class).slice(1)}` : "No answer yet"}</p>
          </div>
          <div className="output">
            <h3>Language model explanation</h3>
            {llm?.explanation ? (
              <>
                <p className="explanation">
                  {splitByTags(llm.explanation).map((p, i) => (
                    <span key={i}>{p.text}{p.tag && (
                      <span className="nowrap">{p.tag.lead}{p.tag.tag}<a className="m" href="#s2" aria-label={`Signal ${cited.indexOf(p.tag.tag) + 1}, ${p.tag.tag}`}>{cited.indexOf(p.tag.tag) + 1}</a>{p.tag.tail}</span>
                    )}</span>
                  ))}
                </p>
              </>
            ) : <p className="muted">No explanation for this alarm: the language model was off when it was analysed.</p>}
          </div>
          <AgentOutput d={d} plant={plant} />
        </div>
      </section>

      <section aria-labelledby="s4" className="panel">
        <h2 id="s4" className="bar"><span className="step">D</span>Response procedures</h2>
        <div className="pad">
          <p className="lead">Alarm response procedures: first for the alarm signals themselves, then for the signals upstream that moved most. Each one was written in advance for one signal moving in one direction, like a page of an alarm response manual. They are not records of past incidents.</p>
          <Procedures d={d} plant={plant} trend={trend} trendFailed={!!trendError} />
        </div>
      </section>
    </>
  );
}

const CLOSING = /^\W*(Fault|Records|Unit)\W*:.*$/gim;
const recordText = (ref: string) => ref.replace(/^ARR-(.*)-(HI|LO)$/, (_, t, dir) => `${t} ${dir === "HI" ? "high" : "low"}`);

function AgentOutput({ d, plant }: { d: Detail; plant: Plant }) {
  const stored = latest(d.triage, "agent") ?? null;
  const [row, setRow] = useState<Triage | null>(stored);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const status = useFetch<{ available: boolean; busy: boolean }>("/agent", asking ? 1 : 0);
  useEffect(() => {
    setRow(stored);
    setError(null);
  }, [d.alarm_id, stored?.stored_at]);

  async function ask() {
    setAsking(true);
    setError(null);
    try {
      const r = await fetch(`/alarms/${d.public_id}/agent`, { method: "POST" });
      const body = await r.json();
      if (!r.ok) throw new Error(body.detail ?? r.status);
      setRow(body);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setAsking(false);
    }
  }

  const available = status.data?.available ?? false;
  const records = (row?.citations ?? []).filter((c) => c.kind === "procedure").map((c) => recordText(c.ref));
  const unit = row?.citations?.find((c) => c.kind === "graph")?.ref;
  const text = (row?.explanation ?? "").replace(CLOSING, "").trim();
  const fault = row ? (row.fault_class ? faultName(plant, row.fault_class) : "it could not tell the fault") : "";
  return (
    <div className="output">
      <h3>Agent</h3>
      <p className="muted">A language model that looks things up itself (plant graph, procedures, classifier, trends) and gives its own answer.</p>
      {row && (
        <>
          <p className="answer">{fault.charAt(0).toUpperCase() + fault.slice(1)}</p>
          {unit && <p><b>Where it starts:</b> {UNIT_NAME[unit] ?? (plant.byTag[unit] ? `${plant.byTag[unit].name}, ${unit}` : unit)}</p>}
          {records.length > 0 && <p><b>Procedures it picked:</b> {listText(records)}</p>}
          {text && <p className="explanation">{text}</p>}
        </>
      )}
      <p className="agent-ask">
        <button className="btn" disabled={!available || asking || status.data?.busy} onClick={ask}>{row ? "Ask the agent again" : "Ask the agent"}</button>
        <span className="muted">{asking ? "The agent is working through its tools; this takes up to a minute."
          : !status.data ? "" : !available ? "The agent needs the language model, which is not running."
          : status.data.busy ? "The agent is busy with another alarm." : ""}</span>
      </p>
      {error && <p>The agent could not answer: {error}</p>}
    </div>
  );
}

function why(c: Citation): string {
  const z = c.mean_z != null ? `${c.mean_z > 0 ? "Rose" : "Fell"} ${Math.abs(Math.round(c.mean_z))} standard deviations from normal` : "Moved from normal";
  return c.pipe_hops ? `${z}, ${c.pipe_hops} ${c.pipe_hops === 1 ? "line" : "lines"} upstream of the alarm signals.` : `${z}; it is one of the alarm signals.`;
}

type Row = Procedure & { tag: string; direction: "HI" | "LO"; trip_limit: string | null; why: string; own: boolean };

/** Each alarm signal's own procedure first (its direction from where it stands at the alarm), then the matched ones. */
function useProcedures(d: Detail, plant: Plant, trend: Trend | null, trendFailed: boolean): Row[] | null {
  const [rows, setRows] = useState<Row[] | null>(null);
  const at = trend ? trend.samples.indexOf(d.raised_sample) : -1;
  const own = at < 0 ? [] : d.signals.flatMap((t) => {
    const v = trend!.series[t]?.[at], s = plant.byTag[t];
    return v == null || !s ? [] : [`ARR-${t}-${v >= s.mu ? "HI" : "LO"}`];
  });
  const cites = d.citations.filter((c) => c.kind === "procedure" && !own.includes(c.ref));
  const key = [...own, ...cites.map((c) => c.ref)].join(",");
  useEffect(() => {
    if (!trend && !trendFailed) return;
    let live = true;
    const ids: [string, string, boolean][] = [...own.map((id) => [id, "", true] as [string, string, boolean]), ...cites.map((c) => [c.ref, why(c), false] as [string, string, boolean])];
    Promise.allSettled(ids.map(([id]) => get<Row>(`/procedures/${encodeURIComponent(id)}`))).then((rs) => live && setRows(
      rs.flatMap((r, i) => (r.status === "fulfilled" ? [{ ...r.value, why: ids[i][2] ? "It is an alarm signal." : ids[i][1], own: ids[i][2] }] : []))));
    return () => {
      live = false;
    };
  }, [key, !!trend, trendFailed]);
  return rows;
}

const Tagged = ({ text }: { text: string }) => <>{text.split(/(XM(?:EAS|V)\(\d+\))/).map((p, i) => (i % 2 ? <b key={i}>{p}</b> : p))}</>;

function Procedures({ d, plant, trend, trendFailed }: { d: Detail; plant: Plant; trend: Trend | null; trendFailed: boolean }) {
  const rows = useProcedures(d, plant, trend, trendFailed);
  const [open, setOpen] = useState<string | null>(null);
  if (d.citations_error && !rows?.length) return <p className="warn">Procedures are unavailable: the tools server did not answer ({d.citations_error}).</p>;
  if (!rows) return <p>Loading the procedures.</p>;
  const dir = (r: Row) => (r.direction === "HI" ? "high" : "low");
  return (
    <table className="procs">
      <thead><tr><th scope="col">Signal</th><th scope="col">First check</th><th scope="col">Likely cause</th><th scope="col"><span className="sr">Procedure</span></th></tr></thead>
      {rows.map((r) => (
        <tbody key={r.id} className={open === r.id ? "open" : undefined}>
          <tr>
            <th scope="row">
              <span className="block"><b>{r.tag}</b> {dir(r)}</span>
              <span className="muted small block">{plant.byTag[r.tag]?.name}</span>
              {r.own && <span className="chip">Alarm signal</span>}
            </th>
            <td><Tagged text={r.operator_action[0]} /></td>
            <td><Tagged text={r.cause_candidates[0]} /></td>
            <td><button className={open === r.id ? "btn on" : "btn"} aria-expanded={open === r.id} aria-controls={`proc-${r.id}`}
              onClick={() => setOpen(open === r.id ? null : r.id)}>{open === r.id ? "Close" : "Open"}</button></td>
          </tr>
          {open === r.id && (
            <tr><td colSpan={4} className="sheet-cell">
              <article className="sheet" id={`proc-${r.id}`} aria-label={r.title}>
                <header><h3>{r.title}</h3><span className="muted n">{r.id}</span></header>
                <dl className="facts">
                  <dt>Signal</dt><dd><b>{r.tag}</b> {plant.byTag[r.tag]?.name.toLowerCase()}, {r.direction === "HI" ? "rising" : "falling"}</dd>
                  <dt>Why it is here</dt><dd>{r.why}</dd>
                  {r.trip_limit && <><dt>Limit</dt><dd>{r.trip_limit}</dd></>}
                </dl>
                <div className="sheet-cols">
                  <div><h4>Operator actions</h4><ol className="steps">{r.operator_action.map((a) => <li key={a}><span><Tagged text={a} /></span></li>)}</ol></div>
                  <div><h4>Possible causes</h4><ol className="causes">{r.cause_candidates.map((a) => <li key={a}><Tagged text={a} /></li>)}</ol></div>
                </div>
              </article>
            </td></tr>
          )}
        </tbody>
      ))}
    </table>
  );
}
