import { useEffect, useMemo, useRef, useState } from "react";
import { alarmPath, byUrgency, get, useFetch } from "./api";
import type { Alarm, Citation, Detail, GraphNode, Plant, Procedure, Trend, Triage } from "./api";
import { PlantDiagram, type Mark, type Shade, type Variant } from "./Diagram";
import { useLang, useT, type T } from "./i18n";
import { STATIC } from "./mode";
import { Trends, type TrendRow } from "./Trends";
import { UNITS, UNIT_NAME, UNIT_TAG, alarmLine, citedTags, explanationBlock, faultName, latest, listText, lower, showAgent, splitByTags, trackOpen, unitsOf, type OpenTrack } from "./names";

type Nav = (to: string) => void;
const TREND_BEFORE = 30, TREND_AFTER = 60, MAX_TREND_SIGNALS = 8, TRACE_HOPS = 2;

export function PriorityIcon({ p, size = 18 }: { p: "high" | "medium" | null; size?: number }) {
  const d = p === "high" ? "M9 0L18 9L9 18L0 9Z" : p === "medium" ? "M9 1L18 17H0Z" : "M3 9H15";
  return <svg width={size} height={size} viewBox="0 0 18 18" aria-hidden="true" className={`prio ${p ?? "none"}`}><path d={d} /></svg>;
}


