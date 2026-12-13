import { useEffect, useLayoutEffect, useRef, useState } from "react";
import referenceUrl from "../../docs/img/plant-reference.svg?url";
import thumbnailUrl from "../../docs/img/plant-thumbnail.svg?url";

export type Variant = "reference" | "thumbnail";
export type Shade = { unit: string; priority: "high" | "medium"; label: string };
export type Mark = { tag: string; alarm: boolean; n?: number; name: string };

const URLS: Record<Variant, string> = { reference: referenceUrl, thumbnail: thumbnailUrl };
const texts: Partial<Record<Variant, Promise<string>>> = {};
const svgText = (v: Variant) => (texts[v] ??= fetch(URLS[v]).then((r) => r.text()));

// Where each unit's alarm count sits, in the diagram's own coordinates (placed by eye, clear of symbols and labels).
const COUNT_AT: Record<Variant, Record<string, [number, number]>> = {
  thumbnail: { REACTOR: [308, 470], SEPARATOR: [560, 398], STRIPPER: [752, 400], CONDENSER: [430, 262], COMPRESSOR: [700, 118] },
  reference: { REACTOR: [731, 922], SEPARATOR: [1141, 768], STRIPPER: [1691, 581], CONDENSER: [848, 360], COMPRESSOR: [1572, 495] },
};
const cellId = (v: Variant, unit: string) => (v === "thumbnail" ? `t:${unit}` : unit);

type Box = { x: number; y: number; width: number; height: number };
type Geo = { vb: number[]; boxes: Record<string, Box>; traced: string[] };

export function PlantDiagram({ variant, alt, shades = [], marks = [], trace = [] }: {
  variant: Variant; alt: string; shades?: Shade[]; marks?: Mark[]; trace?: string[];
}) {
  const host = useRef<HTMLDivElement>(null);
  const [svg, setSvg] = useState<string | null>(null);
  const [geo, setGeo] = useState<Geo | null>(null);
  const [px, setPx] = useState(1000);
  const ids = [...shades.map((s) => cellId(variant, s.unit)), ...marks.map((m) => m.tag)];
  const key = JSON.stringify([ids, trace]);

  useEffect(() => {
    let live = true;
    setGeo(null);
    svgText(variant).then((t) => live && setSvg(t));
    return () => {
      live = false;
    };
  }, [variant]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setPx(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useLayoutEffect(() => {
    const root = host.current?.querySelector("svg");
    if (!svg || !root) return;
    root.removeAttribute("width");
    root.removeAttribute("height");
    root.setAttribute("aria-hidden", "true");
    root.querySelectorAll<SVGElement>('[data-cell-id="note:title"], [data-cell-id^="note:eq-"]').forEach((e) => (e.style.display = "none"));
    // traced lines are redrawn in the overlay, so the diagram's dimming does not fade them
    const traced = trace.flatMap((id) => [...(root.querySelector(`[data-cell-id="${CSS.escape(id)}"]`)?.querySelectorAll("path") ?? [])]
      .filter((p) => p.getAttribute("fill") === "none" && p.getAttribute("stroke") !== "none")
      .map((p) => p.getAttribute("d") ?? ""));
    const b = root.viewBox.baseVal;
    const vb = [b.x, b.y, b.width, b.height];
    const boxes: Record<string, Box> = {};
    for (const id of ids) {
      const shape = root.querySelector(`[data-cell-id="${CSS.escape(id)}"]`)?.firstElementChild;
      if (shape instanceof SVGGraphicsElement) boxes[id] = shape.getBBox();
    }
    setGeo({ vb, boxes, traced });
  }, [svg, variant, key]);

  const k = geo ? geo.vb[2] / Math.max(px, 1) : 1; // diagram units per screen pixel
  return (
    <div className="plant" role="img" aria-label={alt}>
      <div ref={host} dangerouslySetInnerHTML={svg ? { __html: svg } : undefined} />
      {geo && (
        <svg className="plant-overlay" viewBox={geo.vb.join(" ")} aria-hidden="true">
          {geo.traced.map((d, i) => <path key={i} d={d} className="trace-line" style={{ strokeWidth: 5 * k }} />)}
          {shades.map((s) => {
            const b = geo.boxes[cellId(variant, s.unit)];
            const at = COUNT_AT[variant][s.unit];
            if (!b) return null;
            const pad = 8 * k;
            return (
              <g key={s.unit}>
                <rect className={`shade ${s.priority}`} x={b.x - pad} y={b.y - pad} width={b.width + 2 * pad} height={b.height + 2 * pad} rx={6 * k} style={{ strokeWidth: 3 * k }} />
                {at && <text className="halo" x={at[0]} y={at[1]} textAnchor="middle" fontSize={17 * k} fontWeight={700} style={{ strokeWidth: 6 * k }}>{s.label}</text>}
              </g>
            );
          })}
          {placeLabels(marks, geo, k).map(({ m, cx, cy, r, left, lx, ly }) => {
            return (
              <g key={m.tag}>
                <circle className={m.alarm ? "ring alarm" : "ring cited"} cx={cx} cy={cy} r={r} style={{ strokeWidth: 3 * k }} />
                {m.n && (
                  <g transform={`translate(${cx - r * 0.85} ${cy - r * 0.85})`}>
                    <circle className="badge" r={11 * k} />
                    <text className="badge-n" y={4.5 * k} textAnchor="middle" fontSize={13 * k} fontWeight={800}>{m.n}</text>
                  </g>
                )}
                <text className="halo" x={lx} y={ly} textAnchor={left ? "end" : "start"} fontSize={15 * k} style={{ strokeWidth: 5 * k }}>
                  <tspan fontWeight={800}>{m.tag}</tspan>
                  <tspan x={lx} dy={17 * k}>{m.name}</tspan>
                </text>
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
}

/** Ring and label for each mark; a label whose box would cover one already placed moves down below it (width
 * estimated from its longer line). */
function placeLabels(marks: Mark[], geo: Geo, k: number) {
  const LINE = 17 * k, ABOVE = 15 * k, CHAR = 8.5 * k;
  const placed: { x0: number; x1: number; top: number; bottom: number }[] = [];
  return marks.flatMap((m) => {
    const b = geo.boxes[m.tag];
    if (!b) return [];
    const cx = b.x + b.width / 2, cy = b.y + b.height / 2, r = Math.max(b.width, b.height) / 2 + 6 * k;
    const left = cx > geo.vb[0] + geo.vb[2] * 0.8;
    return [{ m, cx, cy, r, left, lx: left ? cx - r - 6 * k : cx + r + 6 * k }];
  }).sort((a, b) => a.cy - b.cy).map((p) => {
    const w = Math.max(p.m.tag.length, p.m.name.length) * CHAR;
    const x0 = p.left ? p.lx - w : p.lx, x1 = p.left ? p.lx : p.lx + w;
    let ly = p.cy + 4 * k;
    for (let moved = true; moved;) {
      moved = false;
      for (const q of placed) {
        if (x0 < q.x1 && x1 > q.x0 && ly - ABOVE < q.bottom && ly + LINE + 4 * k > q.top) {
          ly = q.bottom + ABOVE + 2 * k;
          moved = true;
        }
      }
    }
    placed.push({ x0, x1, top: ly - ABOVE, bottom: ly + LINE + 4 * k });
    return { ...p, ly };
  });
}
