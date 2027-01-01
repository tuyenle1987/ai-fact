import { readFileSync } from "node:fs";
import * as THREE from "three";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { paintCity } from "../src/screens/city";
import { app, norm, replaceState, state } from "../src/state";
import { ui } from "../src/ui";

// jsdom has no WebGL: the real city, drawn by a renderer that draws nothing
vi.mock("three", async (real) => ({
  ...(await real<typeof import("three")>()),
  WebGLRenderer: class {
    domElement = document.createElement("canvas");
    shadowMap = {};
    setPixelRatio(): void {}
    setSize(): void {}
    render(): void {}
    dispose(): void {}
  },
}));

const SHELL = readFileSync("index.html", "utf8").match(/<body>([\s\S]*)<script/)?.[1] ?? "";
let scene: THREE.Scene | undefined;
const texts = new Map<HTMLCanvasElement, string>(); // what each label canvas says

beforeEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = SHELL;
  app.server = false; // the panel opens and says it needs the server: no fetch
  replaceState(
    norm({
      playbooks: [],
      agents: [{ id: "a1", name: "dev" }],
      workflows: [{ id: "f1", name: "Fix It", steps: [{ who: "a1", do: "fix" }] }],
      tasks: [],
      skills: [],
      scripts: "",
      connectors: [],
    }),
  );
  vi.stubGlobal("requestAnimationFrame", () => 0);
  texts.clear();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (this: HTMLCanvasElement) {
    return { fillRect() {}, fillText: (t: string) => texts.set(this, t) } as never;
  });
  HTMLElement.prototype.setPointerCapture = () => {};
  scene = undefined;
  const made = vi.spyOn(THREE, "Scene"); // the city's one scene, to find what it put in it
  paintCity();
  scene = made.mock.instances[0];
});

/** The pointer is over this object from now on: every ray goes from the camera through its middle. */
function aimAt(target: THREE.Object3D): void {
  scene?.updateMatrixWorld(true);
  const at = new THREE.Box3().setFromObject(target).getCenter(new THREE.Vector3());
  vi.spyOn(THREE.Raycaster.prototype, "setFromCamera").mockImplementation(function (this: THREE.Raycaster, _xy, cam) {
    this.ray.origin.copy(cam.position);
    this.ray.direction.copy(at).sub(cam.position).normalize();
  });
}

const canvas = () => document.querySelector("#city-stage canvas") as HTMLCanvasElement;

/** A click on the screen that lands on this object. */
function clickOn(target: THREE.Object3D): void {
  aimAt(target);
  canvas().dispatchEvent(new MouseEvent("pointerdown", { clientX: 5, clientY: 5 }));
  canvas().dispatchEvent(new MouseEvent("pointerup", { clientX: 5, clientY: 5 }));
}

/** A press on one object, a drag, and a release over another. */
function drag(from: THREE.Object3D, to: THREE.Object3D): void {
  aimAt(from);
  canvas().dispatchEvent(new MouseEvent("pointerdown", { clientX: 5, clientY: 5 }));
  aimAt(to);
  canvas().dispatchEvent(new MouseEvent("pointermove", { clientX: 60, clientY: 60 }));
  canvas().dispatchEvent(new MouseEvent("pointerup", { clientX: 60, clientY: 60 }));
}

const find = (flag: string): THREE.Object3D => scene?.children.find((o) => o.userData[flag]) as THREE.Object3D;

describe("the advisor in the city", () => {
  it("stands next to the Main Hall, in its own shirt, with its label", () => {
    const advisor = find("advisor"),
      hall = find("mainhall");
    expect(advisor).toBeInstanceOf(THREE.Group);
    expect(advisor.position.distanceTo(hall.position)).toBeLessThan(4.5);
    const shirts = new Set<number>();
    advisor.traverse((o) => {
      if (o instanceof THREE.Mesh) shirts.add((o.material as THREE.MeshStandardMaterial).color.getHex());
    });
    expect(shirts.has(0xd6452f)).toBe(true);
    const tag = scene?.children.find(
      (o) => o instanceof THREE.Sprite && texts.get(o.material.map?.image as HTMLCanvasElement) === "🧭 Advisor",
    );
    expect(tag).toBeDefined();
    expect(tag?.position.x).toBeCloseTo(advisor.position.x);
    expect(tag?.position.z).toBeCloseTo(advisor.position.z);
    expect(tag?.position.y).toBeGreaterThan(new THREE.Box3().setFromObject(advisor).max.y); // over its head
  });

  it("a click on any part of it opens the advisor", () => {
    const part = find("advisor").children.find((o) => o instanceof THREE.Mesh) as THREE.Mesh;
    expect(part.userData.advisor).toBeUndefined(); // the flag is on the figure, not the part the ray hits
    clickOn(part);
    expect(document.getElementById("chat")?.style.display).toBe("flex");
    expect((document.getElementById("chat-who") as HTMLSelectElement).value).toBe("advisor");
    expect(document.getElementById("city-menu")?.style.display).toBe("none");
  });

  it("a click on the Main Hall still opens the Main Hall", () => {
    clickOn(find("mainhall"));
    expect(document.getElementById("city-menu")?.style.display).toBe("flex");
    expect(document.getElementById("city-form")?.style.display).not.toBe("flex");
    expect(document.getElementById("chat")).toBeNull();
  });
});

