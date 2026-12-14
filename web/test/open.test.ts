import { readFileSync } from "node:fs";
import { beforeAll, describe, expect, it } from "vitest";
import type { Triage } from "../src/api";
import { alarmsAt, answer, loadDemo, type Demo } from "../src/demo";
import { showAgent, trackOpen, type OpenTrack } from "../src/names";

const read = async (path: string) => JSON.parse(readFileSync(`test/fixture/${path.replace("demo/", "")}`, "utf-8"));
let demo: Demo;
beforeAll(async () => {
  demo = await loadDemo(read);
});
const D1 = "89A0F3FA-103-D", D3 = "89A0F3FA-111-D", P2 = "30B2F21B-107-P";
const idsAt = (t: number) => new Set(alarmsAt(demo, "flood", t, true).map((a) => a.public_id));
const triage = (id: string) => (answer(demo, `/alarms/${id}`) as { triage: Triage[] }).triage;

/** Replays what the page does on each render: the open alarm against the list at that flood time. */
function replay(selected: string, times: number[]) {
  let track: OpenTrack = { id: null, listed: false };
  return times.map((t) => {
    const r = trackOpen(track, selected, idsAt(t));
    track = r.next;
    return r.close;
  });
}

describe("the open alarm when the replay restarts", () => {
  it("closes once the alarm leaves the list", () => {
    expect(replay(D3, [90, 91, 0])).toEqual([false, false, true]);
  });

  it("stays open while the list only grows, and when it is paused", () => {
    expect(replay(D3, [90, 90, 90])).toEqual([false, false, false]);
    expect(replay(D1, [0, 30, 90])).toEqual([false, false, false]);
  });

  it("closes only an alarm the list has held: a link to one that never arrived stays open", () => {
    expect(replay(D3, [0, 0, 30, 90, 0])).toEqual([false, false, false, false, true]);
    expect(replay(D3, [0, 30, 0])).toEqual([false, false, false]);
  });

  it("forgets the old alarm when another is opened", () => {
    const a = trackOpen({ id: null, listed: false }, D3, idsAt(90));
    const b = trackOpen(a.next, D1, idsAt(0));
    expect(b.close).toBe(false);
    expect(trackOpen(b.next, null, idsAt(0)).close).toBe(false);
  });
});

describe("the Agent block", () => {
  it("shows in the static demo only when the recording holds an agent answer", () => {
    expect(showAgent(triage(D1), true)).toBe(false);
    expect(showAgent(triage(P2), true)).toBe(true);
  });

  it("always shows in the live console, which can ask the agent", () => {
    expect(showAgent(triage(D1), false)).toBe(true);
  });
});
