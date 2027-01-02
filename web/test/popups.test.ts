import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DOCK_KEY, OLD_DOCK_KEY, dockResume } from "../src/logs";
import { openForm } from "../src/popups/agents";
import { openExport } from "../src/popups/export";
import { openPlaybooks } from "../src/popups/playbooks";
import { openTasks } from "../src/popups/tasks";
import { openWorkflows } from "../src/popups/workflows";
import { paintCity } from "../src/screens/city";
import { app, norm, replaceState, state } from "../src/state";
import { startTask, syncTasks } from "../src/tasks";

vi.mock("../src/city", () => ({ city3d: () => ({ asking() {}, resetView() {}, dispose() {} }) })); // jsdom has no WebGL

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

describe("an agent's name in its form", () => {
  const saveAs = (typed: string) => {
    (document.getElementById("cf-name") as HTMLInputElement).value = typed;
    (document.getElementById("cf-create") as HTMLElement).click();
  };

  it.each([
    ["   ", "agent"],
    ["", "agent"],
    ["  dev  ", "dev"],
  ])("%j, for a new agent or an edited one, saves as %j", (typed, saved) => {
    openForm("agent");
    saveAs(typed);
    openForm("agent", state.agents[0]);
    saveAs(typed);
    expect(state.agents.map((a) => a.name)).toEqual([saved, saved]);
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

  it("asks for every run line since the oldest open task started, less the 2s its filter allows; none open, the last ones", async () => {
    const fetch = replies({ "/api/runs": [], "/api/progress": {} });
    vi.stubGlobal("fetch", fetch);
    const at = (hm: string) => Date.parse(`2026-12-31T${hm}:00Z`);
    const task = (id: string, status: string, hm?: string) => ({ id, ticket: "PROJ-" + id, wfId: "f1", status, started: hm ? at(hm) : undefined });
    state.tasks = [task("1", "running", "10:00"), task("2", "needs-you", "09:00"), task("3", "running")]; // 3: no start
    state.tasks.push(task("4", "done", "08:00"), task("5", "failed", "08:00"), task("6", "moved", "08:00"), task("7", "queued", "08:00"));
    const asked = () => fetch.mock.calls.map(([url]) => url).filter((u) => u.startsWith("/api/runs"));
    syncTasks();
    await flush();
    expect(asked()).toEqual(["/api/runs?since=" + String(at("09:00") - 2000)]);
    state.tasks = state.tasks.slice(3);
    syncTasks();
    await flush();
    expect(asked().slice(1)).toEqual(["/api/runs"]);
  });
});

describe("where a finished task moves on to", () => {
  const MOVED = { slug: "fix-it", key: "PROJ-12", status: "moved", to: "review-it", toId: "f2", why: "needs a review", at: "2026-12-31T10:05:00Z", kind: "workflow" };
  const running = () => {
    Object.assign(state.tasks[0], { status: "running", started: Date.parse("2026-12-31T10:00:00Z") });
    state.workflows.push({ id: "f2", name: "Review It", steps: [{ who: "a1", do: "review" }] });
  };

  it("the workflow editor has a box for each other workflow, and the ticked ones save as next", () => {
    state.workflows.push({ id: "f2", name: "Review It" }, { id: "f3", name: "" });
    state.workflows[0].next = ["f3", "gone"]; // gone: a workflow deleted since
    openWorkflows();
    (document.querySelector('.wf-row[data-id="f1"]') as HTMLElement).click();
    expect(document.getElementById("city-form-card")?.textContent).toContain("When a task finishes here, it can move to:");
    const boxes = [...document.querySelectorAll<HTMLInputElement>(".w-next")];
    expect(boxes.map((b) => [b.dataset.id, b.parentElement?.textContent, b.checked])).toEqual([
      ["f2", "Review It", false],
      ["f3", "Untitled", true],
    ]);
    boxes[0].checked = true;
    boxes[0].dispatchEvent(new Event("change"));
    expect(state.workflows[0].next).toEqual(["f2", "f3"]);
    expect((JSON.parse(localStorage.getItem("ai-fact") as string) as typeof state).workflows[0].next).toEqual(["f2", "f3"]);
    boxes.forEach((b) => (b.checked = false));
    boxes[1].dispatchEvent(new Event("change"));
    expect(state.workflows[0].next).toEqual([]);
  });

  it("a workflow with no other workflow to move to has no box", () => {
    openWorkflows();
    (document.querySelector(".wf-row") as HTMLElement).click();
    expect(document.querySelectorAll(".w-next")).toHaveLength(0);
    expect(document.getElementById("w-next")?.textContent).toBe("No other workflows yet.");
  });

  it("starting a task installs every workflow it can reach, each once, and one that fails to install stops nothing", async () => {
    const steps = [{ who: "a1", do: "work" }];
    state.workflows = [
      { id: "f1", name: "Fix It", steps, next: ["f2"] },
      { id: "f2", name: "Review It", steps, next: ["f1", "f3", "gone"] }, // back to the first: a cycle
      { id: "f3", name: "Ship", steps, next: ["f4"] },
      { id: "f4", name: "Tell", steps },
      { id: "f5", name: "Elsewhere", steps }, // no way there
    ];
    const sent: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        const slugSent = (JSON.parse(typeof init?.body === "string" ? init.body : "{}") as { slug?: string }).slug ?? "";
        sent.push(url + " " + slugSent);
        if (url === "/api/install" && slugSent === "ship") return Promise.reject(new Error("offline")); // no answer
        const refused = url === "/api/install" && slugSent === "review-it"; // a skill made outside this app
        return Promise.resolve(new Response(JSON.stringify(refused ? { ok: false, error: "pick another name" } : { ok: true })));
      }),
    );
    expect(await startTask(state.tasks[0])).toBe("");
    expect(sent).toEqual(["/api/install fix-it", "/api/install review-it", "/api/install ship", "/api/install tell", "/api/run fix-it"]);
    expect(state.tasks[0].status).toBe("running");
  });

  it("starting a task never installs a workflow it can reach whose name makes a slug already used: it would replace those steps", async () => {
    const work = (what: string) => [{ who: "a1", do: what }];
    state.workflows = [
      { id: "f1", name: "Fix It", steps: work("fix the bug"), next: ["f9", "f2"] },
      { id: "f9", name: "Fix it", steps: work("something else entirely"), next: ["f5"] }, // the task's own slug
      { id: "f2", name: "Review It", steps: work("review"), next: ["f3", "f4"] },
      { id: "f3", name: "review it", steps: work("another review") }, // an earlier one's slug
      { id: "f4", name: "Ship", steps: work("ship") },
      { id: "f5", name: "Tell", steps: work("tell") }, // reached only through f9, which no task moves to
    ];
    const sent: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        const b = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as { slug?: string; run?: { steps?: { do: string }[] } };
        sent.push(`${url} ${b.slug} ${(b.run?.steps || []).map((s) => s.do).join(",")}`.trim());
        return Promise.resolve(new Response(JSON.stringify({ ok: true })));
      }),
    );
    expect(await startTask(state.tasks[0])).toBe("");
    expect(sent).toEqual(["/api/install fix-it fix the bug", "/api/install review-it review", "/api/install ship ship", "/api/run fix-it"]);
  });

  it("a moved line marks the task moved and adds one task for the ticket in the next workflow, once", async () => {
    running();
    const back = { slug: "fix-it", key: "PROJ-12", status: "done", at: "2026-12-31T11:00:00Z" }; // the ticket came back
    vi.stubGlobal("fetch", replies({ "/api/runs": [MOVED, back], "/api/progress": { "fix-it::PROJ-12": { status: "running" } } }));
    const changed = vi.fn();
    syncTasks(changed);
    await flush();
    const t1 = () => state.tasks.find((t) => t.id === "t1");
    expect(t1()).toMatchObject({ status: "moved", note: "moved to Review It", movedTo: "Review It" });
    const there = state.tasks.filter((t) => t.wfId === "f2");
    expect(there).toEqual([expect.objectContaining({ ticket: "PROJ-12 the crash", status: "running", started: Date.parse(MOVED.at) })]);
    expect((JSON.parse(localStorage.getItem("ai-fact") as string) as typeof state).tasks).toHaveLength(2);
    syncTasks(changed);
    await flush();
    expect(state.tasks).toHaveLength(2);
    expect(t1()?.status).toBe("moved");
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("no new task when one for the ticket in the next workflow started at or after the move", async () => {
    running();
    state.tasks.push({ id: "t2", ticket: "PROJ-12", wfId: "f2", status: "running", started: Date.parse(MOVED.at) });
    vi.stubGlobal("fetch", replies({ "/api/runs": [MOVED], "/api/progress": {} }));
    syncTasks();
    await flush();
    expect(state.tasks.map((t) => [t.id, t.status])).toEqual([
      ["t1", "moved"],
      ["t2", "running"],
    ]);
  });

  it("the ticket's older task in the next workflow, started before the move, is not its next task: that one is still added", async () => {
    running();
    const before = Date.parse(MOVED.at) - 3600000; // the ticket was in Review an hour before, and moved on to Fix from there
    state.tasks.push({ id: "t2", ticket: "PROJ-12 the crash", wfId: "f2", status: "moved", movedTo: "Fix It", started: before });
    vi.stubGlobal("fetch", replies({ "/api/runs": [MOVED], "/api/progress": {} }));
    syncTasks();
    await flush();
    expect(state.tasks.map((t) => [t.wfId, t.status, t.started])).toEqual([
      ["f2", "running", Date.parse(MOVED.at)],
      ["f1", "moved", Date.parse("2026-12-31T10:00:00Z")],
      ["f2", "moved", before],
    ]);
  });

  it.each([
    ["another ticket's task in the next workflow", { ticket: "PROJ-99", wfId: "f2" }],
    ["the ticket's task in a third workflow", { ticket: "PROJ-12", wfId: "f3" }],
  ])("%s, started after the move, is not the ticket's next task: that one is still added", async (_, other) => {
    running();
    state.workflows.push({ id: "f3", name: "Docs", steps: [{ who: "a1", do: "doc" }] });
    state.tasks.push({ id: "t2", ...other, status: "running", started: Date.parse(MOVED.at) + 60000 });
    vi.stubGlobal("fetch", replies({ "/api/runs": [MOVED], "/api/progress": {} }));
    syncTasks();
    await flush();
    expect(state.tasks.map((t) => [t.ticket, t.wfId, t.status])).toEqual([
      ["PROJ-12 the crash", "f2", "running"],
      ["PROJ-12 the crash", "f1", "moved"],
      [other.ticket, other.wfId, "running"],
    ]);
  });

  it("the task list shows where a moved task went", () => {
    Object.assign(state.tasks[0], { status: "moved", movedTo: "Review It", note: "moved to Review It" });
    openTasks();
    expect(document.querySelector(".tk-row .meta")?.textContent).toBe("Fix It · moved → Review It · moved to Review It");
  });
});

