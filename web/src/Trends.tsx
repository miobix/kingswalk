import { useEffect, useRef, useState } from "react";
import type { Plant, Trend } from "./api";
import { useT, type T } from "./i18n";

export type TrendRow = { tag: string; alarm: boolean; n?: number };

const SAMPLE_MIN = 3;
/** How long before the latest data the change began, from the plant's 3-minute samples. */
export function sinceText(samples: number, t: T): string {
  const min = samples * SAMPLE_MIN;
  if (min < 60) return t("{min} min", { min });
  const h = Math.floor(min / 60), m = min % 60;
  return m ? t("{h} h {m} min", { h, m }) : t("{h} h", { h });
}

const fmt = (v: number) => (Math.abs(v) >= 100 ? v.toFixed(1) : Math.abs(v) >= 10 ? v.toFixed(2) : v.toFixed(3));

function Marker({ row }: { row: TrendRow }) {
  const t = useT();
  if (row.n) return <span className={row.alarm ? "m ringed" : "m"}>{row.n}</span>;
  if (row.alarm) return <span className="m alarm-dot" aria-label={t("alarm signal")} />;
  return <span className="m" style={{ visibility: "hidden" }} />;
}

/** Section B: each signal in its own strip (default), or all in deviations from normal operation on one axis. */
export function Trends({ trend, rows, plant, onset, raised }: {
  trend: Trend; rows: TrendRow[]; plant: Plant; onset: number; raised: number;
}) {
  const t = useT();
  const [compare, setCompare] = useState(false);
  const s = trend.samples, n = s.length;
  const x = (sample: number) => ((sample - s[0]) / Math.max(s[n - 1] - s[0], 1)) * 1000;
  const band = { x: x(onset), w: Math.max(x(raised) - x(onset), 4) };
  const pct = (sample: number) => `${(x(sample) / 10).toFixed(1)}%`;

  return (
    <>
      <div role="group" aria-label={t("Trend view")} className="toggle-row">
        <button className={compare ? "btn" : "btn on"} aria-pressed={!compare} onClick={() => setCompare(false)}>{t("Separate signals")}</button>
        <button className={compare ? "btn on" : "btn"} aria-pressed={compare} onClick={() => setCompare(true)}>{t("Compare signals")}</button>
      </div>
      {compare ? <Compare {...{ trend, rows, plant, onset, raised }} /> : (
        <>
          <p className="lead">{t("Each signal in its own units. The shaded band runs from when the change began to the alarm.")}</p>
          {rows.map((r) => {
            const v = trend.series[r.tag];
            if (!v) return null;
            const lo = Math.min(...v), hi = Math.max(...v);
            const pts = v.map((y, i) => `${x(s[i]).toFixed(1)},${(48 - ((y - lo) / (hi - lo || 1)) * 44).toFixed(1)}`).join(" ");
            const name = plant.byTag[r.tag]?.name ?? r.tag;
            return (
              <div className="strip" key={r.tag}>
                <div className="strip-label"><Marker row={r} /><span><b>{r.tag}</b><span className="muted small block">{name}</span></span></div>
                <svg viewBox="0 0 1000 52" preserveAspectRatio="none" role="img" aria-label={t("{tag}, {name}, between {lo} and {hi}", { tag: r.tag, name, lo: fmt(lo), hi: fmt(hi) })}>
                  <rect className="band" x={band.x} y={0} width={band.w} height={52} />
                  <polyline points={pts} vectorEffect="non-scaling-stroke" className="series" />
                </svg>
                <div className="strip-last n">{fmt(v[n - 1])}</div>
              </div>
            );
          })}
          <div className="axis muted small"><span /><div><span style={{ left: pct(onset) }} className="mid">{t("change began {since} ago", { since: sinceText(s[n - 1] - onset, t) })}</span><span className="end">{t("latest data")}</span></div><span /></div>
        </>
      )}
    </>
  );
}

