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

// The advisor opens by itself on a first visit. A test that needs the city clear says it has said All set already.
async function advisorSeen(page: Page): Promise<void> {
  await page.addInitScript(() => localStorage.setItem("ai-fact-advisor", "all-set"));
}

async function mainHall(page: Page, open: string): Promise<void> {
  await page.click("#city-menu-btn");
  await page.click(`.mh-go[data-go="${open}"]`);
}

// Where the city's starting camera draws a point on the canvas at box, for the 5 starter workflows (3 columns x 2
// rows, 7 apart). It repeats city.ts's orbit (theta -0.8, phi 0.82, rad = max(gsz * 0.75, 22)): change both together.
async function onCityScreen(page: Page, p: Vector3): Promise<{ x: number; y: number }> {
  const box = await page.locator("#city-stage canvas").boundingBox();
  if (!box) throw new Error("no city canvas");
  const { x, y, width: w, height: h } = box;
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
  return { x: x + ((v.x + 1) / 2) * w, y: y + ((1 - v.y) / 2) * h };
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
  await advisorSeen(page);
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

test("Playbooks opens on the library: a playbook installed here is found at once by what it is for, and a click shows it", async ({
  page,
}) => {
  await advisorSeen(page);
  await page.goto("/");
  await mainHall(page, "skills");
  await page.click("#sk-new");
  await page.fill("#sk-name", "Rotate signing keys");
  await page.fill("#sk-desc", "when a signing key is old or leaked");
  await page.fill("#sk-body", "1. Make the new key <b>first</b>.");
  await page.click("#sk-install");
  await expect(page.locator("#sk-out")).toContainText("installed to ~/.claude/skills/rotate-signing-keys/SKILL.md");

  await page.click("#pop-back");
  await page.fill("#pb-find", "leaked key");
  const row = page.locator('.pb-lib-row[data-slug="rotate-signing-keys"]');
  await expect(row).toContainText("when a signing key is old or leaked");
  await row.click();
  await expect(page.locator("#pb-lib pre")).toContainText("1. Make the new key <b>first</b>.");
});

test("clicking a building opens its line; Play walks the steps and live mode reads the server", async ({ page }) => {
  await advisorSeen(page);
  await page.goto("/");
  await expect(page.locator("#city-stage canvas")).toHaveCount(1);
  // the 3rd starter workflow (3 steps): city.ts puts it at x 14, z 0, 1.6 + 0.5 a step tall
  const at = await onCityScreen(page, new Vector3(14, (1.6 + 3 * 0.5) / 2, 0));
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

test("a first visit opens the advisor by itself: it checks Claude Code and the sign-in, says All set, and chats", async ({ page }) => {
  await page.goto("/");
  const steps = page.locator("#chat-top");
  await expect(page.locator("#chat-who")).toHaveValue("advisor"); // the one chat box, open to the advisor
  await expect(steps).toContainText("All set. Ask me anything, or start the setup guide.");
  await expect(steps).toHaveText(/^Checking this computer…\s*✓ Claude Code 2\.1\.0\s*✓ Signed in to Claude\s*All set\./); // the fake claude
  await page.click("#adv-guide");
  await expect(page.locator("#chat-msgs")).toContainText("fake reply (session "); // a Claude Code session of its own
  await expect(page.locator("#chat-send")).toBeEnabled();

  // once it has said All set, it stays closed; a click on the figure opens it, with the chat so far
  const checked = page.waitForResponse((r) => r.url().endsWith("/api/advisor"));
  await page.reload();
  await checked;
  await page.waitForTimeout(300); // what it does with that answer
  await expect(page.locator("#chat")).toBeHidden();
  const at = await onCityScreen(page, new Vector3(7 + 2.6, 0.97, -7 + 2.2)); // its shirt: city.ts and people.ts
  await page.mouse.click(at.x, at.y);
  await expect(page.locator("#chat-msgs")).toContainText("Guide me through setting up ai-fact, one step at a time.");
  await expect(page.locator("#adv-guide")).toBeHidden();

  // Clear, clicked twice: the browser's DELETE carries this page's Origin, so the server clears the chat
  await page.click("#chat-clear");
  await expect(page.locator("#chat-clear")).toHaveText("Clear? Click again");
  await page.click("#chat-clear");
  await expect(page.locator("#chat-msgs")).toBeEmpty();
  await expect(page.locator("#adv-guide")).toBeVisible();
});

// tests/linux/page_errors.js: the page's errors as the Linux install check records them (tests/linux/browser.py). Each
// error the Mac check's listeners catch, as the ones at the top of this file do, it must record too.
const linuxErrors = readFileSync(new URL("../../tests/linux/page_errors.js", import.meta.url), "utf8"); // a function body
const capture = (page: Page) => page.evaluate<string[]>(`(function () {\n${linuxErrors}\n})()`); // run as Marionette runs it

test("the Linux check's capture records each error the Mac check catches, and failed requests from before it", async ({ page }) => {
  let answer: (value: void) => void = () => {};
  const held = new Promise<void>((done) => {
    answer = done;
  });
  await page.route("**/api/limits", (r) => r.fulfill({ status: 500, body: "{}" })); // the page asks it as it loads
  await page.route("**/api/e2e-500", (r) => r.fulfill({ status: 500, body: "{}" }));
  await page.route("**/api/e2e-held", async (r) => {
    await held;
    await r.fulfill({ status: 500, body: "{}" });
  });
  await advisorSeen(page);
  await page.goto("/");
  await expect(page.locator("#city-hud")).toContainText("5 buildings"); // loaded, so /api/limits has answered
  await page.evaluate(() => void fetch("/api/e2e-held")); // asked before the capture runs, answered after
  await capture(page);
  await capture(page); // a second run installs nothing more
  answer();
  await page.evaluate(() => {
    void fetch("/api/e2e-500");
    const img = document.createElement("img");
    img.src = "/e2e-missing.png"; // the server answers 404
    document.body.append(img);
    new Image().src = "/e2e-detached.png"; // in no document: its error event never reaches window
    setTimeout(() => {
      throw new Error("e2e-thrown");
    });
    void Promise.reject(new Error("e2e-rejected"));
    console.error("e2e-console", 7);
  });
  const marks = [
    "/api/limits",
    "e2e-held",
    "e2e-500",
    "e2e-missing.png",
    "e2e-detached.png",
    "e2e-thrown",
    "e2e-rejected",
    "e2e-console",
  ];
  const unseen = (got: string[], of = marks) => of.filter((m) => !got.some((g) => g.includes(m)));
  await expect.poll(() => unseen(errors)).toEqual([]); // each fails the Mac check
  // a request's status in resource timing, responseStatus: Chrome 109 and Firefox 129 on. Without it, 3 go unseen
  const timed = await page.evaluate(() => "responseStatus" in PerformanceResourceTiming.prototype);
  const recorded = timed ? marks : marks.filter((m) => !["/api/limits", "e2e-held", "e2e-detached.png"].includes(m));
  await expect.poll(async () => unseen(await capture(page), recorded)).toEqual([]);
  const once = [
    "fetch GET /api/e2e-500 answered 500",
    "img /e2e-missing.png failed to load",
    "error: Uncaught Error: e2e-thrown",
    "unhandled rejection: Error: e2e-rejected",
    "console.error: e2e-console 7",
  ];
  if (timed) once.push("fetch /api/limits answered 500", "fetch /api/e2e-held answered 500", "img /e2e-detached.png answered 404");
  expect((await capture(page)).sort()).toEqual(once.sort());
  // step d's test of the capture (PROBE in browser.py, the text Firefox runs): it finds its two entries, and drops only them
  const probe = /^PROBE = """\n([\s\S]*?)^"""/m.exec(readFileSync(new URL("../../tests/linux/browser.py", import.meta.url), "utf8"));
  if (!probe) throw new Error("no PROBE in tests/linux/browser.py");
  const args = JSON.stringify(["/api/e2e-probe", "e2e-probe's console.error"]); // a path the server has no route for: 404
  expect(await page.evaluate(`(function () {\n${probe[1]}\n}).apply(null, ${args})`)).toEqual({ got: [true, true], timed });
  expect((await capture(page)).sort()).toEqual(once.sort());
  errors = errors.filter((e) => ![...marks, "e2e-probe"].some((m) => e.includes(m))); // this test's own: any other still fails it
});

test("the Linux check's capture skips a 404 for /favicon.ico, as the Mac check does", async ({ page }) => {
  await advisorSeen(page);
  await page.goto("/"); // no page.route: under it, a request for /favicon.ico is in resource timing with status 0, or not at all
  await expect(page.locator("#city-hud")).toContainText("5 buildings");
  await page.evaluate(() => void (new Image().src = "/favicon.ico")); // as the browser asks for the page's icon itself
  // answered 404, in resource timing, where the capture reads it
  const statuses = (name: string) => performance.getEntriesByName(name).map((e) => (e as PerformanceResourceTiming).responseStatus);
  await expect.poll(() => page.evaluate(statuses, new URL("/favicon.ico", page.url()).href)).toContain(404);
  expect(await capture(page)).toEqual([]);
});
