import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ADVISOR, GUIDE_Q, INSTALL_CMD, LOGIN_CMD, POLL_MS, SEEN_KEY, SETUP_URL, advisorOnLoad, closeChat, openAdvisor, openChat } from "../src/popups/chat";
import { paintCity } from "../src/screens/city";
import { app, norm, replaceState } from "../src/state";
import type { AdvisorStatus } from "../src/types";

vi.mock("../src/city", () => ({ city3d: () => ({ asking() {}, resetView() {}, dispose() {} }) })); // jsdom has no WebGL

const SHELL = readFileSync("index.html", "utf8").match(/<body>([\s\S]*)<script/)?.[1] ?? "";
const READY: AdvisorStatus = {
  canInstall: true,
  installed: true,
  version: "2.1.358",
  loggedIn: true,
  installing: false,
  signingIn: false,
  history: [],
  asking: null,
};
const MISSING = { ...READY, installed: false, version: null, loggedIn: false };
const SIGNED_OUT = { ...READY, loggedIn: false };
const ALL_SET = "All set. Ask me anything, or start the setup guide.";

/** The server: GET /api/advisor answers each status in turn, then the last again; every other URL its own replies,
 * in turn, where a key "<METHOD> <url>" is that method's alone, and a promise is a reply that comes when the test
 * resolves it. */
function serve(gets: AdvisorStatus[], posts: Record<string, unknown[]> = {}): string[] {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || "GET";
      if (url.startsWith("/api/advisor")) calls.push(`${method} ${url}${typeof init?.body === "string" ? " " + init.body : ""}`);
      const next = url === "/api/advisor" && method === "GET" ? (gets.length > 1 ? gets.shift() : gets[0]) : (posts[`${method} ${url}`] ?? posts[url])?.shift();
      if (next === undefined) return Promise.reject(new Error("offline"));
      return Promise.resolve(next).then((body) => ({ ok: true, json: () => Promise.resolve(body) }));
    }),
  );
  return calls;
}

const settle = () => vi.advanceTimersByTimeAsync(0); // every reply in, no poll yet
const poll = () => vi.advanceTimersByTimeAsync(POLL_MS);
const shown = () => document.getElementById("chat")?.style.display === "flex";
const lines = () => [...(document.getElementById("chat-top")?.children ?? [])].map((e) => e.textContent?.trim() ?? "");
const click = (id: string) => (document.getElementById(id) as HTMLElement).click();
const thinking = () => document.getElementById("chat-wait")?.style.display === "";
const fieldAndSendOff = () => [(document.getElementById("chat-q") as HTMLTextAreaElement).disabled, (document.getElementById("chat-send") as HTMLButtonElement).disabled];
const clearer = () => document.getElementById("chat-clear") as HTMLButtonElement;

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
    expect(lines()).toEqual(["Checking this computer…", "✓ Claude Code 2.1.358", "✓ Signed in to Claude", ALL_SET]);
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
    expect(document.getElementById("chat-top")?.textContent).toBe("needs the local server (ai-fact serve)");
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
    expect(document.getElementById("chat")).toBeNull(); // the box was never made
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
      "Checking this computer…",
      "Claude Code is not installed. I'm installing it now with Claude's official installer. This takes a few minutes.",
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
    expect((document.getElementById("chat-q") as HTMLTextAreaElement).disabled).toBe(false);
  });

  it("after a reload while it installs, it waits for that install and starts none", async () => {
    const installing = { ...MISSING, installing: true };
    const calls = serve([installing, installing, READY]);
    openAdvisor();
    await settle();
    expect(lines()).toEqual(["Checking this computer…", "Claude Code is installing…"]);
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
    expect(lines()[0]).toBe("Checking this computer…");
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

  it("off macOS and Linux it says where to get Claude Code, and stops", async () => {
    const calls = serve([{ ...MISSING, canInstall: false }]);
    openAdvisor();
    await settle();
    expect(lines()).toEqual([
      "Checking this computer…",
      `I can install Claude Code only on macOS and Linux. Here, install it as ${SETUP_URL} says, then open me again.`,
    ]);
    expect(calls).toEqual(["GET /api/advisor"]);
  });

  it("closing the panel stops its polls", async () => {
    const calls = serve([{ ...SIGNED_OUT, signingIn: true }]);
    openAdvisor();
    await settle();
    closeChat();
    await poll();
    await poll();
    expect(calls).toEqual(["GET /api/advisor"]);
  });

  it("a server gone mid-way says so", async () => {
    serve([]);
    openAdvisor();
    await settle();
    expect(lines()).toEqual(["Checking this computer…", "needs the local server (ai-fact serve)"]);
  });
});

