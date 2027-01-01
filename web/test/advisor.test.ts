import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GUIDE_Q, INSTALL_CMD, LOGIN_CMD, POLL_MS, SEEN_KEY, SETUP_URL, advisorOnLoad, openAdvisor } from "../src/popups/advisor";
import { closeForm } from "../src/popups/frame";
import { paintCity } from "../src/screens/city";
import { app, norm, replaceState } from "../src/state";
import type { AdvisorStatus } from "../src/types";

vi.mock("../src/city", () => ({ city3d: () => ({ resetView() {}, dispose() {} }) })); // jsdom has no WebGL

const SHELL = readFileSync("index.html", "utf8").match(/<body>([\s\S]*)<script/)?.[1] ?? "";
const READY: AdvisorStatus = {
  macos: true,
  installed: true,
  version: "2.1.358",
  loggedIn: true,
  installing: false,
  signingIn: false,
  history: [],
};
const MISSING = { ...READY, installed: false, version: null, loggedIn: false };
const SIGNED_OUT = { ...READY, loggedIn: false };
const ALL_SET = "All set. Ask me anything, or start the setup guide.";

/** The server: GET /api/advisor answers each status in turn, then the last again; each POST its own replies,
 * where a promise is a reply that comes when the test resolves it. */
function serve(gets: AdvisorStatus[], posts: Record<string, unknown[]> = {}): string[] {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || "GET";
      if (url.startsWith("/api/advisor")) calls.push(`${method} ${url}${typeof init?.body === "string" ? " " + init.body : ""}`);
      const next = url === "/api/advisor" && method === "GET" ? (gets.length > 1 ? gets.shift() : gets[0]) : posts[url]?.shift();
      if (next === undefined) return Promise.reject(new Error("offline"));
      return Promise.resolve(next).then((body) => ({ ok: true, json: () => Promise.resolve(body) }));
    }),
  );
  return calls;
}

const settle = () => vi.advanceTimersByTimeAsync(0); // every reply in, no poll yet
const poll = () => vi.advanceTimersByTimeAsync(POLL_MS);
const shown = () => document.getElementById("city-form")?.style.display === "flex";
const lines = () => [...(document.getElementById("adv-steps")?.children ?? [])].map((e) => e.textContent?.trim() ?? "");
const click = (id: string) => (document.getElementById(id) as HTMLElement).click();

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] }); // the polls every 2 s
  vi.unstubAllGlobals();
  localStorage.clear();
  document.body.innerHTML = SHELL;
  app.server = true;
  replaceState(norm({ playbooks: [], agents: [], workflows: [], tasks: [], skills: [], scripts: "", connectors: [] }));
  serve([READY]);
  paintCity();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("when the advisor opens by itself", () => {
  it("a first visit opens it at once", async () => {
    const calls = serve([READY]);
    await advisorOnLoad();
    expect(shown()).toBe(true);
    await settle();
    expect(lines()).toEqual(["Checking your Mac…", "✓ Claude Code 2.1.358", "✓ Signed in to Claude", ALL_SET]);
    expect(calls).toEqual(["GET /api/advisor"]);
    expect(localStorage.getItem(SEEN_KEY)).toBe("all-set");
  });

  it("once it has said All set, with Claude Code installed and signed in, it stays closed", async () => {
    localStorage.setItem(SEEN_KEY, "all-set");
    const calls = serve([READY]);
    await advisorOnLoad();
    expect(shown()).toBe(false);
    expect(calls).toEqual(["GET /api/advisor"]);
  });

  it.each([
    ["Claude Code is missing", MISSING],
    ["it is signed out", SIGNED_OUT],
  ])("it opens again when %s", async (_why, status) => {
    localStorage.setItem(SEEN_KEY, "all-set");
    serve([status]);
    await advisorOnLoad();
    expect(shown()).toBe(true);
  });

  it("never without the server, and opened by hand it says it needs it", async () => {
    app.server = false;
    const calls = serve([READY]);
    await advisorOnLoad();
    expect(shown()).toBe(false);
    openAdvisor();
    await settle();
    expect(document.getElementById("adv-steps")?.textContent).toBe("needs the local server (ai-fact serve)");
    expect(calls).toEqual([]);
  });

  it("storage that throws counts as never seen", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("storage is off");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("storage is off");
    });
    const calls = serve([READY]);
    await advisorOnLoad();
    expect(shown()).toBe(true);
    await settle();
    expect(lines().at(-1)).toBe(ALL_SET);
    expect(calls).toEqual(["GET /api/advisor"]); // not asked first: never seen, so it just opens
  });

  it("not over a pop-up the person opened while it was asking", async () => {
    localStorage.setItem(SEEN_KEY, "all-set");
    serve([SIGNED_OUT]);
    const loading = advisorOnLoad();
    (document.getElementById("city-form") as HTMLElement).style.display = "flex"; // say, Tasks
    await loading;
    expect(document.getElementById("adv-steps")).toBeNull();
  });
});