describe("agents in the city", () => {
  let frame: FrameRequestCallback | undefined;
  const lastScene = (): THREE.Scene => vi.mocked(THREE.Scene).mock.instances.at(-1) as THREE.Scene;
  const agent = (id: string) => scene?.children.find((o) => o.userData.agent === id) as THREE.Object3D;
  const near = (o: THREE.Object3D, b: THREE.Object3D) => Math.hypot(o.position.x - b.position.x, o.position.z - b.position.z);
  /** Where each agent is now and one and a half seconds later. */
  function twoFrames(id: string): [THREE.Vector3, THREE.Vector3] {
    const at = agent(id).position.clone();
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 1500);
    frame?.(0);
    return [at, agent(id).position.clone()];
  }

  beforeEach(() => {
    replaceState(
      norm({
        playbooks: [],
        agents: [
          { id: "a1", name: "dev" },
          { id: "a2", name: "helper" },
        ],
        workflows: [
          {
            id: "f1",
            name: "Fix It",
            steps: [
              { who: "a1", do: "fix" },
              { who: "human", do: "approve" },
            ],
          },
        ],
        tasks: [],
        skills: [],
        scripts: "",
        connectors: [],
      }),
    );
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("offline"))));
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      frame = cb;
      return 1;
    });
    ui.paint = paintCity; // what the page does after a save
    vi.spyOn(THREE, "Scene");
    paintCity();
    scene = lastScene();
  });

  it("an agent that runs a step stands at its building; one that runs none walks about", () => {
    expect(scene?.children.filter((o) => o.userData.agent)).toHaveLength(2); // one figure each, no made-up walkers
    expect(near(agent("a1"), find("wf"))).toBeLessThan(3);
    const [devBefore, devAfter] = twoFrames("a1");
    expect(devAfter.equals(devBefore)).toBe(true);
    const [helperBefore, helperAfter] = twoFrames("a2");
    expect(helperAfter.equals(helperBefore)).toBe(false);
  });

  it("a click on an agent opens the chat box to it", () => {
    clickOn(agent("a1"));
    expect(document.getElementById("chat")?.style.display).toBe("flex");
    expect((document.getElementById("chat-who") as HTMLSelectElement).value).toBe("dev");
  });

  it("a free agent dropped on a building is offered a step there; picking one puts it to work there", () => {
    drag(agent("a2"), find("wf"));
    expect(document.getElementById("city-form")?.style.display).toBe("flex");
    expect(document.getElementById("city-form-card")?.textContent).toContain("Assign helper to Fix It");
    const picks = [...document.querySelectorAll<HTMLElement>(".as-step")];
    expect(picks.map((b) => b.textContent)).toEqual(["1. fix · dev", "2. approve · human"]);
    picks[0].click();
    expect(state.workflows[0].steps).toEqual([
      { who: "a2", do: "fix" },
      { who: "human", do: "approve" },
    ]);
    expect(document.getElementById("city-form")?.style.display).toBe("none");
    scene = lastScene(); // the city, drawn again
    expect(near(agent("a2"), find("wf"))).toBeLessThan(3);
    const [before, after] = twoFrames("a1"); // dev runs no step now: it walks about
    expect(after.equals(before)).toBe(false);
  });

  it("a new step can be added for it instead", () => {
    drag(agent("a2"), find("wf"));
    (document.getElementById("as-add") as HTMLElement).click(); // nothing typed: nothing added
    expect(state.workflows[0].steps).toHaveLength(2);
    (document.getElementById("as-do") as HTMLInputElement).value = "  write the tests ";
    (document.getElementById("as-add") as HTMLElement).click();
    expect(state.workflows[0].steps).toEqual([
      { who: "a1", do: "fix" },
      { who: "human", do: "approve" },
      { who: "a2", do: "write the tests" },
    ]);
  });

  it("a free agent dropped on a building that takes no step there walks on where it was", () => {
    vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    frame?.(0);
    const was = agent("a2").position.clone();
    drag(agent("a2"), find("wf"));
    (document.getElementById("cf-cancel") as HTMLElement).click();
    frame?.(0);
    expect(agent("a2").position.equals(was)).toBe(true);
    expect(state.workflows[0].steps).toEqual([
      { who: "a1", do: "fix" },
      { who: "human", do: "approve" },
    ]);
  });

  it("a drag that ends off every building leaves it walking about, and offers nothing", () => {
    drag(agent("a2"), find("mainhall"));
    expect(document.getElementById("city-form")?.style.display).not.toBe("flex");
    expect(agent("a2").position.y).toBe(0); // put down
    expect(state.workflows[0].steps).toEqual([
      { who: "a1", do: "fix" },
      { who: "human", do: "approve" },
    ]);
  });

  it("an agent at a building is not picked up: dragging from it turns the camera", () => {
    const at = agent("a1").position.clone();
    drag(agent("a1"), find("mainhall"));
    expect(agent("a1").position.equals(at)).toBe(true);
    expect(document.getElementById("city-form")?.style.display).not.toBe("flex");
  });
});
