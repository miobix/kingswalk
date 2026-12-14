import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { Triage } from "../src/api";
import { alarmsAt, answer, duration, hasFlood, loadDemo, type Demo } from "../src/demo";
import { explanationBlock } from "../src/names";

const read = async (path: string) => JSON.parse(readFileSync(`test/fixture/${path.replace("demo/", "")}`, "utf-8"));
let demo: Demo;
const ids = (xs: { public_id: string }[]) => xs.map((a) => a.public_id).sort();
const D1 = "89A0F3FA-103-D", D2 = "89A0F3FA-106-P", D3 = "89A0F3FA-111-D", P1 = "30B2F21B-103-D", P2 = "30B2F21B-107-P";

describe("the recording as the API", () => {
  it("loads every scenario the index lists", async () => {
    demo = await loadDemo(read);
    expect(demo.scenarios.map((s) => s.name)).toEqual(["flood", "picks"]);
    expect(duration(demo)).toBe(90);
  });

  it("answers what the console asks for, from the recording", () => {
    expect((answer(demo, `/alarms/${D1}`) as { public_id: string }).public_id).toBe(D1);
    expect((answer(demo, "/graph/XMEAS(1)") as { node: string }).node).toBe("XMEAS(1)");
    expect((answer(demo, `/procedures/${encodeURIComponent("ARR-XMEAS(1)-HI")}`) as { id: string }).id).toBe("ARR-XMEAS(1)-HI");
    expect((answer(demo, "/plant") as { signals: unknown[] }).signals.length).toBe(52);
    expect(answer(demo, "/agent")).toEqual({ available: false, busy: false });
  });

  it("slices a trend to the span and signals asked for, like the API", () => {
    const a = (answer(demo, `/alarms/${D1}`) as { plant_id: string; run_id: string });
    const q = `run=${a.run_id}&start=80&end=90&signals=XMEAS(1),XMV(3)`;
    const t = answer(demo, `/plants/${a.plant_id}/trend?${q}`) as { samples: number[]; series: Record<string, number[]> };
    expect(t.samples).toEqual([80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90]);
    expect(Object.keys(t.series)).toEqual(["XMEAS(1)", "XMV(3)"]);
    expect(t.series["XMEAS(1)"]).toHaveLength(11);
  });

  it("holds the signals an explanation names beside the alarm's own, and no others", () => {
    const a = answer(demo, `/alarms/${P1}`) as { plant_id: string; run_id: string };
    const q = (sig: string) => `/plants/${a.plant_id}/trend?run=${a.run_id}&start=80&end=90&signals=${sig}`;
    expect(Object.keys((answer(demo, q("XMEAS(1),XMV(3),XMEAS(7)")) as { series: object }).series)).toHaveLength(3);
    expect(() => answer(demo, q("XMEAS(40)"))).toThrow(/XMEAS\(40\)/);
  });

  it("fails loudly on anything it does not hold", () => {
    expect(() => answer(demo, "/alarms/nope")).toThrow(/not in the recording/);
    expect(() => answer(demo, "/graph/NOPE")).toThrow(/not in the recording/);
    expect(() => answer(demo, "/plants/p/trend?run=r&start=1&end=2&signals=XMEAS(1)")).toThrow(/not in the recording/);
    expect(() => answer(demo, "/health")).toThrow(/not in the recording/);
    const a = answer(demo, `/alarms/${D1}`) as { plant_id: string; run_id: string };
    expect(() => answer(demo, `/plants/${a.plant_id}/trend?run=${a.run_id}&start=80&end=90&signals=XMEAS(99)`)).toThrow(/XMEAS\(99\)/);
    expect(() => answer(demo, `/plants/${a.plant_id}/trend?run=${a.run_id}&start=900&end=910&signals=XMEAS(1)`)).toThrow(/not in the recording/);
  });
});

describe("what the list shows", () => {
  it("highlights: the picks at once, the flood's default alarms as they arrive", () => {
    expect(ids(alarmsAt(demo, "highlights", 0, false))).toEqual([D1, P1, P2].sort());
    expect(ids(alarmsAt(demo, "highlights", 30, false))).toEqual([D1, D2, P1, P2].sort());
    expect(ids(alarmsAt(demo, "highlights", 1000, false))).toEqual([D1, D2, P1, P2].sort());
  });

  it("the full list adds the rest of the flood, still as it arrives", () => {
    expect(ids(alarmsAt(demo, "highlights", 30, true))).toEqual([D1, D2, P1, P2].sort());
    expect(ids(alarmsAt(demo, "highlights", 90, true))).toEqual([D1, D2, D3, P1, P2].sort());
  });

  it("one view at a time", () => {
    expect(ids(alarmsAt(demo, "picks", 0, false))).toEqual([P1, P2].sort());
    expect(ids(alarmsAt(demo, "flood", 1000, false))).toEqual([D1, D2].sort());
    expect(ids(alarmsAt(demo, "flood", 1000, true))).toEqual([D1, D2, D3].sort());
    expect(hasFlood(demo, "picks")).toBe(false);
    expect(hasFlood(demo, "highlights")).toBe(true);
  });
});

describe("section C's language model block", () => {
  const triage = (id: string) => (answer(demo, `/alarms/${id}`) as { triage: Triage[] }).triage;
  it("shows the text when the model explained, the note when it was off, nothing when the agent carries the section", () => {
    expect(explanationBlock(triage(P1))).toBe("text");
    expect(explanationBlock(triage(D1))).toBe("off");
    expect(explanationBlock(triage(P2))).toBe("none");
  });

  it("says when the explanation was shed, not that the model was off", () => {
    expect(explanationBlock(triage(D3))).toBe("shed");
  });

  it("takes the explanation of the largest window, and an agent row never hides one", () => {
    const row = (path: string, w: number, explanation: string) => ({ path, window_samples: w, explanation }) as Triage;
    expect(explanationBlock([row("llm", 10, "early"), row("agent", 10, "x")])).toBe("text");
    expect(explanationBlock([row("llm", 10, "early"), row("llm", 40, "")])).toBe("off");
  });
});
