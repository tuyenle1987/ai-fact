import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CityAsk } from "../src/city";
import type { StepAsk } from "../src/factory";
import { paintCity } from "../src/screens/city";
import { paintFactory } from "../src/screens/factory";
import { app, norm, replaceState, state } from "../src/state";
import { ui } from "../src/ui";

// jsdom has no WebGL: scenes that keep each "?" a screen asks them to draw
const drawn = vi.hoisted(() => ({ factory: [] as StepAsk[][], city: [] as CityAsk[][] }));
vi.mock("../src/factory", () => ({
  factory3d: () => ({
    setStep() {},
    setSteps() {},
    meet() {},
    asking: (a: StepAsk[]) => drawn.factory.push(a),
    stepCount: 1,
    resetView() {},
    dispose() {},
  }),
}));
vi.mock("../src/city", () => ({ city3d: () => ({ asking: (a: CityAsk[]) => drawn.city.push(a), resetView() {}, dispose() {} }) }));

const SHELL = readFileSync("index.html", "utf8").match(/<body>([\s\S]*)<script/)?.[1] ?? "";
const WAITS = { slug: "fix-it", key: "PROJ-12", status: "needs-you" };

beforeEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  document.body.innerHTML = SHELL;
  app.server = true;
  drawn.factory.length = 0;
  drawn.city.length = 0;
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

afterEach(() => {
  vi.useRealTimers();
});

/** Answers each API path as byPath holds it at the call; any other path gets {} (/api/runs gets []). The first call
 * to each path in slowFirst answers 100 ms late. */