describe("the advisor's chat", () => {
  const messages = () =>
    [...(document.getElementById("chat-msgs")?.children ?? [])].map((m) => [m.querySelector(".pill")?.textContent, m.lastElementChild?.textContent]);

  it("Send asks the advisor, says it is thinking, and shows an answer holding HTML as text", async () => {
    let answer: (v: unknown) => void = () => {};
    const calls = serve([READY], { "/api/advisor/chat": [new Promise((ok) => (answer = ok))] });
    openAdvisor();
    await settle();
    (document.getElementById("chat-q") as HTMLTextAreaElement).value = "  what next?  ";
    click("chat-send");
    expect(calls.at(-1)).toBe(`POST /api/advisor/chat ${JSON.stringify({ q: "what next?" })}`);
    expect((document.getElementById("chat-q") as HTMLTextAreaElement).value).toBe("");
    expect((document.getElementById("chat-send") as HTMLButtonElement).disabled).toBe(true);
    expect(document.getElementById("chat-wait")?.style.display).toBe("");
    expect(document.getElementById("chat-wait")?.textContent).toBe("thinking… (~10-30s)");
    answer({ answer: "<b>Open</b> the Main Hall" });
    await settle();
    expect(messages()).toEqual([
      ["you", "what next?"],
      ["advisor", "<b>Open</b> the Main Hall"],
    ]);
    expect(document.querySelector("#chat-msgs b")).toBeNull();
    expect((document.getElementById("chat-send") as HTMLButtonElement).disabled).toBe(false);
    expect(document.getElementById("chat-wait")?.style.display).toBe("none");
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
    (document.getElementById("chat-q") as HTMLTextAreaElement).value = "   ";
    click("chat-send");
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
    (document.getElementById("chat-q") as HTMLTextAreaElement).value = "hi";
    click("chat-send");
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

  it("opened again before its answer, it shows the question and thinking…, then the answer, with no click", async () => {
    let answer: (v: unknown) => void = () => {};
    const AT = "2026-12-31T10:00:00+00:00";
    const turn = [
      { who: "you", text: "what next?", at: AT },
      { who: "advisor", text: "Open the Main Hall", at: AT },
    ];
    const calls = serve([READY, { ...READY, asking: "what next?" }], {
      "/api/advisor/chat": [new Promise((ok) => (answer = ok))],
      "GET /api/advisor/chat": [{ history: [], asking: "what next?" }, { history: turn, asking: null }],
    });
    openAdvisor();
    await settle();
    (document.getElementById("chat-q") as HTMLTextAreaElement).value = "what next?";
    click("chat-send");
    closeChat();
    openAdvisor();
    await settle();
    expect(lines().at(-1)).toBe(ALL_SET);
    expect(messages()).toEqual([["you", "what next?"]]);
    expect([thinking(), ...fieldAndSendOff()]).toEqual([true, true, true]);
    await poll(); // still answering
    expect([messages().length, thinking()]).toEqual([1, true]);
    answer({ answer: "Open the Main Hall" }); // to the earlier open, which is no longer live
    await poll();
    expect(messages()).toEqual([
      ["you", "what next?"],
      ["advisor", "Open the Main Hall"],
    ]);
    expect([thinking(), ...fieldAndSendOff()]).toEqual([false, false, false]);
    expect(document.getElementById("adv-guide")?.style.display).toBe("none");
    expect(calls.filter((c) => c.startsWith("GET"))).toEqual(["GET /api/advisor", "GET /api/advisor", "GET /api/advisor/chat", "GET /api/advisor/chat"]);
  });

  it("opened again while a turn runs that fails, it shows the error that turn's Send shows, not that no answer came", async () => {
    const TOO_OLD = "Claude Code 2.1.247 is too old for the advisor: update it with claude update, then ask again";
    let answer: (v: unknown) => void = () => {};
    serve([READY, { ...READY, asking: "what next?" }], {
      "/api/advisor/chat": [new Promise((ok) => (answer = ok))],
      "GET /api/advisor/chat": [{ history: [], asking: null, failed: { q: "what next?", error: TOO_OLD } }],
    });
    openAdvisor();
    await settle();
    (document.getElementById("chat-q") as HTMLTextAreaElement).value = "what next?";
    click("chat-send");
    closeChat();
    openAdvisor();
    await settle();
    expect(messages()).toEqual([["you", "what next?"]]);
    answer({ error: TOO_OLD }); // to the earlier open, which is no longer live
    await poll();
    expect(messages()).toEqual([
      ["you", "what next?"],
      ["error", TOO_OLD],
    ]);
    expect([thinking(), ...fieldAndSendOff()]).toEqual([false, false, false]);
  });

  it("opened again while a turn runs, a failure the server kept for another question is not shown for this one", async () => {
    serve([{ ...READY, asking: "what next?" }], {
      "GET /api/advisor/chat": [{ history: [], asking: null, failed: { q: "an older one", error: "the advisor could not answer" } }],
    });
    openAdvisor();
    await settle();
    await poll();
    expect(messages()).toEqual([
      ["you", "what next?"],
      ["error", "no answer came back: ask again"],
    ]);
  });

  it("Clear, clicked twice, empties the chat and brings Start the setup guide back", async () => {
    const history = [
      { who: "you", text: GUIDE_Q, at: "2026-12-31T10:00:00+00:00" },
      { who: "advisor", text: "Step 1: the settings.", at: "2026-12-31T10:00:09+00:00" },
    ];
    const calls = serve([{ ...READY, history }], { "DELETE /api/advisor/chat": [{ ok: true }] });
    openAdvisor();
    await settle();
    expect(document.getElementById("adv-guide")?.style.display).toBe("none");
    click("chat-clear");
    click("chat-clear");
    await settle();
    expect(calls.at(-1)).toBe("DELETE /api/advisor/chat");
    expect(messages()).toEqual([]);
    expect(document.getElementById("adv-guide")?.style.display).toBe("");
    expect([clearer().disabled, clearer().textContent, ...fieldAndSendOff()]).toEqual([true, "Clear", false, false]);
  });
});

describe("one chat box for the advisor and every agent", () => {
  const messages = () =>
    [...(document.getElementById("chat-msgs")?.children ?? [])].map((m) => [m.querySelector(".pill")?.textContent, m.children[1]?.textContent]);
  const ASK_DEV = "/api/ask?agent=dev&q=";
  const MEMORY = { mode: "recency/keyword", results: [{ kind: "output", at: "2026-12-31T10:00:00", text: "opened <b>PR</b> 12" }] };

  beforeEach(() => {
    replaceState(norm({ playbooks: [], agents: [{ id: "a1", name: "dev" }], workflows: [], tasks: [], skills: [], scripts: "", connectors: [] }));
  });

  it("the picker lists the advisor and every agent; picking an agent shows its latest work and asks it", async () => {
    const calls = serve([READY], { [ASK_DEV]: [MEMORY], "/api/reason": [{ answer: "on the cart bug", mode: "session", used: 0 }] });
    openAdvisor();
    await settle();
    const pick = document.getElementById("chat-who") as HTMLSelectElement;
    expect([...pick.options].map((o) => [o.value, o.textContent])).toEqual([
      [ADVISOR, "🧭 Advisor"],
      ["dev", "dev"],
    ]);
    pick.value = "dev";
    pick.dispatchEvent(new Event("change"));
    await settle();
    expect(document.getElementById("chat-top")?.textContent).toContain("opened <b>PR</b> 12"); // its latest work, as text
    expect(document.querySelector("#chat-top b")).toBeNull();
    expect((document.getElementById("chat-q") as HTMLTextAreaElement).placeholder).toBe("Ask dev about its work");
    (document.getElementById("chat-q") as HTMLTextAreaElement).value = "what are you on?";
    click("chat-send");
    await settle();
    expect(messages()).toEqual([
      ["you", "what are you on?"],
      ["dev", "on the cart bug"],
    ]);
    expect(fetch).toHaveBeenCalledWith("/api/reason", expect.objectContaining({ body: JSON.stringify({ agent: "dev", q: "what are you on?" }) }));
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]); // nothing went to the advisor
  });

  it("a reply that lands after the box moved on to someone else is dropped", async () => {
    let answer: (v: unknown) => void = () => {};
    serve([READY], { [ASK_DEV]: [MEMORY], "/api/reason": [new Promise((ok) => (answer = ok))] });
    openChat("dev");
    await settle();
    (document.getElementById("chat-q") as HTMLTextAreaElement).value = "still there?";
    click("chat-send");
    openAdvisor();
    await settle();
    answer({ answer: "yes", mode: "session" });
    await settle();
    expect(messages()).toEqual([]);
    expect(lines().at(-1)).toBe(ALL_SET);
  });

  it("Enter sends, Shift+Enter does not", async () => {
    const calls = serve([READY], { "/api/advisor/chat": [{ answer: "ok" }] });
    openAdvisor();
    await settle();
    const q = document.getElementById("chat-q") as HTMLTextAreaElement;
    q.value = "hi";
    q.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", shiftKey: true }));
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
    q.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
    await settle();
    expect(calls.at(-1)).toBe(`POST /api/advisor/chat ${JSON.stringify({ q: "hi" })}`);
  });

  it("the question field stays off until the advisor has said All set", async () => {
    serve([{ ...SIGNED_OUT, signingIn: true }]);
    openAdvisor();
    await settle();
    expect((document.getElementById("chat-q") as HTMLTextAreaElement).disabled).toBe(true);
    expect((document.getElementById("chat-send") as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("each agent keeps its chat", () => {
  const messages = () =>
    [...(document.getElementById("chat-msgs")?.children ?? [])].map((m) => [m.querySelector(".pill")?.textContent, m.children[1]?.textContent]);
  const AT = "2026-12-31T10:00:00+00:00";
  const MEMORY = { mode: "recency/keyword", results: [{ kind: "output", at: "2026-12-31T09:00:00", text: "opened PR 12" }] };
  const line = (who: string, text: string) => ({ who, text, at: AT });
  const chatOf = (agent: string, ...said: [string, string][]) => ({ agent, history: said.map(([who, text]) => line(who, text)), asking: null });
  const asking = (chat: object, q: string) => ({ ...chat, asking: q }); // as the server reads it while q is answered
  const SO_FAR: [string, string][] = [
    ["you", "what did you fix?"],
    ["dev", "the <b>null</b> check"],
  ];
  const DEV_SO_FAR = chatOf("dev", ...SO_FAR);
  const chatCalls = () => vi.mocked(fetch).mock.calls.map(([url]) => url).filter((u) => typeof u === "string" && u.startsWith("/api/chat"));

  function ask(text: string): void {
    (document.getElementById("chat-q") as HTMLTextAreaElement).value = text;
    click("chat-send");
  }

  beforeEach(() => {
    const agents = [
      { id: "a1", name: "dev" },
      { id: "a2", name: "ops" },
    ];
    replaceState(norm({ playbooks: [], agents, workflows: [], tasks: [], skills: [], scripts: "", connectors: [] }));
  });

  it("opening an agent shows its chat so far, oldest first, below its latest work, and a new question goes below it", async () => {
    serve([READY], {
      "/api/ask?agent=dev&q=": [MEMORY],
      "/api/chat?agent=dev": [DEV_SO_FAR],
      "/api/reason": [{ answer: "the cart total", mode: "session", used: 0 }],
    });
    openChat("dev");
    await settle();
    expect(document.getElementById("chat-top")?.textContent).toContain("opened PR 12"); // its latest work, still on top
    expect(messages()).toEqual(SO_FAR);
    expect(document.querySelector("#chat-msgs b")).toBeNull(); // as text
    ask("and the second one?");
    await settle();
    expect(messages().slice(2)).toEqual([
      ["you", "and the second one?"],
      ["dev", "the cart total"],
    ]);
    expect(chatCalls()).toEqual(["/api/chat?agent=dev"]);
  });

  it("the question field stays off until its chat so far is in, so nothing asked lands above it", async () => {
    let loaded: (v: unknown) => void = () => {};
    serve([READY], { "/api/ask?agent=dev&q=": [MEMORY], "/api/chat?agent=dev": [new Promise((ok) => (loaded = ok))] });
    openChat("dev");
    await settle();
    const send = document.getElementById("chat-send") as HTMLButtonElement;
    expect([send.disabled, (document.getElementById("chat-q") as HTMLTextAreaElement).disabled]).toEqual([true, true]);
    expect((document.getElementById("chat-q") as HTMLTextAreaElement).placeholder).toBe("Ask dev about its work");
    loaded(DEV_SO_FAR);
    await settle();
    expect(send.disabled).toBe(false);
    expect(messages()).toHaveLength(2);
  });

  it("reopening the same agent shows the same chat with what was asked since", async () => {
    const asked: [string, string][] = [
      ["you", "and the second one?"],
      ["dev", "the cart total"],
    ];
    serve([READY], {
      "/api/ask?agent=dev&q=": [MEMORY, MEMORY],
      "/api/chat?agent=dev": [DEV_SO_FAR, chatOf("dev", ...SO_FAR, ...asked)],
      "/api/reason": [{ answer: "the cart total", mode: "session", used: 0 }],
    });
    openChat("dev");
    await settle();
    ask("and the second one?");
    await settle();
    closeChat();
    openChat("dev");
    await settle();
    expect(messages()).toEqual([...SO_FAR, ...asked]);
    expect(chatCalls()).toEqual(["/api/chat?agent=dev", "/api/chat?agent=dev"]); // read again, not kept in the page
  });

  it("switching agents shows only that agent's chat, and the advisor only its own", async () => {
    const setup = [line("you", GUIDE_Q), line("advisor", "Step 1: the settings.")];
    serve([{ ...READY, history: setup }], {
      "/api/ask?agent=dev&q=": [MEMORY],
      "/api/chat?agent=dev": [DEV_SO_FAR],
      "/api/ask?agent=ops&q=": [MEMORY],
      "/api/chat?agent=ops": [chatOf("ops", ["you", "anything paging?"], ["ops", "all quiet"])],
    });
    const pick = () => document.getElementById("chat-who") as HTMLSelectElement;
    openChat("dev");
    await settle();
    pick().value = "ops";
    pick().dispatchEvent(new Event("change"));
    await settle();
    expect(messages()).toEqual([
      ["you", "anything paging?"],
      ["ops", "all quiet"],
    ]);
    pick().value = ADVISOR;
    pick().dispatchEvent(new Event("change"));
    await settle();
    expect(lines().at(-1)).toBe(ALL_SET);
    expect(messages()).toEqual([
      ["you", GUIDE_Q],
      ["advisor", "Step 1: the settings."],
    ]);
    expect(chatCalls()).toEqual(["/api/chat?agent=dev", "/api/chat?agent=ops"]); // the advisor's comes with its status
  });

  it("a chat that lands after the box moved on to another agent is dropped", async () => {
    let late: (v: unknown) => void = () => {};
    serve([READY], {
      "/api/ask?agent=dev&q=": [MEMORY],
      "/api/chat?agent=dev": [new Promise((ok) => (late = ok))],
      "/api/ask?agent=ops&q=": [MEMORY],
      "/api/chat?agent=ops": [chatOf("ops", ["you", "anything paging?"], ["ops", "all quiet"])],
    });
    openChat("dev");
    openChat("ops");
    await settle();
    late(DEV_SO_FAR);
    await settle();
    expect(messages()).toEqual([
      ["you", "anything paging?"],
      ["ops", "all quiet"],
    ]);
    expect((document.getElementById("chat-q") as HTMLTextAreaElement).placeholder).toBe("Ask ops about its work");
  });

  it("with no server the chat so far is empty and a question still says so", async () => {
    serve([READY]); // nothing answers the agent's routes
    openChat("dev");
    await settle();
    expect(messages()).toEqual([]);
    ask("hello?");
    await settle();
    expect(messages()).toEqual([
      ["you", "hello?"],
      ["error", "needs the local server (ai-fact serve)"],
    ]);
  });

  it("back on an agent before its answer: the question and thinking… show, Send is off, and the answer lands once", async () => {
    let answer: (v: unknown) => void = () => {};
    const pair: [string, string][] = [
      ["you", "hello?"],
      ["dev", "the cart total"],
    ];
    serve([READY], {
      "/api/ask?agent=dev&q=": [MEMORY, MEMORY],
      "/api/chat?agent=dev": [chatOf("dev"), asking(chatOf("dev"), "hello?"), asking(chatOf("dev"), "hello?"), chatOf("dev", ...pair)],
      "/api/ask?agent=ops&q=": [MEMORY],
      "/api/chat?agent=ops": [chatOf("ops")],
      "/api/reason": [new Promise((ok) => (answer = ok))],
    });
    openChat("dev");
    await settle();
    ask("hello?");
    openChat("ops");
    await settle();
    openChat("dev");
    await settle();
    expect(messages()).toEqual([["you", "hello?"]]);
    expect([thinking(), ...fieldAndSendOff()]).toEqual([true, true, true]);
    await poll(); // still answering
    expect([messages().length, thinking()]).toEqual([1, true]);
    answer({ answer: "the cart total", mode: "session", used: 0 }); // to the first open, which is no longer live
    await poll();
    expect(messages()).toEqual(pair);
    expect([thinking(), ...fieldAndSendOff()]).toEqual([false, false, false]);
    expect(chatCalls()).toEqual(["/api/chat?agent=dev", "/api/chat?agent=ops", ...Array<string>(3).fill("/api/chat?agent=dev")]);
  });

  it("opened fresh, as after a reload, while its agent still answers, it shows the question, then the answer", async () => {
    const q: [string, string] = ["you", "and the second one?"];
    serve([READY], {
      "/api/ask?agent=dev&q=": [MEMORY],
      "/api/chat?agent=dev": [asking(DEV_SO_FAR, q[1]), chatOf("dev", ...SO_FAR, q, ["dev", "the cart total"])],
    });
    openChat("dev");
    await settle();
    expect(messages()).toEqual([...SO_FAR, q]);
    expect([thinking(), ...fieldAndSendOff()]).toEqual([true, true, true]);
    await poll();
    expect(messages()).toEqual([...SO_FAR, q, ["dev", "the cart total"]]);
    expect([thinking(), ...fieldAndSendOff()]).toEqual([false, false, false]);
  });

  it("a question whose answer never went into the chat stays, with an error, once it is over", async () => {
    serve([READY], { "/api/ask?agent=dev&q=": [MEMORY], "/api/chat?agent=dev": [asking(DEV_SO_FAR, "and then?"), DEV_SO_FAR] });
    openChat("dev");
    await settle();
    await poll();
    expect(messages()).toEqual([...SO_FAR, ["you", "and then?"], ["error", "no answer came back: ask again"]]);
    expect([thinking(), ...fieldAndSendOff()]).toEqual([false, false, false]);
  });

  it("a read that fails while it waits is made again; closing the box stops them", async () => {
    let fail: (e: Error) => void = () => {};
    serve([READY], {
      "/api/ask?agent=dev&q=": [MEMORY],
      "/api/chat?agent=dev": [asking(DEV_SO_FAR, "and then?"), new Promise((_, no) => (fail = no)), asking(DEV_SO_FAR, "and then?")],
    });
    openChat("dev");
    await settle();
    await poll();
    fail(new Error("server restarting"));
    await settle();
    expect([messages().length, thinking()]).toEqual([3, true]);
    await poll();
    expect(chatCalls()).toHaveLength(3);
    closeChat();
    await poll();
    await poll();
    expect(chatCalls()).toHaveLength(3);
  });

  const deletes = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === "DELETE").map(([url]) => url);

  it("Clear asks for a second click, then empties the chat; its latest work stays", async () => {
    serve([READY], { "/api/ask?agent=dev&q=": [MEMORY], "/api/chat?agent=dev": [DEV_SO_FAR], "DELETE /api/chat?agent=dev": [{ ok: true }] });
    openChat("dev");
    await settle();
    expect([clearer().disabled, clearer().textContent]).toEqual([false, "Clear"]);
    click("chat-clear");
    expect([clearer().textContent, deletes()]).toEqual(["Clear? Click again", []]);
    click("chat-clear");
    expect([clearer().disabled, ...fieldAndSendOff()]).toEqual([true, false, true]); // while it clears
    await settle();
    expect(deletes()).toEqual(["/api/chat?agent=dev"]);
    expect(messages()).toEqual([]);
    expect(document.getElementById("chat-top")?.textContent).toContain("opened PR 12");
    expect([clearer().disabled, clearer().textContent, ...fieldAndSendOff()]).toEqual([true, "Clear", false, false]);
  });

  it("an armed Clear goes back after 3 seconds, and a click then only arms it again", async () => {
    serve([READY], { "/api/ask?agent=dev&q=": [MEMORY], "/api/chat?agent=dev": [DEV_SO_FAR] });
    openChat("dev");
    await settle();
    click("chat-clear");
    await vi.advanceTimersByTimeAsync(2999);
    expect(clearer().textContent).toBe("Clear? Click again");
    await vi.advanceTimersByTimeAsync(1);
    expect(clearer().textContent).toBe("Clear");
    click("chat-clear");
    expect([clearer().textContent, deletes(), messages()]).toEqual(["Clear? Click again", [], SO_FAR]);
  });

  it("Clear is off while the chat is empty, while a question is answered, and while one asked earlier is", async () => {
    let answer: (v: unknown) => void = () => {};
    const pair: [string, string][] = [
      ["you", "hello?"],
      ["dev", "the cart total"],
    ];
    serve([READY], {
      "/api/ask?agent=dev&q=": [MEMORY, MEMORY],
      "/api/chat?agent=dev": [chatOf("dev"), asking(chatOf("dev", ...pair), "and then?"), chatOf("dev", ...pair, ["you", "and then?"], ["dev", "done"])],
      "/api/reason": [new Promise((ok) => (answer = ok))],
    });
    openChat("dev");
    await settle();
    expect(clearer().disabled).toBe(true); // nothing to clear
    ask("hello?");
    expect(clearer().disabled).toBe(true);
    answer({ answer: "the cart total", mode: "session", used: 0 });
    await settle();
    expect(clearer().disabled).toBe(false);
    click("chat-clear"); // armed, then a question: it goes back, and off
    ask("and then?");
    expect([clearer().disabled, clearer().textContent]).toEqual([true, "Clear"]);
    closeChat();
    openChat("dev"); // before that answer
    await settle();
    expect([thinking(), clearer().disabled]).toEqual([true, true]);
    await poll();
    expect([thinking(), clearer().disabled, deletes()]).toEqual([false, false, []]);
  });

  it("a 409 keeps the chat and shows why; with no server it says so", async () => {
    const busy = "dev is still answering the last question";
    serve([READY], { "/api/ask?agent=dev&q=": [MEMORY], "/api/chat?agent=dev": [DEV_SO_FAR], "DELETE /api/chat?agent=dev": [{ error: busy }] });
    openChat("dev");
    await settle();
    click("chat-clear");
    click("chat-clear");
    await settle();
    expect(messages()).toEqual([...SO_FAR, ["error", busy]]);
    expect([clearer().disabled, clearer().textContent, ...fieldAndSendOff()]).toEqual([false, "Clear", false, false]);
    click("chat-clear");
    click("chat-clear"); // nothing answers it now
    await settle();
    expect(messages()).toEqual([...SO_FAR, ["error", busy], ["error", "needs the local server (ai-fact serve)"]]);
  });

  it("a clear that lands after the box moved on to another agent leaves that agent's chat alone", async () => {
    let cleared: (v: unknown) => void = () => {};
    const ops: [string, string][] = [
      ["you", "anything paging?"],
      ["ops", "all quiet"],
    ];
    serve([READY], {
      "/api/ask?agent=dev&q=": [MEMORY],
      "/api/chat?agent=dev": [DEV_SO_FAR],
      "/api/ask?agent=ops&q=": [MEMORY],
      "/api/chat?agent=ops": [chatOf("ops", ...ops)],
      "DELETE /api/chat?agent=dev": [new Promise((ok) => (cleared = ok))],
    });
    openChat("dev");
    await settle();
    click("chat-clear");
    click("chat-clear");
    openChat("ops");
    await settle();
    cleared({ ok: true });
    await settle();
    expect(messages()).toEqual(ops);
    expect([clearer().disabled, ...fieldAndSendOff()]).toEqual([false, false, false]);
  });
});
