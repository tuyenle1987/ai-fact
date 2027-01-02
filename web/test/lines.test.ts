import { beforeEach, describe, expect, it } from "vitest";
import { BELT, GAP, links, ride, ridden, route, routeLength, type Pt } from "../src/lines";
import { norm, replaceState, state } from "../src/state";
import type { Workflow } from "../src/types";

beforeEach(() => {
  replaceState(norm({ playbooks: [], agents: [], workflows: [], tasks: [], skills: [], scripts: "", connectors: [] }));
});

const wf = (id: string, next?: string[]): Workflow => ({ id, name: id, next });

describe("which factories are connected", () => {
  it("A -> B gives one line from A to B, not both-ways", () => {
    state.workflows = [wf("A", ["B"]), wf("B")];
    expect(links()).toEqual([{ a: 0, b: 1, both: false }]);
    state.workflows = [wf("A"), wf("B", ["A"])]; // the line starts at the factory the task leaves
    expect(links()).toEqual([{ a: 1, b: 0, both: false }]);
  });

  it("A -> B plus B -> A gives one line, both-ways", () => {
    state.workflows = [wf("A", ["B"]), wf("B", ["A"]), wf("C")];
    expect(links()).toEqual([{ a: 0, b: 1, both: true }]);
  });

  it("a workflow's own id, an id no workflow has, and an id listed twice add nothing", () => {
    state.workflows = [wf("A", ["A", "gone"]), wf("B")];
    expect(links()).toEqual([]);
    state.workflows = [wf("A", ["B", "B"]), wf("B")];
    expect(links()).toEqual([{ a: 0, b: 1, both: false }]);
  });
});

/** The city as city.ts lays out n workflows: each factory's middle, and every spot an agent can stand at. A crew
 * stands 0.8 apart at z - 2.3, centred on its factory: these are the spots of each crew of 1 to 7 agents. */
function city(n: number): { cols: number; at: Pt[]; spots: Pt[] } {
  const cols = Math.max(1, Math.ceil(Math.sqrt(n))),
    cx = ((cols - 1) * GAP) / 2;
  const at = Array.from({ length: n }, (_, i) => ({ x: (i % cols) * GAP, z: Math.floor(i / cols) * GAP }));
  const crew = Array.from({ length: 13 }, (_, j) => (j - 6) * 0.4);
  const spots = [...at.flatMap((f) => crew.map((dx) => ({ x: f.x + dx, z: f.z - 2.3 }))), { x: cx + 2.6, z: -GAP + 2.2 }]; // the advisor
  return { cols, at, spots };
}

type Leg = [Pt, Pt];
interface Box {
  x0: number;
  x1: number;
  z0: number;
  z1: number;
}
const legsOf = (pts: Pt[]): Leg[] => pts.slice(1).map((p, i) => [pts[i], p]);
const alongX = ([p, q]: Leg): boolean => p.z === q.z;
/** What a leg covers, grown by g on every side. */
const cover = ([p, q]: Leg, g: number): Box => ({
  x0: Math.min(p.x, q.x) - g,
  x1: Math.max(p.x, q.x) + g,
  z0: Math.min(p.z, q.z) - g,
  z1: Math.max(p.z, q.z) + g,
});
const meets = (a: Box, b: Box): boolean => a.x0 < b.x1 && b.x0 < a.x1 && a.z0 < b.z1 && b.z0 < a.z1;
/** A factory's 3 x 3 lot, grown by half the belt width. */
const lot = (f: Pt): Box => ({ x0: f.x - 1.5 - BELT / 2, x1: f.x + 1.5 + BELT / 2, z0: f.z - 1.5 - BELT / 2, z1: f.z + 1.5 + BELT / 2 });
/** What a factory's four walls enclose. */
const inside = (f: Pt): Box => ({ x0: f.x - 1.5, x1: f.x + 1.5, z0: f.z - 1.5, z1: f.z + 1.5 });
const away = (s: Pt, b: Box): number => Math.hypot(Math.max(b.x0 - s.x, 0, s.x - b.x1), Math.max(b.z0 - s.z, 0, s.z - b.z1));