export function AlarmsPage({ alarms, plant, selected, navigate, triageSeen }: {
  alarms: Alarm[]; plant: Plant; selected: string | null; navigate: Nav; triageSeen: Record<string, number>;
}) {
  const t = useT();
  const open = useRef<OpenTrack>({ id: null, listed: false });
  useEffect(() => {
    const { next, close } = trackOpen(open.current, selected, new Set(alarms.map((a) => a.public_id)));
    open.current = next;
    if (STATIC && close) navigate("/");
  }, [alarms, selected]);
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
      <h2 id="lh" className="bar">{t("Open alarms by unit")}</h2>
      <div className="unit-filter">
        {UNITS.filter((u) => perUnit[u].n).map((u) => (
          <button key={u} className={unit === u ? "btn on" : "btn"} aria-pressed={unit === u} onClick={() => setUnit(u)}>
            {t(UNIT_NAME[u])} <span className="n dim">{perUnit[u].n}</span>
          </button>
        ))}
        <button className={unit ? "btn" : "btn on"} aria-pressed={!unit} onClick={() => setUnit(null)}>{t("All")} <span className="n dim">{sorted.length}</span></button>
      </div>
      <div className="muted small list-hint">
        {unit ? t("{unit}: {n} of {total} open alarms, highest priority first.", { unit: t(UNIT_NAME[unit]), n: shown.length, total: sorted.length })
          : t("All {total} open alarms, highest priority first.", { total: sorted.length })}
        {" "}{selected ? t("Select the open one again to close it.") : t("Select one to open it.")}
      </div>
      <div className="rows">
      {shown.map((a) => (
        <button key={a.alarm_id} className={a.public_id === selected ? "row sel" : "row"} aria-current={a.public_id === selected}
          onClick={() => navigate(a.public_id === selected ? "/" : `/alarm/${a.public_id}`)}>
          <PriorityIcon p={a.priority} />
          <span><b className="block">{alarmLine(a, plant, t)}</b><span className="muted small n">{t("Plant {code}, sample {sample}", { code: a.plant_code, sample: a.raised_sample })}</span>
            {a.plant_id === INJECTED && <span className="chip plain">Injected</span>}</span>
        </button>
      ))}
      {!shown.length && <p className="muted pad">{t("No open alarms.")}</p>}
      </div>
    </nav>
  );
  return (
    <main className="page split">
      {list}
      <div className="content">
        {!selected ? <><OverviewPlant perUnit={perUnit} /><Status perUnit={perUnit} navigate={navigate} />{!STATIC && <InjectPanel plant={plant} />}</>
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
  const t = useT();
  return (
    <section className="panel">
      <h2 className="bar"><span className="step">A</span>{t("Anomalies detected")}<CloseButton navigate={navigate} /></h2>
      <p className="pad">{error ? t("This alarm could not be loaded: {error}", { error }) : t("Loading the alarm.")}</p>
    </section>
  );
}

function CloseButton({ navigate }: { navigate: Nav }) {
  const t = useT();
  return (
    <button className="btn bar-btn" onClick={() => navigate("/")}>
      <svg width="14" height="14" aria-hidden="true"><path d="M2 2L12 12M12 2L2 12" stroke="currentColor" strokeWidth="2.5" /></svg>{t("Close alarm")}
    </button>
  );
}

function OverviewPlant({ perUnit }: { perUnit: Record<string, { n: number; high: boolean }> }) {
  const t = useT();
  const [variant, setVariant] = useState<Variant>("thumbnail");
  const on = UNITS.filter((u) => perUnit[u].n);
  const shades: Shade[] = on.map((u) => ({
    unit: u, priority: perUnit[u].high ? "high" : "medium",
    label: t(perUnit[u].n === 1 ? "{n} alarm" : "{n} alarms", { n: perUnit[u].n }),
  }));
  const urgent = on.filter((u) => perUnit[u].high);
  return (
    <section aria-labelledby="o1" className="panel">
      <h2 id="o1" className="bar">{t("Plant overview")}
        <span className="bar-actions">
          <button className="btn bar-btn stack" aria-pressed={variant === "reference"} onClick={() => setVariant(variant === "thumbnail" ? "reference" : "thumbnail")}>
            <span className={variant === "thumbnail" ? "" : "hidden"}>{t("See full plant")}</span>
            <span className={variant === "thumbnail" ? "hidden" : ""} aria-hidden={variant === "thumbnail"}>{t("See simplified plant")}</span>
          </button>
        </span>
      </h2>
      <div className="pad">
        <p className="lead big">
          {on.length ? t(on.length === 1 ? "{n} unit has open alarms." : "{n} units have open alarms.", { n: on.length }) : t("No open alarms.")}
          {urgent.length > 0 && " " + t("The most urgent are on the {units}.", { units: listText(urgent.map((u) => lower(t(UNIT_NAME[u]))), t) })}
        </p>
        <PlantDiagram variant={variant} shades={shades}
          alt={`${t(variant === "thumbnail" ? "Plant overview" : "Plant diagram")}. ${shades.map((s) => t(s.priority === "high" ? "{unit}: {label}, at least one high" : "{unit}: {label}, medium only", { unit: t(UNIT_NAME[s.unit]), label: s.label })).join(". ") || t("No unit has open alarms")}.`} />
        <div className="legend muted small">
          <span><svg width="26" height="16" aria-hidden="true"><rect x="2" y="2" width="22" height="12" rx="3" className="shade high" /></svg>{t("At least one high priority alarm")}</span>
          <span><svg width="26" height="16" aria-hidden="true"><rect x="2" y="2" width="22" height="12" rx="3" className="shade medium" /></svg>{t("Medium priority alarms only")}</span>
          <span><svg width="26" height="16" aria-hidden="true"><rect x="2" y="2" width="22" height="12" rx="3" className="shade none" /></svg>{t("No open alarms")}</span>
        </div>
      </div>
    </section>
  );
}

function Status({ perUnit, navigate }: { perUnit: Record<string, { n: number; high: boolean }>; navigate: Nav }) {
  const t = useT();
  return (
    <section aria-labelledby="o2" className="panel">
      <h2 id="o2" className="bar">{t("No alarm selected")}</h2>
      <div className="pad">
        <p className="lead">{t("Select an alarm on the left to open it. Select it again, or close it, to come back here.")}</p>
        <table className="status">
          <caption>{t("Plant status by unit")}</caption>
          <thead><tr><th scope="col">{t("Unit")}</th><th scope="col">{t("Open alarms")}</th><th scope="col">{t("Highest priority")}</th></tr></thead>
          <tbody>
            {UNITS.map((u) => {
              const p = perUnit[u].n ? (perUnit[u].high ? "high" : "medium") : null;
              return (
                <tr key={u}>
                  <th scope="row">{t(UNIT_NAME[u])} <span className="muted small">{UNIT_TAG[u]}</span></th>
                  <td className="n">{perUnit[u].n}</td>
                  <td><span className="inline"><PriorityIcon p={p} size={16} />{t(p === "high" ? "High" : p === "medium" ? "Medium" : "None")}</span></td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p>{t("New to this plant?")} <a href={STATIC ? "#/about" : "/about"} onClick={(e) => { e.preventDefault(); navigate("/about"); }}>{t("Read about the plant")}</a>{t(": what each unit does, what is measured and where the data comes from.")}</p>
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
  const tr = useT();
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
  const sensed = g1 && !g1.up.nodes.length ? g1.down.nodes.find((n) => n.hops === 1 && n.id in UNIT_NAME)?.id ?? null : null; // a sensor: trace its vessel
  const g2 = useFetch<GraphNode>(sensed ? `/graph/${encodeURIComponent(sensed)}` : null).data;
  const anchor = sensed ?? traced, graph = sensed ? g2 : g1;
  const named = (ts: string[]) => listText(ts.map((t) => `${lower(name(t))} ${t}`), tr);

  let story: string;
  if (d.priority === "high") story = tr("{name} is close to its trip limit; the plant shuts down if it gets there.", { name: name(d.signals[0]) });
  else if (!trend) story = tr("Reading the signals.");
  else if (!out.length) story = tr("No single signal left its normal range: {signals} moved together in a way normal operation does not explain.", { signals: named(d.signals) });
  else story = tr(out.length > 1 ? "The {signals} moved well outside their normal range." : "The {signals} moved well outside its normal range.", { signals: named(out) }) +
    (inside.length ? " " + tr(inside.length > 1 ? "The detector also counts the {signals}, though each stays inside its normal range on its own." : "The detector also counts the {signals}, though it stays inside its normal range on its own.", { signals: named(inside) }) : "");

  const marks: Mark[] = rows.map((r) => ({ tag: r.tag, alarm: r.alarm, n: r.n, name: lower(name(r.tag)) }));
  const near = new Set([anchor, ...(graph?.up.nodes.filter((n) => n.hops <= TRACE_HOPS).map((n) => n.id) ?? [])].filter(Boolean) as string[]);
  const trace = graph ? [`sense:${traced}>${anchor}`, ...[...near].flatMap((a) => [...near].map((b) => `pipe:${a}>${b}`))] : [];

  return (
    <section aria-labelledby="s1" className="panel">
      <h2 id="s1" className="bar"><span className="step">A</span>{tr("Anomalies detected")}
        <span className="bar-actions"><CloseButton navigate={navigate} /></span>
      </h2>
      <div className="pad">
        <div className="inline strong"><PriorityIcon p={d.priority} size={20} /><span className={d.priority}>{tr(d.priority === "high" ? "High priority" : "Medium priority")}</span><span className="muted regular">{tr("Plant {code}", { code: d.plant_code })}</span></div>
        <h1>{tr("Alarm detected at the {name}, {key}", { name: lower(name(key)), key })}</h1>
        <p className="lead big">{story}</p>
        <PlantDiagram variant="reference" marks={marks} trace={trace}
          alt={`${tr("Plant diagram. Alarm signals ringed: {signals}.", { signals: d.signals.join(", ") })}${rows.some((r) => r.n) ? " " + tr("Signals named in the explanation numbered: {list}.", { list: rows.filter((r) => r.n).map((r) => `${r.n} ${r.tag}`).join(", ") }) : ""}`} />
        <div className="legend muted small">
          <span><svg width="20" height="20" aria-hidden="true"><circle cx="10" cy="10" r="8" className="ring alarm" strokeWidth={2.5} /></svg>{tr("Signals the detector flagged")}</span>
          {rows.some((r) => r.n) && <span><span className="m">1</span>{tr("Signals named in the explanation (section C)")}</span>}
          {traced && graph && <span><svg width="26" height="10" aria-hidden="true"><path d="M0 5H26" className="trace-key" /></svg>{sensed ? tr("Lines feeding the {unit}, which {tag} measures", { unit: lower(tr(UNIT_NAME[sensed] ?? sensed)), tag: traced }) : tr("Lines feeding {tag}", { tag: traced })}</span>}
        </div>
      </div>
    </section>
  );
}

function DetailBody({ d, plant, data }: { d: Detail; plant: Plant; data: AlarmData }) {
  const tr = useT();
  const { rows, trend, trendError } = data;
  const spec = d.triage.filter((t) => t.path === "specialist" && t.fault_class != null).sort((a, b) => a.window_samples - b.window_samples);
  const llm = latest(d.triage, "llm");
  const final = spec[spec.length - 1];
  const cited = citedTags(llm?.explanation ?? "");

  return (
    <>
      <section aria-labelledby="s2" className="panel">
        <h2 id="s2" className="bar"><span className="step">B</span>{tr("Sensor trends")}</h2>
        <div className="pad">
          {trend ? <Trends trend={trend} rows={rows} plant={plant} onset={d.onset_sample} raised={d.raised_sample} />
            : <p>{trendError ? tr("The trends could not be loaded: {error}", { error: trendError }) : tr("Loading the trends.")}</p>}
        </div>
      </section>

      <section aria-labelledby="s3" className="panel">
        <h2 id="s3" className="bar"><span className="step">C</span>{tr("Classifier and language model")}</h2>
        <div className="pad outputs">
          <div className="output">
            <h3>{tr("Fault classifier")}</h3>
            <p className="answer">{final?.fault_class != null ? `${faultName(plant, final.fault_class)[0].toUpperCase()}${faultName(plant, final.fault_class).slice(1)}` : tr("No answer yet")}</p>
          </div>
          {explanationBlock(d.triage) !== "none" && <div className="output">
            <h3>{tr("Language model explanation")}</h3>
            {llm?.explanation ? (
              <>
                <p className="explanation">
                  {splitByTags(llm.explanation).map((p, i) => (
                    <span key={i}>{p.text}{p.tag && (
                      <span className="nowrap">{p.tag.lead}{p.tag.tag}<a className="m" href="#s2" onClick={STATIC ? (e) => { e.preventDefault(); document.getElementById("s2")?.scrollIntoView(); } : undefined} aria-label={tr("Signal {n}, {tag}", { n: cited.indexOf(p.tag.tag) + 1, tag: p.tag.tag })}>{cited.indexOf(p.tag.tag) + 1}</a>{p.tag.tail}</span>
                    )}</span>
                  ))}
                </p>
              </>
            ) : <p className="muted">{explanationBlock(d.triage) === "shed"
              ? tr("No explanation for this alarm: it was skipped because the explanation queue was full.")
              : tr("No explanation for this alarm: the language model was off when it was analysed.")}</p>}
          </div>}
          <AgentOutput d={d} plant={plant} />
        </div>
      </section>

      <section aria-labelledby="s4" className="panel">
        <h2 id="s4" className="bar"><span className="step">D</span>{tr("Response procedures")}</h2>
        <div className="pad">
          <p className="lead">{tr("Alarm response procedures: first for the alarm signals themselves, then for the signals upstream that moved most. Each one was written in advance for one signal moving in one direction, like a page of an alarm response manual. They are not records of past incidents.")}</p>
          <Procedures d={d} plant={plant} trend={trend} trendFailed={!!trendError} />
        </div>
      </section>
    </>
  );
}

const CLOSING = /^\W*(Fault|Records|Unit)\W*:.*$/gim;
const recordText = (ref: string, tr: T) => ref.replace(/^ARR-(.*)-(HI|LO)$/, (_, tag, dir) => `${tag} ${tr(dir === "HI" ? "high" : "low")}`);

function AgentOutput({ d, plant }: { d: Detail; plant: Plant }) {
  const tr = useT();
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

  if (!showAgent(d.triage, STATIC)) return null;
  const available = status.data?.available ?? false;
  const records = (row?.citations ?? []).filter((c) => c.kind === "procedure").map((c) => recordText(c.ref, tr));
  const unit = row?.citations?.find((c) => c.kind === "graph")?.ref;
  const text = (row?.explanation ?? "").replace(CLOSING, "").trim();
  const fault = row ? (row.fault_class ? faultName(plant, row.fault_class) : tr("it could not tell the fault")) : "";
  return (
    <div className="output">
      <h3>{tr("Agent")}</h3>
      <p className="muted">{tr("A language model that looks things up itself (plant graph, procedures, classifier, trends) and gives its own answer.")}</p>
      {row && (
        <>
          <p className="answer">{fault.charAt(0).toUpperCase() + fault.slice(1)}</p>
          {unit && <p><b>{tr("Where it starts:")}</b> {UNIT_NAME[unit] ? tr(UNIT_NAME[unit]) : plant.byTag[unit] ? `${plant.byTag[unit].name}, ${unit}` : unit}</p>}
          {records.length > 0 && <p><b>{tr("Procedures it picked:")}</b> {listText(records, tr)}</p>}
          {text && <p className="explanation">{text}</p>}
        </>
      )}
      {!STATIC && <p className="agent-ask">
        <button className="btn" disabled={!available || asking || status.data?.busy} onClick={ask}>{row ? "Ask the agent again" : "Ask the agent"}</button>
        <span className="muted">{asking ? "The agent is working through its tools; this takes up to a minute."
          : !status.data ? "" : !available ? "The agent needs the language model, which is not running."
          : status.data.busy ? "The agent is busy with another alarm." : ""}</span>
      </p>}
      {error && <p>The agent could not answer: {error}</p>}
    </div>
  );
}

function why(c: Citation, tr: T): string {
  const z = c.mean_z != null ? tr(c.mean_z > 0 ? "Rose {n} standard deviations from normal" : "Fell {n} standard deviations from normal", { n: Math.abs(Math.round(c.mean_z)) }) : tr("Moved from normal");
  return c.pipe_hops ? `${z}${tr(c.pipe_hops === 1 ? ", {n} line upstream of the alarm signals." : ", {n} lines upstream of the alarm signals.", { n: c.pipe_hops })}` : `${z}${tr("; it is one of the alarm signals.")}`;
}

type Row = Procedure & { tag: string; direction: "HI" | "LO"; trip_limit: string | null; why: string; own: boolean };

/** Each alarm signal's own procedure first (its direction from where it stands at the alarm), then the matched ones. */
function useProcedures(d: Detail, plant: Plant, trend: Trend | null, trendFailed: boolean): Row[] | null {
  const tr = useT(), lang = useLang();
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
    const ids: [string, string, boolean][] = [...own.map((id) => [id, "", true] as [string, string, boolean]), ...cites.map((c) => [c.ref, why(c, tr), false] as [string, string, boolean])];
    Promise.allSettled(ids.map(([id]) => get<Row>(`/procedures/${encodeURIComponent(id)}`))).then((rs) => live && setRows(
      rs.flatMap((r, i) => (r.status === "fulfilled" ? [{ ...r.value, why: ids[i][2] ? tr("It is an alarm signal.") : ids[i][1], own: ids[i][2] }] : []))));
    return () => {
      live = false;
    };
  }, [key, !!trend, trendFailed, lang]);
  return rows;
}

const Tagged = ({ text }: { text: string }) => <>{text.split(/(XM(?:EAS|V)\(\d+\))/).map((p, i) => (i % 2 ? <b key={i}>{p}</b> : p))}</>;

function Procedures({ d, plant, trend, trendFailed }: { d: Detail; plant: Plant; trend: Trend | null; trendFailed: boolean }) {
  const tr = useT();
  const rows = useProcedures(d, plant, trend, trendFailed);
  const [open, setOpen] = useState<string | null>(null);
  if (d.citations_error && !rows?.length) return <p className="warn">{tr("Procedures are unavailable: the tools server did not answer ({error}).", { error: d.citations_error })}</p>;
  if (!rows) return <p>{tr("Loading the procedures.")}</p>;
  const dir = (r: Row) => tr(r.direction === "HI" ? "high" : "low");
  return (
    <table className="procs">
      <thead><tr><th scope="col">{tr("Signal")}</th><th scope="col">{tr("First check")}</th><th scope="col">{tr("Likely cause")}</th><th scope="col"><span className="sr">{tr("Procedure")}</span></th></tr></thead>
      {rows.map((r) => (
        <tbody key={r.id} className={open === r.id ? "open" : undefined}>
          <tr>
            <th scope="row">
              <span className="block"><b>{r.tag}</b> {dir(r)}</span>
              <span className="muted small block">{plant.byTag[r.tag]?.name}</span>
              {r.own && <span className="chip">{tr("Alarm signal")}</span>}
            </th>
            <td><Tagged text={r.operator_action[0]} /></td>
            <td><Tagged text={r.cause_candidates[0]} /></td>
            <td><button className={open === r.id ? "btn on" : "btn"} aria-expanded={open === r.id} aria-controls={`proc-${r.id}`}
              onClick={() => setOpen(open === r.id ? null : r.id)}>{tr(open === r.id ? "Close" : "Open")}</button></td>
          </tr>
          {open === r.id && (
            <tr><td colSpan={4} className="sheet-cell">
              <article className="sheet" id={`proc-${r.id}`} aria-label={r.title}>
                <header><h3>{r.title}</h3><span className="muted n">{r.id}</span></header>
                <dl className="facts">
                  <dt>{tr("Signal")}</dt><dd><b>{r.tag}</b> {plant.byTag[r.tag]?.name.toLowerCase()}, {tr(r.direction === "HI" ? "rising" : "falling")}</dd>
                  <dt>{tr("Why it is here")}</dt><dd>{r.why}</dd>
                  {r.trip_limit && <><dt>{tr("Limit")}</dt><dd>{r.trip_limit}</dd></>}
                </dl>
                <div className="sheet-cols">
                  <div><h4>{tr("Operator actions")}</h4><ol className="steps">{r.operator_action.map((a) => <li key={a}><span><Tagged text={a} /></span></li>)}</ol></div>
                  <div><h4>{tr("Possible causes")}</h4><ol className="causes">{r.cause_candidates.map((a) => <li key={a}><Tagged text={a} /></li>)}</ol></div>
                </div>
              </article>
            </td></tr>
          )}
        </tbody>
      ))}
    </table>
  );
}
