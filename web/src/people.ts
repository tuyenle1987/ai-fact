/* ---------- little people (shared by city + factory) ---------- */
import * as THREE from "three";
import { state } from "./state";
import type { Agent } from "./types";

interface Limbs {
  armL: THREE.Group;
  armR: THREE.Group;
  legL: THREE.Group;
  legR: THREE.Group;
}

export function box(w: number, h: number, d: number, c: number): THREE.Mesh {
  return new THREE.Mesh(new THREE.BoxGeometry(w, h, d), new THREE.MeshStandardMaterial({ color: c }));
}
export function cone(r: number, h: number, c: number): THREE.Mesh {
  return new THREE.Mesh(new THREE.ConeGeometry(r, h, 5), new THREE.MeshStandardMaterial({ color: c }));
}
function cyl(rt: number, rb: number, h: number, c: number): THREE.Mesh {
  return new THREE.Mesh(new THREE.CylinderGeometry(rt, rb, h, 14), new THREE.MeshStandardMaterial({ color: c }));
}
function sph(r: number, c: number): THREE.Mesh {
  return new THREE.Mesh(new THREE.SphereGeometry(r, 18, 14), new THREE.MeshStandardMaterial({ color: c }));
}
function limb(color: number, len: number): THREE.Group {
  const p = new THREE.Group();
  const m = cyl(0.065, 0.055, len, color);
  m.position.y = -len / 2;
  p.add(m);
  return p;
}

// smooth rounded human — sphere head, tapered cylinder body/limbs (not blocky)
export function effortLvl(e: string | undefined): number {
  const L = ({ low: 0, medium: 1, high: 2, xhigh: 3, max: 4 } as Record<string, number>)[e as string];
  return L == null ? 1 : L;
}

export function avatarSVG(a: (Partial<Agent> & { _idx?: number }) | undefined, size?: number): string {
  const idx = a && a._idx != null ? a._idx : Math.max(0, state.agents.indexOf(a as Agent));
  const PALHEX = ["#3b6fe0", "#1e7b4f", "#9a6200", "#7a3fb0", "#1f8a9b"];
  const eff = a?.effort || "medium";
  const lvl = effortLvl(eff);
  const hair = eff === "max" ? "#f3d33a" : "#1c140c";
  const shirt = PALHEX[idx % 5];
  const sh = 4 + lvl * 5;
  const W = size || 38,
    H = Math.round((W * 48) / 40);
  const spikes = [8, 13, 20, 27, 32]
    .map((x, i) => {
      const h = sh * (i === 2 ? 1.25 : i === 0 || i === 4 ? 0.7 : 1);
      return `<polygon points="${x - 3},12 ${x + 3},12 ${x},${(12 - h).toFixed(1)}" fill="${hair}"/>`;
    })
    .join("");
  return `<svg width="${W}" height="${H}" viewBox="0 0 40 48" style="flex:none"><rect x="9" y="34" width="22" height="12" rx="5" fill="${shirt}"/><circle cx="20" cy="20" r="11" fill="#e7b48a"/><path d="M9 18 a11 11 0 0 1 22 0 z" fill="${hair}"/>${spikes}<circle cx="16" cy="20" r="1.4" fill="#201810"/><circle cx="24" cy="20" r="1.4" fill="#201810"/></svg>`;
}

