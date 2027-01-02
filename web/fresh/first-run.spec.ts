import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

// The whole first run of the fresh install tests/mac/fresh-install.sh made, in Chrome with a real Claude: the advisor
// installs Claude Code, the person signs in (or a Claude token did), then the setup guide, the settings, a new agent
// installed to Claude Code, a new factory whose step it runs, and one task through it to done. The file holds what the
// stand-in for macOS's open was handed: first, the page the server opened.
const opened = (): string[] =>
  readFileSync(process.env.AI_FACT_FRESH_OPENED as string, "utf8")
    .split("\n")
    .filter(Boolean);
const AGENT = "smoke tester",
  FACTORY = "Fresh install check",
  SLUG = "fresh-install-check",
  KEY = "DEMO-1",
  TOKEN = "FRESH-RUN-OK",
  MIN = 60_000;
const BY_TOKEN = process.env.AI_FACT_FRESH_SIGNIN === "token"; // the script gave Claude Code a Claude token
const BAD_TOKEN =
  "the setup guide's answer is an error: the Claude token may be wrong or expired. " +
  "Make a new one with claude setup-token and save it in ~/.config/ai-fact/test-claude-token (README.md)";

interface Saved {
  agents: { id: string; name: string }[];
  workflows: { id: string; name: string; steps: { who: string }[] }[];
  trackerBase?: string;
  timeZone?: string;
}

async function mainHall(page: Page, go: string): Promise<void> {
  await page.click("#city-menu-btn");
  await page.click(go);
}

