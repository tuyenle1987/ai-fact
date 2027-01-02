import { expect, test, type ConsoleMessage, type Page } from "@playwright/test";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { PerspectiveCamera, Vector3 } from "three";
import { counted } from "../fresh/errors";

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

// Where a building's starting camera draws a point on the canvas at box, for a line of n steps. It repeats
// factory.ts's orbit (theta -0.7, phi 0.95, rad = max(13, span * 0.85 + 9), steps 4 apart): change both together.
async function onBuildingScreen(page: Page, n: number, p: Vector3): Promise<{ x: number; y: number }> {
  const box = await page.locator("#fac-stage canvas").boundingBox();
  if (!box) throw new Error("no building canvas");
  const { x, y, width: w, height: h } = box;
  const span = (n - 1) * 4,
    cx = span / 2,
    rad = Math.max(13, span * 0.85 + 9),
    theta = -0.7,
    phi = 0.95;
  const cam = new PerspectiveCamera(45, w / h, 0.1, 1000);
  cam.position.set(cx + rad * Math.sin(phi) * Math.cos(theta), rad * Math.cos(phi), rad * Math.sin(phi) * Math.sin(theta));
  cam.lookAt(cx, 0.8, 0);
  cam.updateMatrixWorld();
  const v = p.clone().project(cam);
  return { x: x + ((v.x + 1) / 2) * w, y: y + ((1 - v.y) / 2) * h };
}

