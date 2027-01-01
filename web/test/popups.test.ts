import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DOCK_KEY, OLD_DOCK_KEY, dockResume } from "../src/logs";
import { openExport } from "../src/popups/export";
import { openTasks } from "../src/popups/tasks";
import { paintCity } from "../src/screens/city";
import { app, norm, replaceState, state } from "../src/state";
import { syncTasks } from "../src/tasks";

vi.mock("../src/city", () => ({ city3d: () => ({ resetView() {}, dispose() {} }) })); // jsdom has no WebGL

const SHELL = readFileSync("index.html", "utf8").match(/<body>([\s\S]*)<script/)?.[1] ?? "";
const replies = (byUrl: Record<string, unknown>) =>
  vi.fn((url: string) => {
    const key = Object.keys(byUrl).find((u) => url.startsWith(u));
    return key ? Promise.resolve(new Response(JSON.stringify(byUrl[key]))) : Promise.reject(new Error("offline"));
  });
const flush = () => new Promise((r) => setTimeout(r, 0));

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
      tasks: [{ id: "t1", ticket: "PROJ-12 the crash", wfId: "f1", status: "queued" }],
      skills: [],
      scripts: "ai-fact connector",
      connectors: [],
    }),
  );
  vi.stubGlobal("fetch", replies({}));
  paintCity();
});

const openTheTask = () => {
  openTasks();
  (document.querySelector(".tk-row") as HTMLElement).click();
};

describe("a task's ticket link", () => {
  it("no link base: the ticket is plain text", () => {
    openTheTask();
    expect(document.getElementById("tk-link")).toBeNull();
    expect(document.getElementById("city-form-card")?.textContent).toContain("PROJ-12 the crash");
  });

  it("an http(s) link base: the ticket links to it plus the key", () => {
    state.trackerBase = "https://tracker.example/browse/";
    openTheTask();
    expect((document.getElementById("tk-link") as HTMLAnchorElement).href).toBe("https://tracker.example/browse/PROJ-12");
  });

  it("any other link base is not a link", () => {
    state.trackerBase = "javascript:alert(1)//";
    openTheTask();
    expect(document.getElementById("tk-link")).toBeNull();
  });
});

describe("Export & run settings", () => {
  it("the connector command and the ticket link base save to the state", () => {
    openExport();
    const set = (id: string, v: string) => {
      const el = document.getElementById(id) as HTMLInputElement;
      el.value = v;
      el.dispatchEvent(new Event("change"));
    };
    set("exp-tracker", " https://tracker.example/browse/ ");
    set("exp-scripts", "/opt/ai-fact connector");
    expect(state.trackerBase).toBe("https://tracker.example/browse/");
    expect(state.scripts).toBe("/opt/ai-fact connector");
    expect(JSON.parse(localStorage.getItem("ai-fact") as string)).toMatchObject({ trackerBase: "https://tracker.example/browse/" });
  });

  it("the time zone saves to the state, and the files shown say it", () => {
    openExport();
    expect(document.querySelector(".exp pre")?.textContent).not.toContain("Times in");
    const el = document.getElementById("exp-tz") as HTMLInputElement;
    el.value = " UTC ";
    el.dispatchEvent(new Event("change"));
    expect(state.timeZone).toBe("UTC");
    expect(JSON.parse(localStorage.getItem("ai-fact") as string)).toMatchObject({ timeZone: "UTC" });
    expect((document.getElementById("exp-tz") as HTMLInputElement).value).toBe("UTC");
    expect(document.querySelector(".exp pre")?.textContent).toContain("Times in UTC.");
  });
});

describe("task status", () => {
  it("follows the run's result, and a run from before this start is ignored", async () => {
    const t = state.tasks[0];
    t.status = "running";
    t.started = Date.parse("2026-12-31T10:00:00Z");
    vi.stubGlobal(
      "fetch",
      replies({
        "/api/runs": [
          { slug: "fix-it", key: "PROJ-12", status: "failed", at: "2026-12-31T09:00:00Z" },
          { slug: "fix-it", key: "PROJ-12", status: "done", at: "2026-12-31T10:05:00Z" },
        ],
        "/api/progress": {},
      }),
    );
    const changed = vi.fn();
    syncTasks(changed);
    await flush();
    expect(t.status).toBe("done");
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("a ticket still on the line reads as running; needs-you stays until you change it", async () => {
    vi.stubGlobal("fetch", replies({ "/api/runs": [], "/api/progress": { "fix-it::PROJ-12": { status: "waiting" } } }));
    syncTasks();
    await flush();
    expect(state.tasks[0].status).toBe("running");
    state.tasks[0].status = "needs-you";
    syncTasks();
    await flush();
    expect(state.tasks[0].status).toBe("needs-you");
  });
});

describe("the log in the corner", () => {
  it("after a reload, shows the finished run saved under the old key", async () => {
    localStorage.setItem(OLD_DOCK_KEY, "playbook-miner");
    vi.stubGlobal("fetch", replies({ "/api/log": { log: "=== end: done ===", running: false } }));
    await dockResume();
    await flush();
    expect(localStorage.getItem(DOCK_KEY)).toBe("playbook-miner");
    expect(localStorage.getItem(OLD_DOCK_KEY)).toBeNull();
    expect(document.getElementById("run-dock")?.style.display).toBe("block");
    expect(document.getElementById("rd-st")?.textContent).toBe("✓ Discovery done");
  });

  it("nothing saved and nothing running: no corner log", async () => {
    vi.stubGlobal("fetch", replies({ "/api/log": { log: "", running: false } }));
    await dockResume();
    expect(document.getElementById("run-dock")?.style.display).toBe("none");
  });
});
