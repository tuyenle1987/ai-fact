/* ---------- assembly lines in the city: which factories are connected, the road between two, the scooter on it ---------- */
import { nextOf } from "./generators";
import { state } from "./state";

export const GAP = 7; // factory i stands at x = (i % cols) * GAP, z = floor(i / cols) * GAP, 3 x 3 across (city.ts)
export const BELT = 0.4; // a belt's width
export const SPEED = 2.2; // how fast a scooter rides its line, in units a second

/** A line between two workflows, by their index in state.workflows: a task finished in a can move to b, and one
 * finished in b to a too when both. */
export interface Link {
  a: number;
  b: number;
  both: boolean;
}

export interface Pt {
  x: number;
  z: number;
}

/** One line for each two workflows where one lists the other in next, by the run-spec's rule (nextOf). */
export function links(): Link[] {
  const wfs = state.workflows,
    out: Link[] = [];
  wfs.forEach((w, a) =>
    nextOf(w).forEach(({ id }) => {
      const b = wfs.findIndex((x) => x.id === id),
        had = out.find((l) => (l.a === a && l.b === b) || (l.a === b && l.b === a));
      if (!had) out.push({ a, b, both: false });
      else if (had.a === b) had.both = true; // b listed a first
    }),
  );
  return out;
}

/** Line k's route from factory a to factory b in a city of cols columns: out of a's side wall, along the roads, into
 * b's. It runs ((k % 3) - 1) * 0.45 off the middle of each road and wall, so lines k and k + 1 sit side by side where
 * they share a road. */
export function route(a: number, b: number, cols: number, k: number): Pt[] {
  const o = ((k % 3) - 1) * 0.45,
    ca = a % cols,
    cb = b % cols,
    xA = ca * GAP,
    xB = cb * GAP,
    zA = Math.floor(a / cols) * GAP,
    zB = Math.floor(b / cols) * GAP;
  const s = Math.sign(cb - ca) || 1,
    wallA = xA + s * 1.5,
    wallB = ca === cb ? xB + 1.5 : xB - s * 1.5,
    XA = xA + (s * GAP) / 2, // the road beside a, on b's side
    XB = ca === cb ? XA : xB - (s * GAP) / 2,
    // with factories between them, the road round those: in front of their row, or just behind the front one of their rows
    Z = zA === zB ? zA - GAP / 2 : Math.min(zA, zB) + GAP / 2;
  const pts =
    XA === XB
      ? [
          { x: wallA, z: zA + o },
          { x: XA + o, z: zA + o },
          { x: XA + o, z: zB + o },
          { x: wallB, z: zB + o },
        ]
      : [
          { x: wallA, z: zA + o },
          { x: XA + o, z: zA + o },
          { x: XA + o, z: Z + o },
          { x: XB + o, z: Z + o },
          { x: XB + o, z: zB + o },
          { x: wallB, z: zB + o },
        ];
  return pts.filter((p, i) => i === 0 || p.x !== pts[i - 1].x || p.z !== pts[i - 1].z); // no legs of zero length
}

/** A leg's length: every leg runs along x or z. */
const legLength = (p: Pt, q: Pt): number => Math.abs(q.x - p.x) + Math.abs(q.z - p.z);

export function routeLength(pts: Pt[]): number {
  return pts.slice(1).reduce((n, q, i) => n + legLength(pts[i], q), 0);
}

/** How far line k's scooter has ridden along pts at t seconds: at SPEED, from a start point 0.618 of a round trip on
 * from line k - 1's, so the scooters do not move in step. */
export const ridden = (pts: Pt[], k: number, t: number): number => t * SPEED + ((k * 0.618) % 1) * 2 * routeLength(pts);

/** Where a scooter is after riding dist along a route, back and forth: at a's end at 0, at b's one route length later.
 * (dx, dz) is the way it goes. It carries the parcel toward b, and back to a too on a both-ways line. */
export function ride(pts: Pt[], dist: number, both: boolean): Pt & { dx: number; dz: number; parcel: boolean } {
  const L = routeLength(pts),
    d = dist % (2 * L),
    back = d > L;
  let left = back ? 2 * L - d : d,
    i = 1;
  for (; i < pts.length - 1 && left > legLength(pts[i - 1], pts[i]); i++) left -= legLength(pts[i - 1], pts[i]);
  const p = pts[i - 1],
    q = pts[i],
    len = legLength(p, q),
    way = back ? -1 : 1;
  return {
    x: p.x + ((q.x - p.x) * left) / len,
    z: p.z + ((q.z - p.z) * left) / len,
    dx: ((q.x - p.x) / len) * way,
    dz: ((q.z - p.z) / len) * way,
    parcel: both || !back,
  };
}
