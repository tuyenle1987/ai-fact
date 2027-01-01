import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { paintFactory } from "../src/screens/factory";
import { app, norm, replaceState, state } from "../src/state";

// jsdom has no WebGL: a scene that hands the test the screen's click-an-agent handler
const scene = vi.hoisted(() => ({ pick: undefined as ((who: string) => void) | undefined }));
vi.mock("../src/factory", () => ({
  factory3d: (_mount: HTMLElement, _w: unknown, onPick: (who: string) => void) => {
    scene.pick = onPick;
    return { setStep() {}, setSteps() {}, meet() {}, stepCount: 1, resetView() {}, dispose() {} };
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

/** Click dev, ask it a question, and return what the panel shows once the reply is in. */
async function ask(reply: object): Promise<HTMLElement> {
  const noMemory = { mode: "recency/keyword", agent: "dev", results: [] };
  const fetch = vi.fn((url: string) => Promise.resolve(new Response(JSON.stringify(url === "/api/reason" ? reply : noMemory))));
  vi.stubGlobal("fetch", fetch);
  paintFactory();
  scene.pick?.("a1");
  const out = document.getElementById("fac-ask-out") as HTMLElement;
  await vi.waitFor(() => expect(out.textContent).toContain("has no memory yet")); // its memory, shown on the click
  (document.getElementById("fac-ask-q") as HTMLInputElement).value = "what are you on?";
  (document.getElementById("fac-ask-reason") as HTMLElement).click();
  await vi.waitFor(() => expect(out.textContent).not.toContain("thinking")); // the reply is in
  expect(fetch).toHaveBeenLastCalledWith("/api/reason", expect.objectContaining({ body: JSON.stringify({ agent: "dev", q: "what are you on?" }) }));
  return out;
}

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

describe("asking an agent in its building", () => {
  it("an answer from a copy of its Claude Code session says so", async () => {
    const out = await ask({ agent: "dev", answer: "fixing the cart total", used: 0, mode: "session" });
    expect(out.firstElementChild?.textContent).toBe("fixing the cart total");
    expect(out.querySelector(".hint")?.textContent).toBe("answered from its Claude Code session (a copy, so its work goes on)");
  });

  it("an answer from its memory says so, and how many memories it used", async () => {
    const out = await ask({ agent: "dev", answer: "it fixed the null check", used: 2, mode: "memory" });
    expect(out.firstElementChild?.textContent).toBe("it fixed the null check");
    expect(out.querySelector(".hint")?.textContent).toBe("answered from its memory (reasoned from 2 memories)");
  });

  it("an error shows the error and no line about where an answer came from", async () => {
    const out = await ask({ error: "agent and question required" });
    expect(out.firstElementChild?.textContent).toBe("agent and question required");
    expect(out.querySelector(".hint")).toBeNull();
  });
});