describe("a task waiting for a person", () => {
  const at = (hm: string) => `2026-12-31T${hm}:00Z`;
  const line = (status: string, hm: string, more: object = {}) => ({ slug: "fix-it", key: "PROJ-12", status, at: at(hm), kind: "workflow", ...more });
  const sync = async (runs: object[], progress: object = {}) => {
    Object.assign(state.tasks[0], { status: "needs-you", started: Date.parse(at("10:00")) });
    state.workflows.push({ id: "f2", name: "Review It", steps: [{ who: "a1", do: "review" }] });
    vi.stubGlobal("fetch", replies({ "/api/runs": runs, "/api/progress": progress }));
    syncTasks();
    await flush();
    return state.tasks.map((t) => [t.wfId, t.status]);
  };

  it("continued from a terminal, as its log says, then moved: it reads moved and the next task is added", async () => {
    const moved = line("moved", "11:00", { to: "review-it", toId: "f2" });
    expect(await sync([line("needs-you", "10:10"), moved])).toEqual([
      ["f2", "running"],
      ["f1", "moved"],
    ]);
  });

  it("moved, and back at a person's step here as the ticket's next task: it reads moved, not that stop", async () => {
    const moved = line("moved", "11:00", { to: "review-it", toId: "f2" });
    expect(await sync([line("needs-you", "10:10"), moved, line("needs-you", "12:00")])).toEqual([
      ["f2", "running"],
      ["f1", "moved"],
    ]);
  });

  it("continued from a terminal and finished there: it reads done", async () => {
    expect(await sync([line("needs-you", "10:10"), line("done", "10:40")])).toEqual([["f1", "done"]]);
  });

  it("stopped again, or still going, it needs you until a line after its last stop", async () => {
    const going = { "fix-it::PROJ-12": { status: "running" } };
    expect(await sync([line("needs-you", "10:10"), line("needs-you", "10:40")], going)).toEqual([["f1", "needs-you"]]);
  });

  it("set to needs-you by hand (no stop line): it holds until you change it", async () => {
    expect(await sync([line("done", "10:40")])).toEqual([["f1", "needs-you"]]);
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

describe("the playbook library in Main Hall → Playbooks", () => {
  const DRAFT = { stuck: "", seen: 1, sessions: 2, pass: 1, total: 1, created: "", status: "installed" };
  const OVERVIEW = {
    drafts: [],
    installed: [{ ...DRAFT, slug: "use-airflow", uses: 3 }],
    terms: [{ id: "t1", term: "DAG", means: "an Airflow job", stuck: "asked", ids: ["m1"] }],
    proposals: [],
    last: {},
    schedule: {},
    skills: [{ slug: "use-airflow", name: "use-airflow", description: "trigger the DAG" }],
    running: false,
  };
  const LIB = {
    total: 3,
    items: [
      { slug: "use-airflow", name: "use-airflow", description: "trigger the DAG, not cron" },
      { slug: "deploy-check", name: "deploy <check>", description: "checks a release <b>safely</b>" },
    ],
  };
  const serveLibrary = (read: unknown = { slug: "deploy-check", text: "" }) => {
    const fetch = replies({ "/api/playbooks/library/read": read, "/api/playbooks/library": LIB, "/api/playbooks": OVERVIEW });
    vi.stubGlobal("fetch", fetch);
    return fetch;
  };
  const asked = (fetch: ReturnType<typeof replies>, path: string) =>
    fetch.mock.calls.map(([url]) => url).filter((u) => u.startsWith(path + "?"));
  const row = (slug: string) => document.querySelector<HTMLElement>(`.pb-lib-row[data-slug="${slug}"]`) as HTMLElement;
  const textUnder = (slug: string) => row(slug).nextElementSibling as HTMLElement; // what a click puts right after the row

  it("opens on it, above the other lists: the best 50 rows, each its name and description, with the discovery pill and link where they apply", async () => {
    const fetch = serveLibrary();
    await openPlaybooks();
    expect(document.getElementById("pb-lists")?.firstElementChild?.id).toBe("pb-lib");
    expect(document.getElementById("pb-lib")?.textContent).toContain("Library · 3 playbooks");
    expect(document.getElementById("pb-lists")?.textContent).not.toContain("Installed playbooks");
    expect(asked(fetch, "/api/playbooks/library")).toEqual(["/api/playbooks/library?q=&n=50"]);
    expect([...document.querySelectorAll<HTMLElement>(".pb-lib-row")].map((r) => r.dataset.slug)).toEqual(["use-airflow", "deploy-check"]);
    expect(row("deploy-check").textContent).toContain("deploy <check>");
    expect(row("deploy-check").textContent).toContain("checks a release <b>safely</b>");
    expect(row("deploy-check").querySelector("b, check")).toBeNull();
    expect(row("deploy-check").querySelector(".pill")).toBeNull();
    expect(row("use-airflow").querySelector(".pill")?.textContent).toBe("from discovery");
    expect(row("use-airflow").textContent).toContain("used 3× in the last 30 days");
    expect(document.querySelector('[data-id="t1"]')?.textContent).toContain("DAG means an Airflow job"); // the other lists stay
  });

  it.each([
    [50, "Library · 50 playbooks"],
    [51, "Library · 50 of 51 playbooks · type to find the rest"],
    [120, "Library · 50 of 120 playbooks · type to find the rest"],
  ])("over 50 playbooks, its header says how many it shows of how many, and that typing finds the rest: %i", async (total, header) => {
    const items = Array.from({ length: 50 }, (_, i) => ({ slug: `s${i}`, name: `s${i}`, description: "a playbook" }));
    vi.stubGlobal("fetch", replies({ "/api/playbooks/library": { total, items }, "/api/playbooks": OVERVIEW }));
    await openPlaybooks();
    expect(document.querySelector("#pb-lib > div")?.textContent).toBe(header);
  });

  it("the filter box sends what you type to it about 250 ms after the last key, draws its rows, and still filters the other lists", async () => {
    const fetch = serveLibrary();
    await openPlaybooks();
    const innerText = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "innerText");
    Object.defineProperty(HTMLElement.prototype, "innerText", { configurable: true, get: function (this: HTMLElement) { return this.textContent; } }); // jsdom has none
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      const box = document.getElementById("pb-find") as HTMLInputElement;
      for (const typed of ["r", "ro", "rotate keys"]) {
        box.value = typed;
        box.dispatchEvent(new Event("input"));
        await vi.advanceTimersByTimeAsync(100);
      }
      expect(asked(fetch, "/api/playbooks/library")).toEqual(["/api/playbooks/library?q=&n=50"]);
      expect((document.querySelector('[data-id="t1"]') as HTMLElement).style.display).toBe("none"); // at once, on the page
      await vi.advanceTimersByTimeAsync(150);
      expect(asked(fetch, "/api/playbooks/library")).toEqual(["/api/playbooks/library?q=&n=50", "/api/playbooks/library?q=rotate+keys&n=50"]);
    } finally {
      vi.useRealTimers();
      if (innerText) Object.defineProperty(HTMLElement.prototype, "innerText", innerText);
      else delete (HTMLElement.prototype as { innerText?: string }).innerText;
    }
    await flush();
    expect(document.querySelectorAll(".pb-lib-row")).toHaveLength(2);
    expect(row("deploy-check").style.display).toBe(""); // the library's own rows are the server's answer, never hidden here
  });

  it("a click on a row shows that playbook's text under it, read-only, from the read route: HTML in it stays text", async () => {
    const text = '---\nname: deploy-check\n---\n<img src=x onerror="alert(1)"> <b>run</b> the checks\n';
    const fetch = serveLibrary({ slug: "deploy-check", text });
    await openPlaybooks();
    row("deploy-check").click();
    await flush();
    expect(asked(fetch, "/api/playbooks/library/read")).toEqual(["/api/playbooks/library/read?slug=deploy-check"]);
    expect(textUnder("deploy-check").tagName).toBe("PRE");
    expect(textUnder("deploy-check").textContent).toBe(text);
    expect(textUnder("deploy-check").querySelector("img, b")).toBeNull();
    expect(textUnder("deploy-check").style.display).not.toBe("none");
    row("deploy-check").click(); // again: it folds away
    expect(row("deploy-check").nextElementSibling?.tagName).not.toBe("PRE");
  });

  const drawAgain = async (): Promise<void> => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      document.getElementById("pb-find")?.dispatchEvent(new Event("input")); // the box is empty: nothing to filter
      await vi.advanceTimersByTimeAsync(250); // the library answers again, and its rows are drawn again
    } finally {
      vi.useRealTimers();
    }
    await flush();
  };

  it("a playbook's text that is open stays open when the library draws its rows again", async () => {
    const text = "---\nname: deploy-check\n---\nthe steps\n";
    const fetch = serveLibrary({ slug: "deploy-check", text });
    await openPlaybooks();
    row("deploy-check").click();
    await flush();
    const before = row("deploy-check");
    await drawAgain();
    expect(asked(fetch, "/api/playbooks/library")).toHaveLength(2);
    expect(row("deploy-check")).not.toBe(before);
    expect(textUnder("deploy-check").tagName).toBe("PRE");
    expect(textUnder("deploy-check").textContent).toBe(text);
  });

  it("a playbook's text that arrives after the rows were drawn again shows under the new row", async () => {
    const text = "---\nname: deploy-check\n---\nthe steps\n";
    const fetch = replies({ "/api/playbooks/library/read": { slug: "deploy-check", text }, "/api/playbooks/library": LIB, "/api/playbooks": OVERVIEW });
    let release = (): void => {};
    const held = new Promise<void>((ok) => (release = ok));
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.startsWith("/api/playbooks/library/read")) await held; // the read answers late
        return fetch(url);
      }),
    );
    await openPlaybooks();
    row("deploy-check").click();
    await flush();
    expect(textUnder("deploy-check").textContent).toBe("loading…");
    await drawAgain();
    expect(textUnder("deploy-check").textContent).toBe("loading…");
    release();
    await flush();
    expect(textUnder("deploy-check").textContent).toBe(text);
  });

  it("a playbook the read route will not give says why", async () => {
    serveLibrary({ error: "no playbook deploy-check in the library" });
    await openPlaybooks();
    row("deploy-check").click();
    await flush();
    expect(textUnder("deploy-check").textContent).toBe("✕ no playbook deploy-check in the library");
  });
});