describe("the steps", () => {
  it("installs Claude Code, has you sign in, then says All set, one line per step", async () => {
    const installed = { ...SIGNED_OUT, version: "2.1.358" };
    const calls = serve([MISSING, { ...SIGNED_OUT, signingIn: true }, READY], {
      "/api/advisor/install": [{ ok: true, log: "Claude Code successfully installed!", status: installed }],
      "/api/advisor/login": [{ started: true }],
    });
    openAdvisor();
    await settle();
    expect(lines()).toEqual([
      "Checking your Mac…",
      "Claude Code is not installed. I'm installing it now with Claude's official installer. This takes about a minute.",
      "✓ Installed Claude Code 2.1.358",
      "I need you for one step: sign in to your Claude account. I'm opening Claude's sign-in page in your browser.",
    ]);
    expect(calls).toEqual(["GET /api/advisor", "POST /api/advisor/install {}", "POST /api/advisor/login {}"]);
    await vi.advanceTimersByTimeAsync(1999); // 2 s as a number: POLL_MS itself could drift
    expect(calls).toHaveLength(3); // the first poll is 2 s after the sign-in started
    await vi.advanceTimersByTimeAsync(1);
    expect(calls).toHaveLength(4);
    expect(lines().at(-1)).toContain("I'm opening Claude's sign-in page"); // still signing in
    await poll();
    expect(lines().slice(-2)).toEqual(["✓ Signed in", ALL_SET]);
    expect(calls).toEqual([
      "GET /api/advisor",
      "POST /api/advisor/install {}",
      "POST /api/advisor/login {}",
      "GET /api/advisor",
      "GET /api/advisor",
    ]);
    expect(localStorage.getItem(SEEN_KEY)).toBe("all-set");
    expect(document.getElementById("adv-q")).not.toBeNull();
  });

  it("after a reload while it installs, it waits for that install and starts none", async () => {
    const installing = { ...MISSING, installing: true };
    const calls = serve([installing, installing, READY]);
    openAdvisor();
    await settle();
    expect(lines()).toEqual(["Checking your Mac…", "Claude Code is installing…"]);
    await poll();
    expect(lines()).toHaveLength(2);
    await poll();
    expect(lines().slice(2)).toEqual(["✓ Installed Claude Code 2.1.358", "✓ Signed in to Claude", ALL_SET]);
    expect(calls).toEqual(["GET /api/advisor", "GET /api/advisor", "GET /api/advisor"]);
  });

  it("an install another tab started (a 409) is waited for", async () => {
    const calls = serve([MISSING, { ...MISSING, installing: true }, READY], {
      "/api/advisor/install": [{ error: "Claude Code is already being installed: wait for it to finish" }],
    });
    openAdvisor();
    await settle();
    await poll();
    await poll();
    expect(lines().at(-1)).toBe(ALL_SET);
    expect(calls.filter((c) => c.startsWith("POST"))).toHaveLength(1);
  });

  it("a failed install shows its output, Try again, and the Terminal command to copy", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const calls = serve([MISSING], {
      "/api/advisor/install": [{ ok: false, log: "curl: (6) Could not resolve host: claude.ai", status: MISSING }],
    });
    openAdvisor();
    await settle();
    expect(lines().slice(2)).toEqual([
      "✗ The installer failed.",
      "curl: (6) Could not resolve host: claude.ai",
      "Try again",
      "Or run this in Terminal:",
      `${INSTALL_CMD}Copy`,
    ]);
    click("adv-copy");
    expect(writeText).toHaveBeenCalledWith(INSTALL_CMD);
    click("adv-retry");
    await settle();
    expect(calls.filter((c) => c === "GET /api/advisor")).toHaveLength(2); // the steps run again from the top
    expect(lines()[0]).toBe("Checking your Mac…");
  });

  it("a sign-in that ends without signing in shows Try again and claude auth login", async () => {
    serve([SIGNED_OUT, SIGNED_OUT], { "/api/advisor/login": [{ started: true }] });
    openAdvisor();
    await settle();
    await poll();
    expect(lines().slice(3)).toEqual(["Sign-in did not finish.", "Try again", "Or run this in Terminal:", `${LOGIN_CMD}Copy`]);
    expect(localStorage.getItem(SEEN_KEY)).toBeNull();
  });

  it("a sign-in already running after a reload is waited for, not started again", async () => {
    const calls = serve([{ ...SIGNED_OUT, signingIn: true }, READY]);
    openAdvisor();
    await settle();
    expect(lines().at(-1)).toBe("I need you for one step: finish signing in to your Claude account, in the browser page I opened.");
    await poll();
    expect(lines().slice(-2)).toEqual(["✓ Signed in", ALL_SET]);
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
  });

  it("off macOS it says where to get Claude Code, and stops", async () => {
    const calls = serve([{ ...MISSING, macos: false }]);
    openAdvisor();
    await settle();
    expect(lines()).toEqual([
      "Checking your Mac…",
      `I can install Claude Code only on macOS for now. Here, install it as ${SETUP_URL} says, then open me again.`,
    ]);
    expect(calls).toEqual(["GET /api/advisor"]);
  });

  it("closing the panel stops its polls", async () => {
    const calls = serve([{ ...SIGNED_OUT, signingIn: true }]);
    openAdvisor();
    await settle();
    closeForm();
    await poll();
    await poll();
    expect(calls).toEqual(["GET /api/advisor"]);
  });

  it("a server gone mid-way says so", async () => {
    serve([]);
    openAdvisor();
    await settle();
    expect(lines()).toEqual(["Checking your Mac…", "needs the local server (ai-fact serve)"]);
  });
});

