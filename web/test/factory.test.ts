import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { paintFactory } from "../src/screens/factory";
import { app, norm, replaceState, state } from "../src/state";

// jsdom has no WebGL: a scene that hands the test the screen's click-an-agent handler
const scene = vi.hoisted(() => ({ pick: undefined as ((who: string) => void) | undefined }));
vi.mock("../src/factory", () => ({
  factory3d: (_mount: HTMLElement, _w: unknown, onPick: (who: string) => void) => {
    scene.pick = onPick;
    return { setStep() {}, setSteps() {}, meet() {}, asking() {}, stepCount: 1, resetView() {}, dispose() {} };
  },
}));

const SHELL = readFileSync("index.html", "utf8").match(/<body>([\s\S]*)<script/)?.[1] ?? "";

beforeEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  document.body.innerHTML = SHELL;
  app.server = true;
  replaceState(
    norm({
      playbooks: [],
      agents: [{ id: "a1", name: "dev" }],
      workflows: [{ id: "f1", name: "Fix It", steps: [{ who: "a1", do: "fix" }] }],
      tasks: [],
      skills: [],
      scripts: "ai-fact connector",
      connectors: [],
    }),
  );
});

/** Click dev, ask it a question in the chat box, and return the reply's message once it is in. */
async function ask(reply: object): Promise<HTMLElement> {
  const noMemory = { mode: "recency/keyword", agent: "dev", results: [] },
    noChat = { agent: "dev", history: [] };
  const answer = (url: string) => (url === "/api/reason" ? reply : url.startsWith("/api/chat?") ? noChat : noMemory);
  const fetch = vi.fn((url: string) => Promise.resolve(new Response(JSON.stringify(answer(url)))));
  vi.stubGlobal("fetch", fetch);
  paintFactory();
  scene.pick?.("a1");
  expect(document.getElementById("chat")?.style.display).toBe("flex");
  expect((document.getElementById("chat-who") as HTMLSelectElement).value).toBe("dev");
  await vi.waitFor(() => expect(document.getElementById("chat-top")?.textContent).toContain("has no memory yet")); // shown on the click
  (document.getElementById("chat-q") as HTMLTextAreaElement).value = "what are you on?";
  (document.getElementById("chat-send") as HTMLElement).click();
  const msgs = document.getElementById("chat-msgs") as HTMLElement;
  await vi.waitFor(() => expect(msgs.children).toHaveLength(2)); // the question, then the reply
  expect(fetch).toHaveBeenLastCalledWith("/api/reason", expect.objectContaining({ body: JSON.stringify({ agent: "dev", q: "what are you on?" }) }));
  return msgs.lastElementChild as HTMLElement;
}

describe("the building's markup", () => {
  it("has a space between each two attributes, as HTML asks: a parser need not read the second one", () => {
    const real = Object.getOwnPropertyDescriptor(Element.prototype, "innerHTML")!;
    const set: string[] = [];
    const spy = vi.spyOn(Element.prototype, "innerHTML", "set").mockImplementation(function (this: Element, html: string) {
      set.push(html);
      real.set!.call(this, html);
    });
    try {
      vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("{}"))));
      paintFactory();
    } finally {
      spy.mockRestore();
    }
    const markup = set.join("\n");
    expect(markup).toContain('id="fac-controls"');
    expect(markup.match(/="[^"]*"[^\s/>]/g)).toBeNull(); // a quoted value, then at once more than a space, / or >
  });
});

describe("the tasks in a building", () => {
  it("a moved task shows where it went", () => {
    state.tasks = [
      { id: "t1", ticket: "PROJ-12", wfId: "f1", status: "moved", movedTo: "Review It" },
      { id: "t2", ticket: "PROJ-13", wfId: "f1", status: "done" },
    ];
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("offline"))));
    paintFactory();
    const pills = [...document.querySelectorAll("#fac-queue .pill")].map((p) => p.textContent);
    expect(pills).toEqual(["PROJ-12 · moved → Review It", "PROJ-13 · Done"]);
  });
});

describe("asking an agent in its building, in the chat box", () => {
  it("an answer from a copy of its Claude Code session says so", async () => {
    const out = await ask({ agent: "dev", answer: "fixing the cart total", used: 0, mode: "session" });
    expect(out.querySelector(".pill")?.textContent).toBe("dev");
    expect(out.children[1]?.textContent).toBe("fixing the cart total");
    expect(out.querySelector(".hint")?.textContent).toBe("answered from its Claude Code session (a copy, so its work goes on)");
  });

  it("an answer from its memory says so, and how many memories it used", async () => {
    const out = await ask({ agent: "dev", answer: "it fixed the null check", used: 2, mode: "memory" });
    expect(out.children[1]?.textContent).toBe("it fixed the null check");
    expect(out.querySelector(".hint")?.textContent).toBe("answered from its memory (reasoned from 2 memories)");
  });

  it("an error shows the error and no line about where an answer came from", async () => {
    const out = await ask({ error: "agent and question required" });
    expect(out.querySelector(".pill")?.textContent).toBe("error");
    expect(out.children[1]?.textContent).toBe("agent and question required");
    expect(out.querySelector(".hint")).toBeNull();
  });
});

describe("a click on a step with no agent to ask", () => {
  it.each([
    ["human", "that's a human step — that's you"],
    ["gone", "this step has no agent — pick one in the workflow"],
  ])("a %s step says why, and opens no chat", (who, said) => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("offline"))));
    paintFactory();
    scene.pick?.(who);
    expect(document.getElementById("chat")).toBeNull();
    expect(document.body.textContent).toContain(said);
  });
});