test('a task that waits for you puts a "?" over who waits, and a click on it opens the task', async ({ page }) => {
  // the server's answers about tasks, made up here: two tasks in the 3rd starter workflow (investigator, investigator,
  // you), one stopped at your step 3, one stopped by the investigator at step 1. The state this page saves stays here.
  const sl = "support-escalation-triage",
    started = Date.now() - 60_000,
    at = new Date().toISOString();
  const tasks = [
    { id: "t-you", ticket: "PROJ-7", wfId: "wf-support", status: "running", started },
    { id: "t-agent", ticket: "PROJ-8", wfId: "wf-support", status: "running", started },
  ];
  await page.route("**/api/state", async (r) => {
    if (r.request().method() !== "GET") return r.fulfill({ json: { ok: true } });
    const res = await r.fetch();
    await r.fulfill({ response: res, json: { ...((await res.json()) as object), tasks } });
  });
  await page.route(/\/api\/runs(\?|$)/, (r) => r.fulfill({ json: tasks.map((t) => ({ slug: sl, key: t.ticket, status: "needs-you", at })) }));
  await page.route("**/api/progress", (r) =>
    r.fulfill({
      json: {
        [`${sl}::PROJ-7`]: { slug: sl, key: "PROJ-7", step: 3, who: "human", status: "needs-you", at },
        [`${sl}::PROJ-8`]: { slug: sl, key: "PROJ-8", step: 1, who: "investigator", status: "needs-you", at },
      },
    }),
  );
  await advisorSeen(page);
  await page.goto("/");
  await expect(page.locator("#city-stage canvas")).toHaveCount(1);
  await page.waitForFunction(() => {
    const saved = JSON.parse(localStorage.getItem("ai-fact") || "{}") as { tasks?: { status: string }[] };
    return saved.tasks?.every((t) => t.status === "needs-you");
  });

  // a person's step has no figure in the city: its "?" floats 2.8 over the building (x 14, z 0, 3.1 tall; city.ts)
  const overBuilding = await onCityScreen(page, new Vector3(14, 3.1 + 2.8, 0));
  await expect(async () => {
    await page.mouse.click(overBuilding.x, overBuilding.y);
    await expect(page.locator("#city-form-card")).toHaveAttribute("data-task", "t-you", { timeout: 500 });
  }).toPass();
  await expect(page.locator("#tk-go")).toHaveText("▶ Continue");
  await page.click("#cf-cancel");

  // the investigator stands at x 14, z -2.3, with its "?" 3.6 up at the figure's 0.82 scale
  const overAgent = await onCityScreen(page, new Vector3(14, 3.6 * 0.82, -2.3));
  await page.mouse.click(overAgent.x, overAgent.y);
  await expect(page.locator("#city-form-card")).toHaveAttribute("data-task", "t-agent");
  await page.click("#cf-cancel");

  // in the building, your step 3 has your figure at x 8, z 1.9, with the same "?" over it
  const body = await onCityScreen(page, new Vector3(14, 3.1 / 2, 0));
  await page.mouse.click(body.x, body.y);
  await expect(page.locator("#fac-stage canvas")).toHaveCount(1);
  const overYou = await onBuildingScreen(page, 3, new Vector3(8, 3.6 * 0.82, 1.9));
  await expect(async () => {
    await page.mouse.click(overYou.x, overYou.y);
    await expect(page.locator("#city-form-card")).toHaveAttribute("data-task", "t-you", { timeout: 500 });
  }).toPass();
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

test("the Linux and Mac checks skip a city poll that got no answer, which the page asks again, and count one answered 500", async ({ page }) => {
  const logged: ConsoleMessage[] = [];
  page.on("console", (m) => logged.push(m));
  const marked = (url: URL, as: string) => url.searchParams.get("e2e") === as;
  await page.route((url) => marked(url, "gone"), (r) => r.abort("connectionrefused")); // as while the server restarts
  await page.route((url) => marked(url, "500"), (r) => r.fulfill({ status: 500, body: "{}" }));
  await advisorSeen(page);
  await page.goto("/");
  await expect(page.locator("#city-hud")).toContainText("5 buildings");
  await capture(page);
  const asked = ["/api/runs?e2e=gone", "/api/progress?e2e=gone", "/api/runs?e2e=500", "/api/progress?e2e=500", "/api/e2e-poll?e2e=gone"];
  await page.evaluate((urls) => urls.forEach((u) => void fetch(u).catch(() => {})), asked); // caught, as the page does
  const recorded = [
    "fetch GET /api/runs?e2e=500 answered 500",
    "fetch GET /api/progress?e2e=500 answered 500",
    "fetch GET /api/e2e-poll?e2e=gone failed: TypeError: Failed to fetch", // not a poll: it still counts
  ];
  await expect.poll(async () => (await capture(page)).sort()).toEqual(recorded.sort());
  // each failed request is a console error in Chrome, and the Mac check's rule (fresh/errors.ts) reads each
  const at = (m: ConsoleMessage) => asked.find((u) => m.location().url.endsWith(u));
  await expect.poll(() => logged.filter((m) => m.type() === "error" && at(m)).length).toBe(asked.length);
  const counts = Object.fromEntries(logged.filter((m) => m.type() === "error" && at(m)).map((m): [string, boolean] => [at(m) ?? "", counted(m)]));
  expect(counts).toEqual({
    "/api/runs?e2e=gone": false,
    "/api/progress?e2e=gone": false,
    "/api/runs?e2e=500": true,
    "/api/progress?e2e=500": true,
    "/api/e2e-poll?e2e=gone": true,
  });
  errors = errors.filter((e) => !e.includes("?e2e=")); // this test's own: any other still fails it
});

test("with connected factories the city draws for 3 s in WebGL with no page error, and a click on a factory still enters it", async ({ page }) => {
  // the starter examples with next links, made up here: along the first row, across the rows, and one both ways. The
  // state this page saves stays here. What the city draws and moves for the lines is checked in test/city.test.ts.
  const next: Record<string, string[]> = {
    "wf-bug": ["wf-support"],
    "wf-feature": ["wf-incident"],
    "wf-support": ["wf-prsweep"],
    "wf-incident": ["wf-feature"],
  };
  await page.route("**/api/state", async (r) => {
    if (r.request().method() !== "GET") return r.fulfill({ json: { ok: true } });
    const res = await r.fetch();
    const s = (await res.json()) as { workflows: { id: string }[] };
    await r.fulfill({ response: res, json: { ...s, workflows: s.workflows.map((w) => ({ ...w, next: next[w.id] ?? [] })) } });
  });
  await advisorSeen(page);
  await page.goto("/");
  await expect(page.locator("#city-stage canvas")).toHaveCount(1);
  await page.waitForTimeout(3000); // the scooters ride in the city's draw loop: afterEach fails the test on any page error
  const at = await onCityScreen(page, new Vector3(14, (1.6 + 3 * 0.5) / 2, 0)); // the 3rd starter workflow, as above
  await page.mouse.click(at.x, at.y);
  await expect(page.locator("#hud-name")).toHaveText("🏭 Support escalation triage");
});

test("a rule for every task waits in Playbooks; Apply writes it into ~/.claude/CLAUDE.md and Remove takes it out again", async ({
  page,
}) => {
  const md = join(home, ".claude", "CLAUDE.md"),
    mine = "# My notes\n\nKeep replies short.\n";
  mkdirSync(join(home, ".claude"), { recursive: true });
  writeFileSync(md, mine);
  mkdirSync(join(data, "playbooks"), { recursive: true });
  const rule = { id: "r-e2e", rule: "Read the run log before the code.", example: "You said: read the log first.", where: "every task" };
  writeFileSync(join(data, "playbooks", "rules.json"), JSON.stringify([{ ...rule, ids: ["m1", "m2"], days: 2, status: "proposed", at: "2099-01-02T10:00:00+00:00", applied_at: null, again: [] }]));
  await advisorSeen(page);
  await page.goto("/");
  await mainHall(page, "skills");
  const row = page.locator('#pb-lists .item[data-id="r-e2e"]');
  await expect(row).toContainText("Read the run log before the code.");
  await expect(row).toContainText("every task, in CLAUDE.md · seen 2× on 2 days");

  await row.locator('.pb-act[data-a="apply-rule"]').click();
  const block = "<!-- ai-fact lessons: start -->\n## Lessons from your sessions (ai-fact)\n- Read the run log before the code.\n<!-- ai-fact lessons: end -->\n";
  await expect.poll(() => readFileSync(md, "utf8")).toBe(mine + "\n" + block);
  await expect(row).toContainText("not seen again since"); // drawn again, now in Rules in use

  await row.locator('.pb-act[data-a="remove-rule"]').click();
  await expect.poll(() => readFileSync(md, "utf8")).toBe(mine);
  await expect(row).toHaveCount(0);
});

test("a refused Apply says why in a toast over the Playbooks pop-up, and changes nothing", async ({ page }) => {
  const md = join(home, ".claude", "CLAUDE.md"),
    broken = "# My notes\n<!-- ai-fact lessons: start -->\n- a start with no end\n";
  mkdirSync(join(home, ".claude"), { recursive: true });
  writeFileSync(md, broken);
  mkdirSync(join(data, "playbooks"), { recursive: true });
  const rule = { id: "r-broken", rule: "Name the failing step.", example: "You said: which step?", where: "every task" };
  writeFileSync(join(data, "playbooks", "rules.json"), JSON.stringify([{ ...rule, ids: ["m1", "m2"], days: 2, status: "proposed", at: "2099-01-02T10:00:00+00:00", applied_at: null, again: [] }]));
  await advisorSeen(page);
  await page.goto("/");
  await mainHall(page, "skills");
  await page.locator('#pb-lists .item[data-id="r-broken"] .pb-act[data-a="apply-rule"]').click();
  const toast = page.locator("#toast");
  await expect(toast).toHaveText(/^✕ ~\/\.claude\/CLAUDE\.md has a broken ai-fact lessons block .* fix its markers by hand$/);
  await expect(toast).toHaveCSS("opacity", "1"); // its fade-in done
  // what paints at the toast's middle: hit-testing skips an element that takes no clicks, so this one takes them here
  const top = await toast.evaluate((t) => {
    t.style.pointerEvents = "auto";
    const b = t.getBoundingClientRect();
    return document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2)?.id;
  });
  expect(top).toBe("toast");
  expect(readFileSync(md, "utf8")).toBe(broken);
});
