import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { PerspectiveCamera, Vector3 } from "three";

// The sandbox playwright.config.ts made and pointed the server at.
const sandbox = process.env.AI_FACT_E2E_SANDBOX as string;
const home = join(sandbox, "home"),
  data = join(sandbox, "data");
const config = (): { playbooks: { name: string }[] } =>
  JSON.parse(readFileSync(join(data, "config.json"), "utf8")) as { playbooks: { name: string }[] };

// any console error or uncaught exception fails the test it happens in. Not the browser's own favicon
// request: the page has no icon, and the server answers it 404 as the old one did.
let errors: string[] = [];
test.beforeEach(({ page }) => {
  errors = [];
  page.on("console", (m) => {
    if (m.type() === "error" && !m.location().url.endsWith("/favicon.ico")) errors.push(`${m.text()} (${m.location().url})`);
  });
  page.on("pageerror", (e) => errors.push(e.message));
});
test.afterEach(() => expect(errors).toEqual([]));

async function mainHall(page: Page, open: string): Promise<void> {
  await page.click("#city-menu-btn");
  await page.click(`.mh-go[data-go="${open}"]`);
}

// Where the city's starting camera draws a point, for the 5 starter workflows (3 columns x 2 rows, 7 apart).
// It repeats city.ts's orbit (theta -0.8, phi 0.82, rad = max(gsz * 0.75, 22)): change both together.
function onCityScreen(p: Vector3, w: number, h: number): { x: number; y: number } {
  const cx = 7,
    cz = 3.5,
    rad = Math.max((3 * 7 + 16) * 0.75, 22),
    theta = -0.8,
    phi = 0.82;
  const cam = new PerspectiveCamera(50, w / h, 0.1, 2000);
  cam.position.set(cx + rad * Math.sin(phi) * Math.cos(theta), rad * Math.cos(phi), cz + rad * Math.sin(phi) * Math.sin(theta));
  cam.lookAt(cx, 0.5, cz);
  cam.updateMatrixWorld();
  const v = p.clone().project(cam);
  return { x: ((v.x + 1) / 2) * w, y: ((1 - v.y) / 2) * h };
}

test("the city loads from ai-fact serve with the starter examples and the usage bars", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#city-hud")).toContainText("5 buildings · 5 agents · 6 watchers");
  await expect(page.locator("#city-stage canvas")).toHaveCount(1);
  await expect(page.locator("#city-hud .mana-bars")).toContainText("17% used"); // the fake claude's /usage
});

test("the built page opens from disk too, offline on the starter examples", async ({ page }) => {
  await page.goto(new URL("../../src/ai_fact/static/index.html", import.meta.url).href);
  await expect(page.locator("#city-hud")).toContainText("5 buildings · 5 agents · 6 watchers");
  await expect(page.locator("#city-stage canvas")).toHaveCount(1);
  errors = errors.filter((e) => !e.includes("file:///api/")); // no server to ask: its probe fails and the page goes offline
});

test("a new watcher saves to config.json, installs a plist pinned to this ai-fact, and runs with a live log", async ({ page }) => {
  await page.goto("/");
  await mainHall(page, "playbooks");
  await page.click("#pb-new");
  await page.fill("#f-name", "aifact e2e watch");
  await expect.poll(() => config().playbooks.map((p) => p.name)).toContain("aifact e2e watch");

  await page.click("#go-export");
  await page.click("#exp-install");
  await expect(page.locator("#toast")).toContainText("installed aifact-e2e-watch");
  const plist = readFileSync(join(home, "Library", "LaunchAgents", "com.local.aifact-e2e-watch.plist"), "utf8");
  expect(plist).toContain(`<string>AI_FACT_HOME=${data} `);
  expect(plist).toMatch(/\/ai-fact run aifact-e2e-watch<\/string>/);
  expect(readFileSync(join(home, ".claude", "skills", "aifact-e2e-watch", "SKILL.md"), "utf8")).toContain("name: aifact-e2e-watch");

  await page.click("#exp-run");
  await expect(page.locator("#exp-log .ll-st")).toHaveText("✓ done — aifact-e2e-watch", { timeout: 30_000 });
});

test("clicking a building opens its line; Play walks the steps and live mode reads the server", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#city-stage canvas")).toHaveCount(1);
  const { width, height } = page.viewportSize() ?? { width: 1280, height: 720 };
  // the 3rd starter workflow (3 steps): city.ts puts it at x 14, z 0, 1.6 + 0.5 a step tall
  const at = onCityScreen(new Vector3(14, (1.6 + 3 * 0.5) / 2, 0), width, height);
  await page.mouse.click(at.x, at.y);
  await expect(page.locator("#hud-name")).toHaveText("🏭 Support escalation triage");
  await expect(page.locator("#hud-meta")).toHaveText("1 agent · 1 human gate");
  await expect(page.locator("#fac-stage canvas")).toHaveCount(1);

  await page.click("#fac-play");
  await expect(page.locator("#fac-status")).toContainText("step 2/3 — investigator:");
  await page.check("#fac-live");
  await expect(page.locator("#fac-status")).toHaveText("● live — nothing running in this building");

  await page.click("#fac-back");
  await expect(page.locator("#city-hud")).toContainText("5 buildings");
});