describe("rules and what was seen again, in Main Hall → Playbooks", () => {
  const ROW = { stuck: "runs cron", pass: 4, total: 4, patched: false, created: "", uses: 0 };
  const OVERVIEW = {
    drafts: [
      { ...ROW, slug: "use-the-dag", seen: 2, days: 2, sessions: 1, status: "ready" },
      { ...ROW, slug: "older-draft", seen: 3, sessions: 2, status: "needs review" }, // made before the 2-day rule
    ],
    installed: [
      { ...ROW, slug: "deploy-steps", seen: 2, days: 2, sessions: 2, status: "installed", again: 2 },
      { ...ROW, slug: "quiet-one", seen: 2, days: 2, sessions: 2, status: "installed", again: 0 },
      { ...ROW, slug: "old-install", seen: 2, sessions: 2, status: "installed" }, // installed before counting began
    ],
    terms: [],
    proposals: [],
    rules: [
      {
        id: "r1",
        rule: "Read the run log <b>before</b> the code.",
        example: 'The agent guessed; you said <img src=x onerror="alert(1)"> read the log.',
        where: "every task",
        ids: ["m1", "m2"],
        days: 2,
        status: "proposed",
      },
      { id: "r2", rule: "Tag the release first.", example: "It shipped untagged twice.", where: "deploy-steps", ids: ["m3", "m4", "m5"], days: 3, status: "proposed" },
    ],
    rules_in_use: [
      { id: "r3", rule: "Say which <i>file</i> you changed.", where: "every task", ids: [], days: 2, status: "applied", applied_at: "2099-01-02T01:00:00Z", again: ["2099-01-05", "2099-01-04"] },
      { id: "r4", rule: "Name the failing step.", where: "deploy-steps", ids: [], days: 2, status: "applied", applied_at: "2099-01-03T00:00:00Z", again: [] },
    ],
    last: {},
    schedule: {},
    skills: [{ slug: "deploy-steps", name: "Deploy steps", description: "ship a release" }],
    running: false,
  };
  const LIB = {
    total: 3,
    items: [
      { slug: "deploy-steps", name: "Deploy steps", description: "ship a release" },
      { slug: "quiet-one", name: "quiet-one", description: "a playbook no mistake came back to" },
      { slug: "old-install", name: "old-install", description: "installed before counting began" },
    ],
  };
  const sent: unknown[] = [];
  beforeEach(() => {
    sent.length = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        if (url === "/api/playbooks/act") sent.push(JSON.parse(init?.body as string));
        const body = url === "/api/playbooks/act" ? { ok: true } : url.startsWith("/api/playbooks/library") ? LIB : url === "/api/playbooks" ? OVERVIEW : null;
        return body ? Promise.resolve(new Response(JSON.stringify(body))) : Promise.reject(new Error("offline"));
      }),
    );
  });
  const item = (id: string) => document.querySelector<HTMLElement>(`#pb-lists .item[data-id="${id}"]`) as HTMLElement;
  const section = (title: string) =>
    [...document.querySelectorAll<HTMLElement>("#pb-lists > div")].find((d) => d.textContent?.startsWith(title))?.nextElementSibling as HTMLElement;
  const click = async (id: string, action: string): Promise<void> => {
    (item(id).querySelector(`.pb-act[data-a="${action}"]`) as HTMLElement).click();
    await flush();
  };

  it("Rules waiting for you: each rule, where it goes, how often and on how many days, its example, and Apply or Dismiss", async () => {
    await openPlaybooks();
    expect(document.getElementById("pb-lists")?.textContent).toContain("Rules waiting for you · 2");
    expect([...section("Rules waiting for you").querySelectorAll<HTMLElement>(".item")].map((r) => r.dataset.id)).toEqual(["r1", "r2"]);
    const every = item("r1");
    expect(every.textContent).toContain("Read the run log <b>before</b> the code.");
    expect(every.textContent).toContain("every task, in CLAUDE.md · seen 2× on 2 days");
    expect(every.textContent).toContain('The agent guessed; you said <img src=x onerror="alert(1)"> read the log.');
    expect(every.querySelector("b, img")).toBeNull(); // text, never HTML
    expect(every.textContent).toContain("Apply adds this line to ~/.claude/CLAUDE.md, which Claude Code reads on every task.");
    const one = item("r2");
    expect(one.textContent).toContain("Deploy steps · seen 3× on 3 days");
    expect(one.textContent).not.toContain("CLAUDE.md");
    await click("r1", "apply-rule");
    await click("r2", "dismiss-rule");
    expect(sent).toEqual([
      { action: "apply-rule", id: "r1" },
      { action: "dismiss-rule", id: "r2" },
    ]);
  });

  it("Rules in use: when each was applied and how often its mistake came back since; a rule for every task can be removed", async () => {
    await openPlaybooks();
    expect([...section("Rules in use").querySelectorAll<HTMLElement>(".item")].map((r) => r.dataset.id)).toEqual(["r3", "r4"]);
    expect(item("r3").textContent).toContain("Say which <i>file</i> you changed.");
    expect(item("r3").querySelector("i")).toBeNull();
    expect(item("r3").textContent).toContain("every task, in CLAUDE.md · applied 2099-01-02 · seen again 2× since, last 2099-01-05");
    expect(item("r4").textContent).toContain("Deploy steps · applied 2099-01-03 · not seen again since");
    expect(item("r4").querySelector(".pb-act")).toBeNull(); // its line lives in that playbook
    await click("r3", "remove-rule");
    expect(sent).toEqual([{ action: "remove-rule", id: "r3" }]);
  });

  it("a draft says on how many days its moments were seen; one from before that rule still says in how many sessions", async () => {
    await openPlaybooks();
    expect(item("use-the-dag").textContent).toContain("seen 2× on 2 days · tests 4/4 pass");
    expect(item("older-draft").textContent).toContain("seen 3× in 2 sessions · tests 4/4 pass");
  });

  it("a library row of a playbook from discovery says how often its mistake was seen again since it was installed", async () => {
    await openPlaybooks();
    const lib = (slug: string) => document.querySelector<HTMLElement>(`.pb-lib-row[data-slug="${slug}"]`) as HTMLElement;
    expect(lib("deploy-steps").textContent).toContain("seen again 2× since installed");
    expect(lib("quiet-one").textContent).toContain("not seen again since installed");
    expect(lib("old-install").textContent).toContain("used 0× in the last 30 days");
    expect(lib("old-install").textContent).not.toContain("seen again"); // nothing was counted for it: no claim
  });
});