export function person(shirt: number, effort: string | undefined): THREE.Group {
  const skin = 0xe7b48a,
    pants = 0x394a63,
    shoe = 0x1b1f27;
  const lvl = effortLvl(effort),
    hairc = effort === "max" ? 0xf3d33a : 0x241a10; // more effort = longer hair; max = golden super-saiyan
  const g = new THREE.Group();
  const hip = cyl(0.2, 0.17, 0.24, pants);
  hip.position.y = 0.8;
  const torso = cyl(0.25, 0.19, 0.58, shirt);
  torso.position.y = 1.18;
  const neck = cyl(0.07, 0.07, 0.12, skin);
  neck.position.y = 1.5;
  const head = sph(0.2, skin);
  head.scale.set(1, 1.18, 1);
  head.position.y = 1.66;
  const hair = sph(0.215, hairc);
  hair.scale.set(1.03, 0.8, 1.06);
  hair.position.y = 1.74;
  const spikes = new THREE.Group();
  spikes.position.set(0, 1.82, 0);
  const slen = 0.14 + lvl * 0.17;
  [
    [0, 0, 0, 0, 0],
    [-0.13, -0.02, 0.02, 0, 0.5],
    [0.13, -0.02, 0.02, 0, -0.5],
    [-0.09, -0.02, -0.1, 0.5, 0.3],
    [0.09, -0.02, -0.1, 0.5, -0.3],
    [0, 0, -0.14, 0.75, 0],
    [0, 0, 0.12, -0.6, 0],
  ]
    .slice(0, 3 + lvl)
    .forEach((sp) => {
      const c = cone(0.085, slen, hairc);
      c.position.set(sp[0], sp[1] + slen * 0.35, sp[2]);
      c.rotation.x = sp[3];
      c.rotation.z = sp[4];
      spikes.add(c);
    });
  const eyeL = sph(0.028, 0x241812);
  eyeL.position.set(-0.07, 1.66, 0.17);
  const eyeR = sph(0.028, 0x241812);
  eyeR.position.set(0.07, 1.66, 0.17);
  const armL = limb(shirt, 0.52),
    armR = limb(shirt, 0.52);
  armL.position.set(-0.27, 1.4, 0);
  armR.position.set(0.27, 1.4, 0);
  const handL = sph(0.07, skin);
  handL.position.y = -0.52;
  armL.add(handL);
  const handR = sph(0.07, skin);
  handR.position.y = -0.52;
  armR.add(handR);
  const legL = limb(pants, 0.58),
    legR = limb(pants, 0.58);
  legL.position.set(-0.1, 0.8, 0);
  legR.position.set(0.1, 0.8, 0);
  const footL = sph(0.1, shoe);
  footL.scale.set(1, 0.6, 1.7);
  footL.position.set(0, -0.58, 0.05);
  legL.add(footL);
  const footR = sph(0.1, shoe);
  footR.scale.set(1, 0.6, 1.7);
  footR.position.set(0, -0.58, 0.05);
  legR.add(footR);
  g.add(hip, torso, neck, head, hair, spikes, eyeL, eyeR, armL, armR, legL, legR);
  g.userData.parts = { armL, armR, legL, legR } satisfies Limbs;
  g.userData.torso = torso;
  g.scale.setScalar(0.82);
  g.traverse((o) => {
    if (o instanceof THREE.Mesh) o.castShadow = true;
  });
  return g;
}

/** The "?" over whoever waits for the person's answer: a yellow disc, y its height as it bobs. */
export function askMark(y: number, size: number): THREE.Sprite {
  const c = document.createElement("canvas");
  c.width = 64;
  c.height = 64;
  const g = c.getContext("2d")!;
  g.fillStyle = "#f5c518";
  g.beginPath();
  g.arc(32, 32, 30, 0, Math.PI * 2);
  g.fill();
  g.fillStyle = "#13151a";
  g.font = "bold 46px Arial";
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.fillText("?", 32, 35);
  const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), transparent: true }));
  sp.scale.set(size, size, 1);
  sp.position.y = y;
  sp.userData.y = y;
  return sp;
}

/** Moves a "?" up and down by a little around its height, at time t in seconds. */
export function bob(m: THREE.Object3D, t: number): void {
  m.position.y = (m.userData.y as number) + Math.sin(t * 3) * 0.1;
}

/** Takes a "?" out of the scene, and out of list when it is in it. */
export function dropMark(m: THREE.Sprite, list: THREE.Object3D[]): void {
  m.parent?.remove(m);
  const k = list.indexOf(m);
  if (k >= 0) list.splice(k, 1);
  m.material.map?.dispose();
  m.material.dispose();
}

export function walk(g: THREE.Object3D, p: number, moving: boolean): void {
  const pt = g.userData.parts as Limbs | undefined;
  if (!pt) return;
  const s = moving ? Math.sin(p) * 0.7 : 0;
  pt.legL.rotation.x = s;
  pt.legR.rotation.x = -s;
  pt.armL.rotation.x = -s * 0.8;
  pt.armR.rotation.x = s * 0.8;
}
