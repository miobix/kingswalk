import { useMemo, useState, type ReactNode } from "react";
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

function AboutButton({ navigate }: { navigate: Nav }) {
  return <a href="/about" className="btn bar-btn" onClick={(e) => { e.preventDefault(); navigate("/about"); }}>What is this plant?</a>;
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
  const detail = useFetch<Detail>(selected ? `/alarms/${alarmPath(selected)}` : null, selected ? triageSeen[selected] ?? 0 : 0);
  const d = selected && detail.data?.alarm_id === selected ? detail.data : null;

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
      {shown.map((a) => (
        <button key={a.alarm_id} className={a.alarm_id === selected ? "row sel" : "row"} aria-current={a.alarm_id === selected}
          onClick={() => navigate(a.alarm_id === selected ? "/" : `/alarm/${alarmPath(a.alarm_id)}`)}>
          <PriorityIcon p={a.priority} />
          <span><b className="block">{alarmLine(a, plant)}</b><span className="muted small n">Plant {a.plant_code}, sample {a.raised_sample}</span></span>
        </button>
      ))}
      {!shown.length && <p className="muted pad">No open alarms.</p>}
    </nav>
  );
  if (!selected) return <Page top={<OverviewPlant perUnit={perUnit} navigate={navigate} />} list={list}><Status perUnit={perUnit} navigate={navigate} /></Page>;
  if (!d) return <Page top={<Loading error={detail.error} navigate={navigate} />} list={list} />;
  return <AlarmView key={d.alarm_id} d={d} plant={plant} navigate={navigate} list={list} />;
}

function Page({ top, list, children }: { top: ReactNode; list: ReactNode; children?: ReactNode }) {
  return (
    <main className="page">
      {top}
      <div className="columns">{list}<div className="right">{children}</div></div>
    </main>
  );
}

function AlarmView({ d, plant, navigate, list }: { d: Detail; plant: Plant; navigate: Nav; list: ReactNode }) {
  const data = useAlarmData(d);
  return <Page top={<SectionA d={d} plant={plant} navigate={navigate} data={data} />} list={list}><DetailBody d={d} plant={plant} data={data} /></Page>;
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

function OverviewPlant({ perUnit, navigate }: { perUnit: Record<string, { n: number; high: boolean }>; navigate: Nav }) {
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
          <AboutButton navigate={navigate} />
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

// ---------------------------------------------------------------- one alarm

const latest = (t: Triage[], path: string) => t.filter((r) => r.path === path).sort((a, b) => b.window_samples - a.window_samples)[0];
const explanationOf = (d: Detail) => latest(d.triage, "llm")?.explanation ?? "";

function useAlarmData(d: Detail) {
  const cited = citedTags(explanationOf(d));
  const tags = [...new Set([...d.signals, ...cited])].slice(0, MAX_TREND_SIGNALS);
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
        <span className="bar-actions"><AboutButton navigate={navigate} /><CloseButton navigate={navigate} /></span>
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
  const agree = spec.filter((t) => t.fault_class === final?.fault_class).map((t) => t.window_samples);
  const differ = spec.filter((t) => t.fault_class !== final?.fault_class);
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
        <h2 id="s3" className="bar"><span className="step">C</span>Model analysis</h2>
        <div className="pad stack-gap">
          <div>
            <h3>{final?.fault_class != null ? `Fault classifier: ${faultName(plant, final.fault_class)}` : "Fault classifier: no answer yet"}</h3>
            <p className="muted">
              A trained classifier, no language model. It answers again as more data arrives.
              {final && ` It gave this answer at ${listText(agree.map(String))} samples after the alarm`}
              {final && (differ.length ? `, but ${listText(differ.map((t) => `${faultName(plant, t.fault_class!)} at ${t.window_samples}`))}, so treat it with some care.` : ".")}
            </p>
          </div>
          <div>
            <h3>{llm ? `Language model explanation, written at ${llm.window_samples} samples` : "Language model explanation"}</h3>
            {llm?.explanation ? (
              <>
                <p className="muted">Generated text; it can be wrong. {cited.length > 0 && "Numbers match the plant in section A and the trends in section B."}</p>
                <p className="explanation">
                  {splitByTags(llm.explanation).map((p, i) => (
                    <span key={i}>{p.text}{p.tag && <a className="m" href="#s2" aria-label={`Signal ${cited.indexOf(p.tag) + 1}, ${p.tag}`}>{cited.indexOf(p.tag) + 1}</a>}</span>
                  ))}
                </p>
              </>
            ) : <p className="muted">No explanation for this alarm: the language model was off when it was analysed.</p>}
          </div>
        </div>
      </section>

      <section aria-labelledby="s4" className="panel">
        <h2 id="s4" className="bar"><span className="step">D</span>Response procedures</h2>
        <div className="pad">
          <p className="lead">Alarm response procedures for the signals in this alarm, best match first. Each one was written in advance for one signal moving in one direction, like a page of an alarm response manual. They are not records of past incidents.</p>
          {d.citations_error && <p className="warn">Procedures are unavailable: the tools server did not answer ({d.citations_error}).</p>}
          {d.citations.filter((c) => c.kind === "procedure").map((c) => <ProcedureCard key={c.ref} c={c} />)}
        </div>
      </section>
    </>
  );
}

function why(c: Citation): string {
  const tag = c.ref.slice(4).replace(/-(HI|LO)$/, "");
  const z = c.mean_z != null ? `${tag} moved ${c.mean_z > 0 ? "+" : ""}${Math.round(c.mean_z)} standard deviations from normal` : tag;
  return c.pipe_hops ? `${z}, ${c.pipe_hops} ${c.pipe_hops === 1 ? "hop" : "hops"} upstream of the alarm signals` : `${z}, one of the alarm signals`;
}

function ProcedureCard({ c }: { c: Citation }) {
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState<Procedure | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const toggle = () => {
    setOpen(!open);
    if (!full) get<Procedure>(c.href).then(setFull, (e) => setErr(String(e)));
  };
  return (
    <article className="procedure">
      <div>
        <h3>{c.title}</h3>
        <div className="muted small">{c.ref}, {why(c)}</div>
        {c.actions?.[0] && <p><b>First check:</b> {c.actions[0]}</p>}
        {c.causes?.[0] && <p><b>Likely cause:</b> {c.causes[0]}</p>}
        {open && (
          <div className="procedure-full" id={`proc-${c.ref}`}>
            {err && <p className="warn">The procedure could not be loaded: {err}</p>}
            {full && (
              <>
                <h4>All checks</h4><ol>{full.operator_action.map((a) => <li key={a}>{a}</li>)}</ol>
                <h4>Possible causes</h4><ul>{full.cause_candidates.map((a) => <li key={a}>{a}</li>)}</ul>
                <h4>If it is not handled</h4><p>{full.consequence}</p>
              </>
            )}
          </div>
        )}
      </div>
      <button className="btn" aria-expanded={open} aria-controls={`proc-${c.ref}`} onClick={toggle}>{open ? "Close procedure" : "Open procedure"}</button>
    </article>
  );
}
