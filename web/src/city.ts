/* ---------- SimCity-style city view ---------- */
import * as THREE from "three";
import { BELT, GAP, links, ride, ridden, route } from "./lines";
import { askMark, bob, box, cone, dropMark, person, walk } from "./people";
import { state } from "./state";
import { agentOf, wfAgentIds, wfSteps } from "./workflow";

/** A task that waits for the person: its building, the agent that stopped it (none for a person's step), and what a
 * click on its "?" does. */
export interface CityAsk {
  wf: string;
  agent?: string;
  open: () => void;
}

export interface CityApi {
  asking(at: CityAsk[]): void;
  resetView(): void;
  dispose(): void;
}

interface Mover {
  wk: THREE.Group;
  bx: number;
  bz: number;
  ph: number;
}

export function city3d(
  mount: HTMLElement,
  onEnter: (wfId: string) => void,
  onMainHall: () => void,
  onAdvisor: () => void,
  onAgent: (agentId: string) => void,
  onAssign: (agentId: string, wfId: string) => void,
): CityApi {
  const wfs = state.workflows;
  const dark = window.matchMedia && window.matchMedia("(prefers-color-scheme:dark)").matches;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(50, (mount.clientWidth || 800) / (mount.clientHeight || 480), 0.1, 2000);
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(mount.clientWidth || 800, mount.clientHeight || 480);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  mount.appendChild(renderer.domElement);
  scene.add(new THREE.HemisphereLight(0xbfe3ff, 0x4a6b3a, dark ? 0.5 : 0.95));
  scene.add(new THREE.AmbientLight(0xffffff, dark ? 0.2 : 0.3));
  const dl = new THREE.DirectionalLight(0xffffff, 0.9);
  dl.position.set(14, 26, 12);
  dl.castShadow = true;
  dl.shadow.mapSize.set(1024, 1024);
  const sc = dl.shadow.camera;
  sc.left = -45;
  sc.right = 45;
  sc.top = 45;
  sc.bottom = -45;
  sc.near = 1;
  sc.far = 110;
  scene.add(dl);

  const cols = Math.max(1, Math.ceil(Math.sqrt(wfs.length || 1))),
    rows = Math.ceil((wfs.length || 1) / cols);
  const cx = ((cols - 1) * GAP) / 2,
    cz = ((rows - 1) * GAP) / 2,
    gsz = Math.max(cols, rows) * GAP + 16;
  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(gsz, gsz),
    new THREE.MeshStandardMaterial({ color: dark ? 0x1c2a20 : 0x9ed184 }),
  );
  ground.rotation.x = -Math.PI / 2;
  ground.position.set(cx, 0, cz);
  ground.receiveShadow = true;
  scene.add(ground);
  scene.fog = new THREE.Fog(dark ? 0x10151c : 0xcfe6ff, Math.max(gsz * 0.9, 40), Math.max(gsz * 2.2, 110));
  const grid = new THREE.GridHelper(gsz, Math.round(gsz / 2), dark ? 0x2a3a2e : 0x84ba6f, dark ? 0x24302a : 0x8fc47c);
  grid.position.set(cx, 0.02, cz);
  scene.add(grid);

  const PAL = [0x3b6fe0, 0x1e7b4f, 0x9a6200, 0x7a3fb0, 0x1f8a9b];
  const clickable: THREE.Object3D[] = [],
    movers: Mover[] = [],
    free: Mover[] = [], // the agents that run no step: they walk about and can be dragged
    standing: THREE.Group[] = [],
    tops = new Map<string, THREE.Vector3>();
  const shirt = (id: string | undefined): number => PAL[Math.max(0, state.agents.findIndex((a) => a.id === id)) % PAL.length];
  function label(text: string): THREE.Sprite {
    const c = document.createElement("canvas");
    c.width = 256;
    c.height = 64;
    const g = c.getContext("2d")!;
    g.fillStyle = "#000a";
    g.fillRect(0, 0, 256, 64);
    g.fillStyle = "#fff";
    g.font = "bold 22px Arial";
    g.textAlign = "center";
    g.fillText((text || "").slice(0, 22), 128, 40);
    const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(c), transparent: true }));
    sp.scale.set(4, 1, 1);
    return sp;
  }

  wfs.forEach((w, i) => {
    const x = (i % cols) * GAP,
      z = Math.floor(i / cols) * GAP;
    const steps = wfSteps(w).filter((s) => s.do).length,
      h = 1.6 + steps * 0.5;
    const col = shirt(wfAgentIds(w)[0]);
    const b = new THREE.Mesh(new THREE.BoxGeometry(3, h, 3), new THREE.MeshStandardMaterial({ color: col }));
    b.position.set(x, h / 2, z);
    b.userData.wf = w.id;
    b.castShadow = true;
    b.receiveShadow = true;
    scene.add(b);
    clickable.push(b);
    const roof = new THREE.Mesh(
      new THREE.BoxGeometry(3.3, 0.3, 3.3),
      new THREE.MeshStandardMaterial({ color: dark ? 0x11151a : 0x343a42 }),
    );
    roof.position.set(x, h + 0.15, z);
    roof.userData.wf = w.id;
    roof.castShadow = true;
    scene.add(roof);
    clickable.push(roof);
    const wrows = Math.max(1, Math.round(h / 1.1));
    for (let ry = 0; ry < wrows; ry++)
      for (let rx = -1; rx <= 1; rx++) {
        const win = new THREE.Mesh(
          new THREE.BoxGeometry(0.5, 0.6, 0.08),
          new THREE.MeshStandardMaterial({ color: 0x10141a, emissive: 0xffd36b, emissiveIntensity: 0.6 }),
        );
        win.position.set(x + rx * 0.9, 0.85 + ry * 1.1, z + 1.52);
        scene.add(win);
      }
    const lab = label(w.name || "workflow");
    lab.position.set(x, h + 1.2, z);
    scene.add(lab);
    tops.set(w.id, new THREE.Vector3(x, h + 2.8, z)); // a "?" over the building goes here, clear of its name
    // its agents stand in a row on the side the camera starts on: an agent works where it runs a step
    const crew = wfAgentIds(w);
    crew.forEach((id, k) => {
      const ag = person(shirt(id), agentOf(id)?.effort);
      ag.position.set(x + (k - (crew.length - 1) / 2) * 0.8, 0, z - 2.3);
      ag.userData.agent = id;
      ag.userData.at = w.id;
      scene.add(ag);
      clickable.push(ag);
      standing.push(ag);
    });
  });

  const roadMat = new THREE.MeshStandardMaterial({ color: dark ? 0x2b2f34 : 0x717680 });
  for (let c = 0; c <= cols; c++) {
    const rd = new THREE.Mesh(new THREE.PlaneGeometry(1.8, gsz), roadMat);
    rd.rotation.x = -Math.PI / 2;
    rd.position.set(c * GAP - GAP / 2, 0.03, cz);
    scene.add(rd);
  }
  for (let r = 0; r <= rows; r++) {
    const rd = new THREE.Mesh(new THREE.PlaneGeometry(gsz, 1.8), roadMat);
    rd.rotation.x = -Math.PI / 2;
    rd.position.set(cx, 0.03, r * GAP - GAP / 2);
    scene.add(rd);
  }
  // a line between each two connected factories (lines.ts): a low belt along the roads, and a scooter riding it
  const beltMat = new THREE.MeshStandardMaterial({ color: dark ? 0x2a2f35 : 0xcfd4da }),
    rollGeo = new THREE.CylinderGeometry(0.06, 0.06, BELT, 10),
    rollMat = new THREE.MeshStandardMaterial({ color: dark ? 0x3a4048 : 0xaeb4bc }),
    wheelGeo = new THREE.CylinderGeometry(0.07, 0.07, 0.05, 12),
    wheelMat = new THREE.MeshStandardMaterial({ color: 0x1b1f27 });
  const riders = links().map((l, k) => {
    const pts = route(l.a, l.b, cols, k);
    pts.slice(1).forEach((q, i) => {
      const p = pts[i],
        len = Math.abs(q.x - p.x) + Math.abs(q.z - p.z),
        alongX = p.z === q.z;
      // half the belt width longer at both ends, so the corners fill
      const belt = new THREE.Mesh(new THREE.BoxGeometry(alongX ? len + BELT : BELT, 0.16, alongX ? BELT : len + BELT), beltMat);
      belt.position.set((p.x + q.x) / 2, 0.08, (p.z + q.z) / 2);
      scene.add(belt);
      for (let u = 0.3; u <= len - 0.3; u += 0.6) {
        const r = new THREE.Mesh(rollGeo, rollMat);
        r.rotation.set(alongX ? Math.PI / 2 : 0, 0, alongX ? 0 : Math.PI / 2); // across the belt
        r.position.set(p.x + ((q.x - p.x) * u) / len, 0.15, p.z + ((q.z - p.z) * u) / len);
        scene.add(r);
      }
    });
    // the scooter faces +z: a deck on two wheels, the handlebar post at the front, the parcel on the deck behind it
    const sc = new THREE.Group(),
      deck = box(0.2, 0.05, 0.6, 0xf0501e),
      post = box(0.05, 0.5, 0.05, 0xf0501e),
      bar = box(0.32, 0.05, 0.05, 0xf0501e),
      parcel = box(0.24, 0.2, 0.24, 0xcf9a4a);
    deck.position.y = 0.16;
    post.position.set(0, 0.43, 0.25);
    bar.position.set(0, 0.68, 0.25);
    parcel.position.set(0, 0.285, -0.1);
    sc.add(deck, post, bar, parcel);
    for (const z of [-0.22, 0.22]) {
      const wh = new THREE.Mesh(wheelGeo, wheelMat);
      wh.rotation.z = Math.PI / 2;
      wh.position.set(0, 0.07, z);
      sc.add(wh);
    }
    scene.add(sc);
    return { sc, parcel, pts, both: l.both, k };
  });
  const sun = new THREE.Mesh(new THREE.SphereGeometry(1.4, 20, 16), new THREE.MeshBasicMaterial({ color: 0xffe08a }));
  scene.add(sun);
  const hall = box(3.4, 3.4, 3.4, 0xd9a441);
  hall.position.set(cx, 1.7, -GAP);
  hall.userData.mainhall = true;
  scene.add(hall);
  clickable.push(hall);
  const hallRoof = new THREE.Mesh(new THREE.ConeGeometry(2.7, 1.5, 4), new THREE.MeshStandardMaterial({ color: 0x8a5a1a }));
  hallRoof.rotation.y = Math.PI / 4;
  hallRoof.position.set(cx, 4.1, -GAP);
  hallRoof.userData.mainhall = true;
  scene.add(hallRoof);
  clickable.push(hallRoof);
  const hallLab = label("🏛 Main Hall");
  hallLab.position.set(cx, 5.3, -GAP);
  scene.add(hallLab);
  // the advisor stands still in front of the hall, to its left as the camera starts, so the hall's label stays clear
  const advisor = person(0xd6452f, undefined);
  advisor.position.set(cx + 2.6, 0, -GAP + 2.2);
  advisor.userData.advisor = true;
  scene.add(advisor);
  clickable.push(advisor);
  const advLab = label("🧭 Advisor");
  advLab.position.set(cx + 2.6, 2.75, -GAP + 2.2);
  scene.add(advLab);
  const busy = new Set(wfs.flatMap((w) => wfAgentIds(w)));
  state.agents
    .filter((a) => !busy.has(a.id))
    .forEach((a, j) => {
      const pe = person(shirt(a.id), a.effort);
      const bx = cx + (Math.random() * 2 - 1) * gsz * 0.3,
        bz = cz + (Math.random() * 2 - 1) * gsz * 0.3;
      pe.position.set(bx, 0, bz);
      pe.userData.agent = a.id;
      scene.add(pe);
      clickable.push(pe);
      const m = { wk: pe, bx, bz, ph: j * 2.1 };
      movers.push(m);
      free.push(m);
    });
  for (let j = 0; j < Math.max(5, cols * rows + 2); j++) {
    const tx = cx + (Math.random() * 2 - 1) * gsz * 0.44,
      tz = cz + (Math.random() * 2 - 1) * gsz * 0.44;
    const trunk = box(0.24, 0.9, 0.24, 0x6b4a2a);
    trunk.position.set(tx, 0.45, tz);
    trunk.castShadow = true;
    scene.add(trunk);
    const fol = cone(0.95, 1.7, 0x2f8f4a);
    fol.position.set(tx, 1.6, tz);
    fol.castShadow = true;
    scene.add(fol);
  }

  let theta = -0.8,
    phi = 0.82,
    rad = Math.max(gsz * 0.75, 22);
  function place(): void {
    camera.position.set(cx + rad * Math.sin(phi) * Math.cos(theta), rad * Math.cos(phi), cz + rad * Math.sin(phi) * Math.sin(theta));
    camera.lookAt(cx, 0.5, cz);
  }
  place();
  [advisor, ...standing].forEach((g) => (g.rotation.y = Math.atan2(camera.position.x - g.position.x, camera.position.z - g.position.z)));
  const el = renderer.domElement;
  el.style.cursor = "grab";
  el.style.touchAction = "none";
  const GROUND = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
  function rayAt(e: MouseEvent): THREE.Raycaster {
    const rect = el.getBoundingClientRect();
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1), camera);
    return ray;
  }
  /** The flagged thing the ray hits first among objs. Recursive: a figure is a group, so a ray hits one of its
   * parts, and the flag is on the group. */
  function flagged(ray: THREE.Raycaster, objs: THREE.Object3D[]): THREE.Object3D | null {
    let o: THREE.Object3D | null = ray.intersectObjects(objs, true)[0]?.object ?? null;
    while (o && !o.userData.open && !o.userData.advisor && !o.userData.mainhall && !o.userData.wf && !o.userData.agent) o = o.parent;
    return o;
  }

  const marks: THREE.Sprite[] = [];
  /** A "?" over the agent that stopped each task in at, where it stands in front of the task's building, or over the
   * building when no agent stands for it (a person's step). A click on that agent or the "?" calls its open. One "?"
   * an agent or building: the first task waiting there. */
  function asking(at: CityAsk[]): void {
    marks.splice(0).forEach((m) => dropMark(m, clickable));
    standing.forEach((g) => delete g.userData.open);
    at.forEach(({ wf, agent, open }) => {
      const ag = standing.find((g) => g.userData.at === wf && g.userData.agent === agent),
        top = tops.get(wf);
      if (ag) {
        if (ag.userData.open) return;
        const m = askMark(3.6, 1.2);
        ag.add(m);
        ag.userData.open = open;
        marks.push(m);
      } else if (top && !marks.some((m) => m.userData.over === wf)) {
        const m = askMark(top.y, 1.4);
        m.position.x = top.x;
        m.position.z = top.z;
        m.userData.over = wf;
        m.userData.open = open;
        scene.add(m);
        clickable.push(m);
        marks.push(m);
      }
    });
  }
  let drag = false,
    moved = 0,
    px = 0,
    py = 0,
    carried: Mover | null = null; // a free agent a press landed on: the drag moves it, not the camera
  el.addEventListener("pointerdown", (e) => {
    drag = true;
    moved = 0;
    px = e.clientX;
    py = e.clientY;
    const who = free.length ? flagged(rayAt(e), free.map((m) => m.wk)) : null;
    carried = free.find((m) => m.wk === who) ?? null;
    el.setPointerCapture(e.pointerId);
  });
  el.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - px,
      dy = e.clientY - py;
    moved += Math.abs(dx) + Math.abs(dy);
    px = e.clientX;
    py = e.clientY;
    if (carried) {
      const at = rayAt(e).ray.intersectPlane(GROUND, new THREE.Vector3());
      if (at) carried.wk.position.set(at.x, 0.6, at.z); // held up off the ground
      return;
    }
    theta -= dx * 0.01;
    phi = Math.max(0.25, Math.min(1.35, phi - dy * 0.01));
    place();
  });
  el.addEventListener("pointerup", (e) => {
    drag = false;
    const held = carried;
    carried = null;
    if (held && moved >= 6) {
      held.wk.position.y = 0;
      const b = flagged(rayAt(e), clickable.filter((o) => o.userData.wf));
      if (b) {
        onAssign(held.wk.userData.agent as string, b.userData.wf as string); // it walks where it was until it takes a step
        return;
      }
      held.bx = held.wk.position.x; // put down anywhere else, it walks about from there
      held.bz = held.wk.position.z;
      return;
    }
    if (moved >= 6) return;
    const o = flagged(rayAt(e), clickable);
    if (o?.userData.open) (o.userData.open as () => void)();
    else if (o?.userData.advisor) onAdvisor();
    else if (o?.userData.agent) onAgent(o.userData.agent as string);
    else if (o?.userData.mainhall) onMainHall();
    else if (o?.userData.wf) onEnter(o.userData.wf as string);
  });
  el.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      rad = Math.max(10, Math.min(90, rad + Math.sign(e.deltaY) * 3));
      place();
    },
    { passive: false },
  );

  let raf = 0,
    alive = true;
  (function loop(): void {
    if (!alive) return;
    const t = Date.now() * 0.001;
    movers.forEach((m) => {
      if (m === carried) return; // the drag places it
      const nx = m.bx + Math.cos(t + m.ph) * 1.1,
        nz = m.bz + Math.sin(t * 0.8 + m.ph) * 1.1;
      const vx = nx - m.wk.position.x,
        vz = nz - m.wk.position.z;
      m.wk.position.x = nx;
      m.wk.position.z = nz;
      if (vx || vz) m.wk.rotation.y = Math.atan2(vx, vz);
      walk(m.wk, t * 7 + m.ph, true);
    });
    riders.forEach((r) => {
      const at = ride(r.pts, ridden(r.pts, r.k, t), r.both);
      r.sc.position.set(at.x, 0.2, at.z); // on top of the belt
      r.sc.rotation.y = Math.atan2(at.dx, at.dz);
      r.parcel.visible = at.parcel;
    });
    marks.forEach((m) => bob(m, t));
    const dayT = (Math.sin(t * 0.07) + 1) / 2,
      ang = t * 0.07;
    dl.intensity = 0.35 + dayT * 0.6;
    sun.position.set(cx + Math.cos(ang) * gsz * 0.5, 5 + dayT * gsz * 0.45, cz + Math.sin(ang) * gsz * 0.5);
    dl.position.copy(sun.position);
    sun.material.color.setHex(dayT > 0.45 ? 0xffe08a : 0xff8c54);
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
    asking,
    resetView() {
      theta = -0.8;
      phi = 0.82;
      rad = Math.max(gsz * 0.75, 22);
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