describe("the route between two factories", () => {
  it("runs on the roads for every two factories in every city of 2 to 16: wall to wall, clear of lots and agents", () => {
    const bad: string[] = [];
    /** On f's side wall: the one at x + 1.5 for side 1, at x - 1.5 for side -1. */
    const onWall = (p: Pt, f: Pt, side: number): boolean => p.x === f.x + side * 1.5 && Math.abs(p.z - f.z) < 1.5;
    // the roads run 1.8 wide down the middle between the rows and columns, at k * GAP - GAP / 2 (city.ts)
    const onRoad = (v: number): boolean => Math.abs(v - (Math.round((v + GAP / 2) / GAP) * GAP - GAP / 2)) + BELT / 2 <= 0.9;
    for (let n = 2; n <= 16; n++) {
      const { cols, at, spots } = city(n),
        lots = at.map(lot);
      for (let a = 0; a < n; a++)
        for (let b = 0; b < n; b++)
          for (let k = 0; a !== b && k < 3; k++) {
            const pts = route(a, b, cols, k),
              legs = legsOf(pts),
              say = `${n} factories, ${a} -> ${b}, lane ${k} ${JSON.stringify(pts)}:`;
            // out of a by the wall on b's side, into b by the wall on a's; in one column, both by the +x wall
            const dir = Math.sign(at[b].x - at[a].x) || 1;
            if (!onWall(pts[0], at[a], dir)) bad.push(`${say} starts off a's side wall on b's side`);
            if (!onWall(pts[pts.length - 1], at[b], at[a].x === at[b].x ? 1 : -dir)) bad.push(`${say} ends off b's side wall on a's side`);
            legs.forEach((leg, i) => {
              const [p, q] = leg,
                belt = cover(leg, BELT / 2); // the leg grown by half the belt width on every side
              if ((p.x === q.x) === (p.z === q.z)) bad.push(`${say} leg ${i} is not straight along x or z`);
              if (i > 0 && i < legs.length - 1 && !onRoad(alongX(leg) ? p.z : p.x)) bad.push(`${say} leg ${i}'s belt is off the road`);
              lots.forEach((l, j) => {
                const touches = meets(cover(leg, 0), l),
                  may = (j === a && i === 0) || (j === b && i === legs.length - 1);
                if (touches !== may) bad.push(`${say} leg ${i} ${touches ? "crosses" : "misses"} factory ${j}'s lot`);
                // a first or last leg meets its own lot at the wall only: no leg runs through a factory
                if (meets(cover(leg, 0), inside(at[j]))) bad.push(`${say} leg ${i} runs through factory ${j}`);
              });
              spots.forEach((s) => {
                if (away(s, belt) < 0.3) bad.push(`${say} leg ${i}'s belt passes ${JSON.stringify(s)}`);
              });
            });
          }
    }
    expect(bad.slice(0, 10), `${bad.length} problems`).toEqual([]);
  });

  it("two lines one after the other (k and k + 1) that share a road run side by side and never overlap", () => {
    const bad: string[] = [];
    for (let n = 2; n <= 16; n++) {
      const { cols } = city(n),
        pairs: [number, number][] = [];
      for (let a = 0; a < n; a++) for (let b = 0; b < n; b++) if (a !== b) pairs.push([a, b]);
      // each leg's belt on lane k, and whether it runs along x
      const belts = (k: number) => pairs.map(([a, b]) => legsOf(route(a, b, cols, k)).map((l) => ({ x: alongX(l), box: cover(l, BELT / 2) })));
      for (let k = 0; k < 3; k++) {
        const mine = belts(k),
          next = belts(k + 1);
        pairs.forEach(([a, b], i) =>
          pairs.forEach(([c, d], j) => {
            if ((a === c && b === d) || (a === d && b === c)) return; // the same two factories: one line
            // legs share a road when they run the same way along it; a leg that crosses a road runs the other way
            for (const l1 of mine[i])
              for (const l2 of next[j])
                if (l1.x === l2.x && meets(l1.box, l2.box)) bad.push(`${n} factories: ${a} -> ${b} on lane ${k}, ${c} -> ${d} on lane ${k + 1}`);
          }),
        );
      }
    }
    expect(bad.slice(0, 10), `${bad.length} problems`).toEqual([]);
  });
});

describe("the scooter on a line", () => {
  const pts = route(0, 2, 3, 0); // out of A, to the road in front of the row, along it past the middle factory, into B
  const L = routeLength(pts);
  const expectAt = (d: number, p: Pt): void => {
    const r = ride(pts, d, false);
    expect(r.x).toBeCloseTo(p.x);
    expect(r.z).toBeCloseTo(p.z);
  };

  it("is at A's end at time 0, at B's end one route length later, and back at A's end two later", () => {
    expect(legsOf(pts)).toHaveLength(5);
    expectAt(0, pts[0]);
    expectAt(L, pts[pts.length - 1]);
    expectAt(2 * L, pts[0]);
    expectAt(3 * L, pts[pts.length - 1]); // and on, nonstop
  });

  it("carries the parcel toward B and rides back empty; on a both-ways line it carries it both ways", () => {
    for (const f of [0, 0.01, 0.3, 0.6, 0.99]) {
      expect([ride(pts, f * L, false).parcel, ride(pts, (1 + f) * L + 0.01, false).parcel], `${f}`).toEqual([true, false]);
      expect([ride(pts, f * L, true).parcel, ride(pts, (1 + f) * L + 0.01, true).parcel], `${f}`).toEqual([true, true]);
    }
  });

  it("points along the leg it is on, the way it goes: toward B, then back toward A", () => {
    let from = 0;
    for (const [p, q] of legsOf(pts)) {
      const len = Math.abs(q.x - p.x) + Math.abs(q.z - p.z),
        dx = (q.x - p.x) / len,
        dz = (q.z - p.z) / len;
      for (const [d, sign] of [
        [from + len / 2, 1], // there
        [2 * L - from - len / 2, -1], // and back
      ]) {
        const r = ride(pts, d, false),
          on = ride(pts, d + 0.01, false);
        expect([r.dx, r.dz].map((v) => v * sign + 0), `${d}`).toEqual([dx + 0, dz + 0]);
        expect((on.x - r.x) / 0.01).toBeCloseTo(r.dx); // it moves the way it faces
        expect((on.z - r.z) / 0.01).toBeCloseTo(r.dz);
      }
      from += len;
    }
  });

  it("rides 2.2 along its route a second, each line from its own point of the round trip, so none move in step", () => {
    for (const k of [0, 1, 7]) for (const t of [0, 2.5, 1.7e9]) expect(ridden(pts, k, t + 1) - ridden(pts, k, t), `${k} ${t}`).toBeCloseTo(2.2, 4);
    // lines 0 to 15 on one route at one time: each at its own point of the round trip, 0.03 of it or more from the next
    const at = Array.from({ length: 16 }, (_, k) => (ridden(pts, k, 0) / (2 * L)) % 1).sort((x, y) => x - y);
    at.forEach((f, i) => expect((at[(i + 1) % at.length] - f + 1) % 1, `${f}`).toBeGreaterThan(0.03));
  });
});
