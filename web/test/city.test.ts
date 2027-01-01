import { readFileSync } from "node:fs";
import * as THREE from "three";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { paintCity } from "../src/screens/city";
import { app, norm, replaceState } from "../src/state";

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

/** A click on the screen that lands on this object: the ray goes from the camera through its middle. */
function clickOn(target: THREE.Object3D): void {
  scene?.updateMatrixWorld(true);
  const at = new THREE.Box3().setFromObject(target).getCenter(new THREE.Vector3());
  vi.spyOn(THREE.Raycaster.prototype, "setFromCamera").mockImplementation(function (this: THREE.Raycaster, _xy, cam) {
    this.ray.origin.copy(cam.position);
    this.ray.direction.copy(at).sub(cam.position).normalize();
  });
  const canvas = document.querySelector("#city-stage canvas") as HTMLCanvasElement;
  canvas.dispatchEvent(new MouseEvent("pointerdown", { clientX: 5, clientY: 5 }));
  canvas.dispatchEvent(new MouseEvent("pointerup", { clientX: 5, clientY: 5 }));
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
    expect(document.getElementById("city-form")?.style.display).toBe("flex");
    expect(document.getElementById("city-form-card")?.textContent).toContain("🧭 Advisor");
    expect(document.getElementById("city-menu")?.style.display).toBe("none");
  });

  it("a click on the Main Hall still opens the Main Hall", () => {
    clickOn(find("mainhall"));
    expect(document.getElementById("city-menu")?.style.display).toBe("flex");
    expect(document.getElementById("city-form")?.style.display).not.toBe("flex");
  });
});
