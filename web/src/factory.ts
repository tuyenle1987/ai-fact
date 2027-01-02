/* ---------- 3D factory: one workflow's line, a station per step ---------- */
import * as THREE from "three";
import { askMark, bob, dropMark, person, walk } from "./people";
import type { Workflow } from "./types";
import { agentOf, wfAgentIds, wfSteps, whoName } from "./workflow";

/** A step a task waits at for the person, by its index in the line, and what a click on its "?" does. */
export interface StepAsk {
  step: number;
  open: () => void;
}

export interface FactoryApi {
  setStep: (i: number) => void;
  setSteps: (a: number[]) => void;
  meet: (on: boolean, who?: string, said?: string) => void;
  asking: (at: StepAsk[]) => void;
  stepCount: number;
  resetView: () => void;
  dispose: () => void; // the screen wraps it to stop its own timers too
}

export function factory3d(mount: HTMLElement, w: Workflow, onPick: (who: string) => void): FactoryApi {
  const steps = wfSteps(w).filter((s) => s.do);
  const n = Math.max(steps.length, 1);
  const dark = window.matchMedia && window.matchMedia("(prefers-color-scheme:dark)").matches;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(45, (mount.clientWidth || 800) / (mount.clientHeight || 480), 0.1, 1000);
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(mount.clientWidth || 800, mount.clientHeight || 480);
  mount.appendChild(renderer.domElement);
  scene.add(new THREE.AmbientLight(0xffffff, 0.8));
  const dl = new THREE.DirectionalLight(0xffffff, 0.75);
  dl.position.set(6, 14, 8);
  scene.add(dl);

  const SP = 4,
    span = (n - 1) * SP,
    cx = span / 2;
  const PAL = [0x3b6fe0, 0x1e7b4f, 0x9a6200, 0x7a3fb0, 0x1f8a9b];
  const agIds = wfAgentIds(w);
  const colorOf = (who: string): number => (who === "human" ? 0xe3a21a : PAL[Math.max(0, agIds.indexOf(who)) % PAL.length]);
  const clickable: THREE.Object3D[] = [];

  const belt = new THREE.Mesh(new THREE.BoxGeometry(span + SP, 0.4, 2.6), new THREE.MeshStandardMaterial({ color: dark ? 0x2a2f35 : 0xcfd4da }));
  belt.position.set(cx, -0.2, 0);
  scene.add(belt);
  for (let x = -0.5; x <= span + 0.5; x += 1) {
    const r = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.22, 2.6, 14), new THREE.MeshStandardMaterial({ color: dark ? 0x3a4048 : 0xaeb4bc }));
    r.rotation.x = Math.PI / 2;
    r.position.set(x, -0.05, 0);
    scene.add(r);
  }
  const gsz = Math.max(span + 10, 18);
  const grid = new THREE.GridHelper(gsz, Math.round(gsz), dark ? 0x3a4048 : 0xc3c9d0, dark ? 0x23272c : 0xe4e8ec);
  grid.position.set(cx, -0.42, 0);
  scene.add(grid);
  const parcels: THREE.Mesh[] = [];
  const pcount = Math.max(3, Math.ceil((span + SP) / 3));
  for (let i = 0; i < pcount; i++) {
    const box = new THREE.Mesh(new THREE.BoxGeometry(0.6, 0.6, 0.6), new THREE.MeshStandardMaterial({ color: 0xcf9a4a }));
    box.position.set((i / pcount) * (span + SP) - 0.6, 0.32, 0);
    scene.add(box);
    parcels.push(box);
  }

  function label(text: string, sub: string): THREE.Sprite {
    const c = document.createElement("canvas");
    c.width = 256;
    c.height = 96;
    const g = c.getContext("2d")!;
    g.fillStyle = dark ? "#1b1e21" : "#ffffff";
    g.fillRect(0, 0, 256, 96);
    g.strokeStyle = "#8886";
    g.strokeRect(0, 0, 256, 96);
    g.fillStyle = dark ? "#e7e9ec" : "#13151a";
    g.font = "bold 17px Arial";
    const words = (text || "").split(" ");
    let line = "",
      yy = 24,
      cut = false;
    for (const wd of words) {
      if (g.measureText(line + wd).width > 234 && line) {
        if (yy >= 64) {
          cut = true;
          break;
        }
        g.fillText(line, 10, yy);
        line = wd + " ";
        yy += 20;
      } else line += wd + " ";
    }
    if (cut) {
      while (line && g.measureText(line + "…").width > 234) line = line.slice(0, -1);
      line = line.trimEnd() + "…";
    }
    g.fillText(line, 10, yy); // 3 lines at most, then "…"
    g.fillStyle = "#8a93a0";
    g.font = "13px Arial";
    g.fillText(sub, 10, 88);
    const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), transparent: true }));
    sp.scale.set(3, 1.12, 1);
    return sp;
  }

  const stationX: number[] = [],
    staff: (THREE.Group | null)[] = [];
  steps.forEach((s, i) => {
    const x = i * SP;
    stationX.push(x);
    const human = s.who === "human",
      empty = !human && !agentOf(s.who); // empty: its agent is gone
    const post = new THREE.Mesh(
      new THREE.BoxGeometry(1.5, human ? 1.7 : 1.0, 1.5),
      new THREE.MeshStandardMaterial({ color: empty ? 0x9aa1ab : colorOf(s.who) }),
    );
    post.position.set(x, human ? 0.85 : 0.5, 0);
    post.userData.who = s.who;
    scene.add(post);
    clickable.push(post);
    const lab = label(i + 1 + ". " + s.do, whoName(s.who));
    lab.position.set(x, human ? 2.7 : 2.1, 0);
    scene.add(lab);
    if (human) {
      const cone = new THREE.Mesh(new THREE.ConeGeometry(0.45, 0.7, 4), new THREE.MeshStandardMaterial({ color: 0xe3a21a }));
      cone.position.set(x, 2.0, 0);
      scene.add(cone);
    }
    if (empty) {
      staff.push(null); // nobody stands at this station
      return;
    }
    const ag = person(colorOf(s.who), agentOf(s.who)?.effort);
    ag.position.set(x, 0, 1.9);
    scene.add(ag);
    staff.push(ag);
    ag.userData.who = s.who;
    const torso = ag.userData.torso as THREE.Object3D;
    torso.userData.who = s.who;
    clickable.push(torso); // click any agent on the line to ask it
  });

  // the square: once a run's agents are done, they meet here and say what the run taught them (one figure per agent)
  const crew: THREE.Group[] = [];
  staff.forEach((ag) => {
    if (ag && ag.userData.who !== "human" && !crew.some((c) => c.userData.who === ag.userData.who)) crew.push(ag);
  }); // agents only: people don't speak there
  staff.forEach((ag) => {
    if (ag) ag.userData.home = ag.position.clone();
  });
  const sqZ = 6.4,
    sqW = Math.max(6, Math.min(span + SP, crew.length * 1.7 + 3));
  const sq = new THREE.Mesh(new THREE.BoxGeometry(sqW, 0.08, 5), new THREE.MeshStandardMaterial({ color: dark ? 0x4b4536 : 0xe6dcc3 }));
  sq.position.set(cx, -0.38, sqZ);
  scene.add(sq);
  const sqLab = label("Team meeting", "when the agents are done");
  sqLab.position.set(cx, 1.1, sqZ + 2.9);
  scene.add(sqLab);
  crew.forEach((ag, k) => {
    const a = Math.PI / 2 + (2 * Math.PI * k) / crew.length,
      r = Math.min(sqW / 2 - 0.9, 0.8 + 0.45 * crew.length);
    ag.userData.seat = new THREE.Vector3(cx + r * Math.cos(a), 0, sqZ + 1.5 * Math.sin(a));
  });
  let meeting = false,
    bubble = null as THREE.Sprite | null, // set by meet(): `as` keeps TS from narrowing it to null in the loop
    bubbleKey = "";
  function meet(on: boolean, who?: string, said?: string): void {
    meeting = !!on;
    const k = meeting ? (who || "") + "|" + (said || "") : "";
    if (k === bubbleKey) return;
    bubbleKey = k;
    if (bubble) {
      scene.remove(bubble);
      bubble.material.map?.dispose();
      bubble.material.dispose();
      bubble = null;
    }
    const ag = meeting && who ? crew.find((c) => c.userData.who === who) : undefined;
    if (ag && who) {
      bubble = label(said || "…", whoName(who) + (said && said !== "…" ? " said" : " is talking"));
      bubble.userData.ag = ag;
      scene.add(bubble);
    }
  }

  const lp = w.loop || {};
  if (lp.from && lp.to) {
    const a = stationX[+lp.from - 1],
      b = stationX[+lp.to - 1];
    if (a != null && b != null) {
      const curve = new THREE.QuadraticBezierCurve3(new THREE.Vector3(b, 1.4, 1.6), new THREE.Vector3((a + b) / 2, 3.4, 2.8), new THREE.Vector3(a, 1.4, 1.6));
      scene.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(curve.getPoints(44)), new THREE.LineBasicMaterial({ color: 0x1e7b4f })));
    }
  }

  let active = new Set([0]); // the steps being worked on now: several when tasks run in parallel
  function setSteps(a: number[]): void {
    active = new Set(a.map((i) => Math.max(0, Math.min(n - 1, i))));
  }
  function setStep(i: number): void {
    setSteps([i]);
  }

  const marks: THREE.Sprite[] = [];
  /** A "?" over the figure at each step in at, or over the step when nobody stands there. A click on the figure or
   * the "?" calls that step's open. One "?" a step: the first task waiting there. */
  function asking(at: StepAsk[]): void {
    marks.splice(0).forEach((m) => dropMark(m, clickable));
    clickable.forEach((o) => delete o.userData.open);
    at.forEach(({ step, open }) => {
      if (step < 0 || step >= steps.length || marks.some((m) => m.userData.step === step)) return;
      const ag = staff[step],
        m = askMark(ag ? 3.6 : 3.3, 0.8);
      m.userData.step = step;
      m.userData.open = open;
      if (ag) {
        ag.add(m);
        (ag.userData.torso as THREE.Object3D).userData.open = open;
      } else {
        m.position.x = stationX[step];
        scene.add(m);
      }
      clickable.push(m);
      marks.push(m);
    });
  }

  let theta = -0.7,
    phi = 0.95,
    rad = Math.max(13, span * 0.85 + 9);
  function place(): void {
    camera.position.set(cx + rad * Math.sin(phi) * Math.cos(theta), rad * Math.cos(phi), rad * Math.sin(phi) * Math.sin(theta));
    camera.lookAt(cx, 0.8, 0);
  }
  place();
  const el = renderer.domElement;
  el.style.cursor = "grab";
  el.style.touchAction = "none";
  let drag = false,
    moved = 0,
    px = 0,
    py = 0;
  el.addEventListener("pointerdown", (e) => {
    drag = true;
    moved = 0;
    px = e.clientX;
    py = e.clientY;
    el.setPointerCapture(e.pointerId);
  });
  el.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - px,
      dy = e.clientY - py;
    moved += Math.abs(dx) + Math.abs(dy);
    theta -= dx * 0.01;
    phi = Math.max(0.3, Math.min(1.45, phi - dy * 0.01));
    px = e.clientX;
    py = e.clientY;
    place();
  });
  el.addEventListener("pointerup", (e) => {
    drag = false;
    if (moved < 6) {
      const rect = el.getBoundingClientRect();
      const mouse = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
      const ray = new THREE.Raycaster();
      ray.setFromCamera(mouse, camera);
      const hit = ray.intersectObjects(clickable)[0];
      if (hit?.object.userData.open) (hit.object.userData.open as () => void)();
      else if (hit && hit.object.userData.who) onPick(hit.object.userData.who as string);
    }
  });
  el.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      rad = Math.max(6, Math.min(70, rad + Math.sign(e.deltaY) * 2));
      place();
    },
    { passive: false },
  );

  let raf = 0,
    alive = true;
  (function loop(): void {
    if (!alive) return;
    const t = Date.now() * 0.012;
    staff.forEach((ag, k) => {
      if (!ag) return;
      const seat = meeting ? (ag.userData.seat as THREE.Vector3 | undefined) : undefined,
        to = seat || (ag.userData.home as THREE.Vector3);
      ag.visible = !meeting || !!seat; // an agent with two steps is one person in the square
      const dx = to.x - ag.position.x,
        dz = to.z - ag.position.z,
        d = Math.hypot(dx, dz);
      if (d > 0.05) {
        const st = Math.min(d, 0.12);
        ag.position.x += (dx / d) * st;
        ag.position.z += (dz / d) * st;
        ag.rotation.y = Math.atan2(dx, dz);
        walk(ag, t, true);
      } else {
        ag.rotation.y = seat ? Math.atan2(cx - ag.position.x, sqZ - ag.position.z) : 0;
        walk(ag, t, !meeting && active.has(k)); // the active steps' agents "work", the rest stand
      }
    });
    if (bubble) {
      const p = (bubble.userData.ag as THREE.Object3D).position;
      bubble.position.set(p.x, 2.9, p.z);
    }
    marks.forEach((m) => bob(m, t / 12)); // t runs 12 to a second here
    parcels.forEach((b) => {
      b.position.x += 0.03;
      if (b.position.x > span + 1.2) b.position.x = -1.2;
      b.rotation.y += 0.02;
    });
    renderer.render(scene, camera);
    raf = requestAnimationFrame(loop);
  })();
  function onResize(): void {
    const W = mount.clientWidth || 800,
      H = mount.clientHeight || 480;
    camera.aspect = W / H;
    camera.updateProjectionMatrix();
    renderer.setSize(W, H);
  }
  window.addEventListener("resize", onResize);
  return {
    setStep,
    setSteps,
    meet,
    asking,
    stepCount: n,
    resetView() {
      theta = -0.7;
      phi = 0.95;
      rad = Math.max(13, span * 0.85 + 9);
      place();
    },
    dispose() {
      alive = false;
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
      renderer.dispose();
      if (el.parentNode) el.parentNode.removeChild(el);
    },
  };
}