function serve(byPath: Record<string, unknown>, slowFirst: string[] = []) {
  const called = new Set<string>();
  const fetch = vi.fn((url: string) => {
    const path = url.split("?")[0],
      late = slowFirst.includes(path) && !called.has(path),
      answer = () => new Response(JSON.stringify(byPath[path] ?? (path === "/api/runs" ? [] : {})));
    called.add(path);
    return late ? new Promise<Response>((r) => setTimeout(() => r(answer()), 100)) : Promise.resolve(answer());
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
const el = (id: string): HTMLElement => document.getElementById(id) as HTMLElement;
const settle = (ms = 30): Promise<void> => new Promise((r) => setTimeout(r, ms));
const last = <T>(a: T[][]): T[] => a[a.length - 1] ?? [];
/** The steps the building's last draw put a "?" at. */
const steps = (): number[] => last(drawn.factory).map((a) => a.step);
/** Where the city's last draw put each "?": a building, and the agent there (none: over the building). */
const spots = () => last(drawn.city).map(({ wf, agent }) => ({ wf, agent }));
/** PROJ-12 stopped at Fix It's step 2, a person's step. */
function atHumanStep(status = "needs-you") {
  state.workflows[0].steps = [
    { who: "a1", do: "fix" },
    { who: "human", do: "approve the release" },
  ];
  state.tasks = [{ id: "t1", ticket: "PROJ-12", wfId: "f1", status }];
  return { "/api/progress": { "fix-it::PROJ-12": { ...WAITS, step: 2, who: "human" } } };
}
const saved = (fetch: ReturnType<typeof serve>) =>
  vi.waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/state", expect.objectContaining({ method: "POST" })));
/** Task id's pop-up is open over the city, where it continues. */
function taskOpen(id: string): void {
  expect(el("city-form").style.display).toBe("flex");
  expect(el("city-form-card").dataset.task).toBe(id);
  expect(el("tk-go").textContent).toBe("▶ Continue");
}

describe('the "?" in a building', () => {
  it("a person's step gets a ? over its figure, and a click on it opens the task over the city", async () => {
    const paint = ui.paint,
      tab = ui.tab;
    ui.paint = () => (ui.tab === "city" ? paintCity() : paintFactory());
    try {
      serve(atHumanStep());
      paintFactory();
      await vi.waitFor(() => expect(steps()).toEqual([1]));
      last(drawn.factory)[0].open();
      expect(ui.tab).toBe("city");
      taskOpen("t1");
    } finally {
      ui.paint = paint;
      ui.tab = tab;
    }
  });

  it("an agent's stop gets its ? at the step it stopped at", async () => {
    state.tasks = [{ id: "t1", ticket: "PROJ-12", wfId: "f1", status: "needs-you" }];
    serve({ "/api/progress": { "fix-it::PROJ-12": { ...WAITS, step: 1, who: "dev" } } });
    paintFactory();
    await vi.waitFor(() => expect(steps()).toEqual([0]));
  });

  it("no ? for a task that does not wait, one in another building, or one whose step is not on record", async () => {
    state.workflows.push({ id: "f2", name: "Ship It", steps: [{ who: "a1", do: "ship" }] });
    state.tasks = [
      { id: "t1", ticket: "PROJ-12", wfId: "f1", status: "done" }, // its last progress line is an old stop
      { id: "t2", ticket: "PROJ-13", wfId: "f2", status: "needs-you" },
      { id: "t3", ticket: "PROJ-14", wfId: "f1", status: "needs-you" }, // its last progress line is not a stop
    ];
    const fetch = serve({
      "/api/progress": {
        "fix-it::PROJ-12": { ...WAITS, step: 1, who: "dev" },
        "ship-it::PROJ-13": { slug: "ship-it", key: "PROJ-13", status: "needs-you", step: 1, who: "dev" },
        "fix-it::PROJ-14": { slug: "fix-it", key: "PROJ-14", status: "running", step: 1, who: "dev" },
      },
    });
    paintFactory();
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/progress"));
    await settle();
    expect(drawn.factory.length).toBeGreaterThan(0);
    expect(drawn.factory.flat()).toEqual([]);
  });

  it("a task continued from a terminal that stops at a later step gets its ? moved within 15 seconds", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const prog: Record<string, object> = { "fix-it::PROJ-12": { ...WAITS, step: 1, who: "dev" } };
    atHumanStep();
    serve({ "/api/progress": prog });
    paintFactory();
    await vi.waitFor(() => expect(steps()).toEqual([0]));
    prog["fix-it::PROJ-12"] = { ...WAITS, step: 2, who: "human" }; // the page's status stays needs-you all along
    vi.advanceTimersByTime(15_000);
    await vi.waitFor(() => expect(steps()).toEqual([1]));
  });

  it("a task that went on and stopped again between two checks gets its ? moved within a second", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const prog: Record<string, object> = { "fix-it::PROJ-12": { ...WAITS, step: 1, who: "dev" } };
    atHumanStep();
    serve({ "/api/progress": prog });
    paintFactory();
    await vi.waitFor(() => expect(steps()).toEqual([0]));
    prog["fix-it::PROJ-12"] = { ...WAITS, step: 2, who: "human" };
    state.tasks[0].at = "later"; // what a status change sets: it left needs-you and came back between two ticks
    vi.advanceTimersByTime(1000);
    await vi.waitFor(() => expect(steps()).toEqual([1]));
  });

  it("a task the server says went on gets no ?, even when the draw that read the old status comes back last", async () => {
    state.tasks = [{ id: "t1", ticket: "PROJ-12", wfId: "f1", status: "needs-you", started: Date.parse("2027-01-01T10:00:00Z") }];
    const fetch = serve(
      {
        "/api/runs": [
          { slug: "fix-it", key: "PROJ-12", status: "needs-you", at: "2027-01-01T10:05:00Z" },
          { slug: "fix-it", key: "PROJ-12", status: "done", at: "2027-01-01T10:20:00Z" },
        ],
        "/api/progress": { "fix-it::PROJ-12": { ...WAITS, step: 1, who: "dev" } },
      },
      ["/api/progress"], // the first draw asks for it first, and waits
    );
    paintFactory();
    await vi.waitFor(() => expect(state.tasks[0].status).toBe("done"));
    await settle(150);
    expect(drawn.factory.flat()).toEqual([]);
    await saved(fetch);
  });
});

describe('the "?" in the city', () => {
  it("each waiting task gets a ? over the agent that stopped it, or over its building when no agent stands for it", async () => {
    const at = atHumanStep();
    state.workflows.push({ id: "f2", name: "Ship It", steps: [{ who: "a1", do: "ship" }] });
    state.tasks.push(
      { id: "t2", ticket: "PROJ-13", wfId: "f2", status: "needs-you" },
      { id: "t3", ticket: "PROJ-14", wfId: "f1", status: "done" },
      { id: "t4", ticket: "PROJ-15", wfId: "f2", status: "needs-you" }, // set by hand: no stop on record
    );
    serve({
      "/api/progress": {
        ...at["/api/progress"],
        "ship-it::PROJ-13": { slug: "ship-it", key: "PROJ-13", status: "needs-you", step: 1, who: "dev" },
      },
    });
    paintCity();
    await vi.waitFor(() =>
      expect(spots()).toEqual([
        { wf: "f1", agent: "human" },
        { wf: "f2", agent: "a1" },
        { wf: "f2", agent: undefined },
      ]),
    );
  });

  it("a click on a ? opens that task over the city", async () => {
    serve(atHumanStep());
    paintCity();
    await vi.waitFor(() => expect(spots()).toHaveLength(1));
    last(drawn.city)[0].open();
    taskOpen("t1");
  });

  it("a task that stops while you are in the city gets its ? within 15 seconds", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const runs: object[] = [],
      fetch = serve({ ...atHumanStep("running"), "/api/runs": runs });
    paintCity();
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/runs"));
    await settle();
    expect(drawn.city.flat()).toEqual([]);
    runs.push({ slug: "fix-it", key: "PROJ-12", status: "needs-you", at: "2027-01-01T10:05:00Z" });
    vi.advanceTimersByTime(15_000);
    await vi.waitFor(() => expect(spots()).toEqual([{ wf: "f1", agent: "human" }]));
    await saved(fetch);
  });

  it("a status the page changes takes the ? off within a second, as ▶ Continue does, and a new stop brings it back", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    serve(atHumanStep());
    paintCity();
    await vi.waitFor(() => expect(spots()).toHaveLength(1));
    Object.assign(state.tasks[0], { status: "running", started: 1, at: "later" }); // what startTask sets
    vi.advanceTimersByTime(1000);
    expect(spots()).toEqual([]);
    Object.assign(state.tasks[0], { status: "needs-you", at: "later still" }); // it stopped again
    vi.advanceTimersByTime(1000);
    await vi.waitFor(() => expect(spots()).toHaveLength(1));
  });

  it("stops checking once the city is gone", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const fetch = serve({});
    paintCity();
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/runs"));
    el("main").innerHTML = ""; // another screen took its place
    const before = fetch.mock.calls.length;
    vi.advanceTimersByTime(30_000);
    await settle();
    expect(fetch.mock.calls.length).toBe(before);
  });
});