test("a fresh install's whole first run: the advisor, an agent, a factory and a task done", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error" && !m.location().url.endsWith("/favicon.ico")) errors.push(m.text());
  });
  const base = opened()[0];
  const get = async <T>(path: string): Promise<T> => (await (await page.request.get(base + path)).json()) as T;
  let n = 0;
  const shot = async (name: string): Promise<void> => {
    await page.screenshot({ path: test.info().outputPath(`${++n}-${name}.png`) });
  };
  const top = page.locator("#chat-top");

  await test.step("the page install.sh opened: the map, and the advisor installs Claude Code", async () => {
    await page.goto(base);
    await expect(page.locator("#city-stage canvas")).toHaveCount(1);
    await expect(top).toContainText("Checking this computer…");
    await expect(top).toContainText("Claude Code is not installed. I'm installing it now with Claude's official installer.");
    await shot("installing");
    await expect(top).toContainText(/✓ Installed Claude Code \S+|✗ The installer failed/, { timeout: 16 * MIN });
    await expect(top).toContainText("✓ Installed Claude Code");
  });

  if (BY_TOKEN)
    await test.step("the sign-in: the Claude token signed Claude Code in, so no one signs in", async () => {
      await expect(top).toContainText("✓ Signed in to Claude");
      await expect(top).toContainText("All set. Ask me anything, or start the setup guide.");
      await expect(top).not.toContainText("I need you for one step");
      await shot("all-set");
    });
  else
    await test.step("the sign-in: Claude's page opens in the person's browser, and they sign in there", async () => {
      await expect(top).toContainText("I need you for one step"); // Claude Code opens the page: not always through open
      await shot("sign-in");
      console.log("ACTION: sign in to Claude in the browser page that just opened. The test waits up to 10 minutes.");
      await expect(top).toContainText(/✓ Signed in|Sign-in did not finish/, { timeout: 11 * MIN });
      await expect(top).toContainText("✓ Signed in");
      await expect(top).toContainText("All set. Ask me anything, or start the setup guide.");
    });

  await test.step("the setup guide: one real turn of the advisor", async () => {
    await page.click("#adv-guide");
    const answer = page.locator("#chat-msgs > div").filter({ has: page.locator(".pill", { hasText: /^(advisor|error)$/ }) });
    await expect(answer).toHaveCount(1, { timeout: 4 * MIN });
    // the first real Claude call, which is where a bad token is refused
    await expect(answer.locator(".pill"), BY_TOKEN ? BAD_TOKEN : undefined).toHaveText("advisor");
    await expect(answer).toContainText(/Main Hall|Export|setting/i); // a real model: its guide starts with the settings
    await shot("setup-guide");
    await page.click("#chat-x");
  });

  await test.step("the settings the guide starts with, in Main Hall, then Export & run", async () => {
    await mainHall(page, '.mh-go[data-go="export"]');
    await page.fill("#exp-tracker", "https://example.com/browse/");
    await page.press("#exp-tracker", "Tab"); // each field saves on change, which fill() alone never fires
    await page.fill("#exp-tz", "UTC");
    await page.press("#exp-tz", "Tab");
    await expect
      .poll(async () => {
        const s = await get<Saved>("/api/state");
        return [s.trackerBase, s.timeZone];
      })
      .toEqual(["https://example.com/browse/", "UTC"]);
    await shot("settings");
    await page.click("#cf-cancel");
  });

  let agentId = "";
  await test.step("a new agent on Haiku, installed to Claude Code", async () => {
    await mainHall(page, "#mh-newag");
    await page.fill("#cf-name", AGENT);
    await page.fill("#cf-persona", "You check that a fresh ai-fact install works. Do exactly what your step says, in one short reply.");
    await page.selectOption("#cf-model", "haiku");
    await page.selectOption("#cf-effort", "low");
    await page.click("#cf-create");
    await expect(page.locator("#city-hud")).toContainText("6 agents");
    await expect
      .poll(async () => (agentId = (await get<Saved>("/api/state")).agents.find((a) => a.name === AGENT)?.id ?? ""))
      .not.toBe("");
    await mainHall(page, '.mh-go[data-go="export"]');
    await page.selectOption("#exp-pick", `ag:${agentId}`);
    await page.click("#exp-install");
    await expect(page.locator("#toast")).toContainText("installed smoke-tester");
    await shot("agent");
    await page.click("#cf-cancel");
  });

  let wfId = "";
  await test.step("a new factory whose one step the new agent runs", async () => {
    await mainHall(page, "#mh-newwf");
    await page.fill("#cf-name", FACTORY);
    await page.fill("#cf-desc", "Checks a fresh install end to end");
    await page.fill(
      "#cf-steps",
      `This is a test, and ${KEY} is not a real ticket: do not look it up, and run no command. Reply with exactly this line: ${TOKEN}. If you are asked about a team meeting later, reply with exactly: nothing new`,
    );
    await page.click("#cf-create");
    await expect(page.locator("#city-hud")).toContainText("6 buildings");
    await expect
      .poll(async () => (wfId = (await get<Saved>("/api/state")).workflows.find((w) => w.name === FACTORY)?.id ?? ""))
      .not.toBe("");
    await mainHall(page, '.mh-go[data-go="workflows"]');
    await page.click(`.wf-row[data-id="${wfId}"]`);
    await page.selectOption('select.w-who[data-i="0"]', agentId); // a new factory's steps start on the first agent
    await expect.poll(async () => (await get<Saved>("/api/state")).workflows.find((w) => w.id === wfId)?.steps[0]?.who).toBe(agentId);
    await shot("factory");
    await page.click("#cf-cancel");
  });

  await test.step("a task on the new factory, run to done", async () => {
    await mainHall(page, '.mh-go[data-go="tasks"]');
    await page.fill("#tk-key", KEY);
    await page.selectOption("#tk-wf", wfId);
    await page.click("#tk-run");
    const st = page.locator("#tk-log .ll-st");
    await expect(st).toContainText(`running — ${SLUG}`, { timeout: MIN });
    await shot("task-running");
    await expect(st).toContainText(/✓ done|✕ (stopped|failed|didn't start)/, { timeout: 20 * MIN });
    await shot("task-done");
    await expect(st).toContainText(`✓ done — ${SLUG}`);
  });

  await test.step("the run's log, board and history: the agent's real answer, and done", async () => {
    // done alone proves nothing: a claude call that fails still ends the run done, with its error as the reply
    const { log, running } = await get<{ log: string; running: boolean | null }>(`/api/log?slug=${SLUG}&key=${KEY}`);
    expect(running).toBe(false);
    expect(log).toContain(`=== step 1 [${AGENT}] ===`);
    expect(log).toContain(`workflow ${SLUG} on ${KEY}: done`);
    expect(log).toContain("=== end: done ===");
    const { posts } = await get<{ posts: { kind: string; who: string; text: string }[] }>(`/api/board?slug=${SLUG}&key=${KEY}`);
    expect(posts.filter((p) => p.kind === "step" && p.who === AGENT).map((p) => p.text.includes(TOKEN))).toEqual([true]);
    const runs = await get<{ slug: string; key: string; status: string }[]>("/api/runs");
    expect(runs.filter((r) => r.slug === SLUG && r.key === KEY).at(-1)?.status).toBe("done");
  });
  expect(errors).toEqual([]);
});