function Compare({ trend, rows, plant, onset, raised }: {
  trend: Trend; rows: TrendRow[]; plant: Plant; onset: number; raised: number;
}) {
  const tr = useT();
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(800);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const z = rows.flatMap((r) => {
    const sig = plant.byTag[r.tag], v = trend.series[r.tag];
    return sig && v ? [{ ...r, z: v.map((y) => (y - sig.mu) / sig.sd) }] : [];
  });
  const all = z.flatMap((r) => r.z);
  const top = Math.max(4, ...all) + 0.5, bottom = Math.min(-4, ...all) - 0.5;
  const H = 376, T = 10, B = 52, L = 62, labelW = Math.min(230, w * 0.32), W = Math.max(w - L - labelW - 12, 100);
  const s = trend.samples;
  const x = (sample: number) => L + ((sample - s[0]) / Math.max(s[s.length - 1] - s[0], 1)) * W;
  const y = (v: number) => T + ((top - v) / (top - bottom)) * (H - T - B);
  const out = z.filter((r) => r.z.some((v) => Math.abs(v) > 3));
  const calm = z.length - out.length;
  // labels at the right edge, by the line's last value, pushed apart so two-line labels never overlap
  const chars = Math.max(Math.floor(labelW / 7.6), 12);
  const labels = [
    ...out.map((r) => ({ r, at: y(r.z[r.z.length - 1]), lines: wrap(plant.byTag[r.tag]?.name ?? "", chars) })),
    ...(calm ? [{ r: null, at: y(0), lines: [] as string[] }] : []),
  ].sort((a, b) => a.at - b.at);
  labels.forEach((l, i) => {
    const prev = labels[i - 1];
    l.at = Math.max(l.at, prev ? prev.at + 22 + 16 * prev.lines.length : 14);
  });
  const last = labels[labels.length - 1];
  const over = last ? last.at + 16 * last.lines.length - (H - B) : 0;
  if (over > 0) labels.forEach((l) => (l.at -= over));
  const lx = L + W + 12;
  return (
    <>
      <p className="lead">{tr("All signals on one scale: how far each is from its normal-operation average, in standard deviations, as the detector sees them. Inside the grey band is normal.")}</p>
      <div ref={box}>
        <svg width={w} height={H} className="compare" role="img"
          aria-label={tr("{tags} leave the normal band; {calm} stay inside it.", { tags: out.map((r) => r.tag).join(", ") || tr("No signal"), calm })}>
          <rect className="normal" x={L} y={y(3)} width={W} height={y(-3) - y(3)} />
          <path d={`M${L} ${y(0)}H${L + W}`} className="zero" />
          <rect className="band" x={x(onset)} y={T} width={Math.max(x(raised) - x(onset), 3)} height={H - T - B} />
          <path d={`M${L} ${T}V${H - B}H${L + W}`} className="frame" />
          {[3, -3].map((v) => <text key={v} x={L - 6} y={y(v) + 5} textAnchor="end" className="tick">{v > 0 ? `+${v}` : v}</text>)}
          <text transform={`translate(16 ${(T + H - B) / 2}) rotate(-90)`} textAnchor="middle" className="tick">{tr("standard deviations from normal")}</text>
          <text x={x(onset)} y={H - B + 40} textAnchor="middle" className="tick">{tr("change began {since} ago", { since: sinceText(s[s.length - 1] - onset, tr) })}</text>
          <text x={L + W} y={H - B + 22} textAnchor="end" className="tick strong-tick">{tr("latest data")}</text>
          {z.map((r) => (
            <polyline key={r.tag} className={out.includes(r) ? "zline strong" : "zline"}
              points={r.z.map((v, i) => `${x(s[i]).toFixed(1)},${y(v).toFixed(1)}`).join(" ")} />
          ))}
          {labels.map(({ r, at, lines }) => r ? (
            <g key={r.tag}>
              <path d={`M${L + W + 2} ${y(r.z[r.z.length - 1])}L${lx - 3} ${at - 5}`} className="leader" />
              <text x={lx} y={at} className="zlabel"><tspan fontWeight={800}>{r.tag}</tspan>
                {lines.map((t, i) => <tspan key={i} x={lx} dy={i ? 16 : 18} className="zname">{t}</tspan>)}</text>
            </g>
          ) : <text key="calm" x={lx} y={at} className="zlabel muted-fill">{tr(calm === 1 ? "{n} other, normal" : "{n} others, normal", { n: calm })}</text>)}
        </svg>
      </div>
    </>
  );
}

function wrap(text: string, chars: number): string[] {
  const out: string[] = [];
  for (const word of text.split(" ")) {
    const cur = out[out.length - 1];
    if (cur !== undefined && cur.length + word.length < chars) out[out.length - 1] = `${cur} ${word}`;
    else out.push(word);
  }
  return out;
}