describe("the chat", () => {
  const messages = () =>
    [...(document.getElementById("adv-msgs")?.children ?? [])].map((m) => [m.querySelector(".pill")?.textContent, m.lastElementChild?.textContent]);

  it("Send asks the advisor, says it is thinking, and shows an answer holding HTML as text", async () => {
    let answer: (v: unknown) => void = () => {};
    const calls = serve([READY], { "/api/advisor/chat": [new Promise((ok) => (answer = ok))] });
    openAdvisor();
    await settle();
    (document.getElementById("adv-q") as HTMLTextAreaElement).value = "  what next?  ";
    click("adv-send");
    expect(calls.at(-1)).toBe(`POST /api/advisor/chat ${JSON.stringify({ q: "what next?" })}`);
    expect((document.getElementById("adv-q") as HTMLTextAreaElement).value).toBe("");
    expect((document.getElementById("adv-send") as HTMLButtonElement).disabled).toBe(true);
    expect(document.getElementById("adv-wait")?.style.display).toBe("");
    expect(document.getElementById("adv-wait")?.textContent).toBe("thinking… (~10-30s)");
    answer({ answer: "<b>Open</b> the Main Hall" });
    await settle();
    expect(messages()).toEqual([
      ["you", "what next?"],
      ["advisor", "<b>Open</b> the Main Hall"],
    ]);
    expect(document.querySelector("#adv-msgs b")).toBeNull();
    expect((document.getElementById("adv-send") as HTMLButtonElement).disabled).toBe(false);
    expect(document.getElementById("adv-wait")?.style.display).toBe("none");
  });

  it("Start the setup guide asks for the guide, then goes away", async () => {
    const calls = serve([READY], { "/api/advisor/chat": [{ answer: "Step 1: the settings." }] });
    openAdvisor();
    await settle();
    expect(document.getElementById("adv-guide")?.style.display).toBe("");
    click("adv-guide");
    await settle();
    expect(calls.at(-1)).toBe(`POST /api/advisor/chat ${JSON.stringify({ q: GUIDE_Q })}`);
    expect(messages()).toEqual([
      ["you", GUIDE_Q],
      ["advisor", "Step 1: the settings."],
    ]);
    expect(document.getElementById("adv-guide")?.style.display).toBe("none");
  });

  it("an error reply shows the error, and a blank question asks nothing", async () => {
    const calls = serve([READY], { "/api/advisor/chat": [{ error: "the advisor could not answer: session gone" }] });
    openAdvisor();
    await settle();
    (document.getElementById("adv-q") as HTMLTextAreaElement).value = "   ";
    click("adv-send");
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
    (document.getElementById("adv-q") as HTMLTextAreaElement).value = "hi";
    click("adv-send");
    await settle();
    expect(messages().at(-1)).toEqual(["error", "the advisor could not answer: session gone"]);
  });

  it("shows the chat so far, and no Start button then", async () => {
    const history = [
      { who: "you", text: GUIDE_Q, at: "2026-12-31T10:00:00+00:00" },
      { who: "advisor", text: "Step 1 <i>first</i>", at: "2026-12-31T10:00:09+00:00" },
    ];
    serve([{ ...READY, history }]);
    openAdvisor();
    await settle();
    expect(messages()).toEqual([
      ["you", GUIDE_Q],
      ["advisor", "Step 1 <i>first</i>"],
    ]);
    expect(document.getElementById("adv-guide")?.style.display).toBe("none");
  });
});
