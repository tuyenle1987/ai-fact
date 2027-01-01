import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// state.ts reads localStorage when it loads, so each test imports a fresh copy after setting it up.
async function freshState(): Promise<typeof import("../src/state")> {
  vi.resetModules();
  return import("../src/state");
}

beforeEach(() => localStorage.clear());
afterEach(() => vi.useRealTimers());

describe("saved state", () => {
  it("a page saved under the old key keeps its data, moved once to the new key", async () => {
    localStorage.setItem("playbook-platform", JSON.stringify({ playbooks: [{ id: "p1", name: "mine", sources: [] }] }));
    const { state } = await freshState();
    expect(state.playbooks.map((p) => p.name)).toEqual(["mine"]);
    expect(localStorage.getItem("playbook-platform")).toBeNull();
    expect(JSON.parse(localStorage.getItem("ai-fact") as string)).toMatchObject({ playbooks: [{ id: "p1" }] });
  });

  it("the new key wins over the old one", async () => {
    localStorage.setItem("ai-fact", JSON.stringify({ playbooks: [{ id: "new", name: "new", sources: [] }] }));
    localStorage.setItem("playbook-platform", JSON.stringify({ playbooks: [{ id: "old", name: "old", sources: [] }] }));
    const { state } = await freshState();
    expect(state.playbooks.map((p) => p.id)).toEqual(["new"]);
    expect(localStorage.getItem("playbook-platform")).not.toBeNull();
  });

  it("a page saved before the time-zone setting loads as it was, and its prompts give no time zone", async () => {
    const saved = { playbooks: [{ id: "p1", name: "mine", sources: [] }], agents: [{ id: "a1", name: "dev" }], trackerBase: "" };
    localStorage.setItem("ai-fact", JSON.stringify(saved));
    const { state } = await freshState();
    const { genAgent, genSkill } = await import("../src/generators"); // bound to this fresh state
    expect(state).toMatchObject(saved);
    expect(state).not.toHaveProperty("timeZone");
    expect(genSkill(state.playbooks[0]) + genAgent(state.agents[0])).not.toContain("Times in");
  });

  it("a fresh browser starts empty, with the connector command", async () => {
    const { state } = await freshState();
    expect(state).toMatchObject({ playbooks: [], agents: [], workflows: [], tasks: [], skills: [], scripts: "ai-fact connector" });
  });

  it("state that is not JSON starts empty", async () => {
    localStorage.setItem("ai-fact", "{oops");
    const { state } = await freshState();
    expect(state.playbooks).toEqual([]);
  });

  it("norm fills what an older page left out, and moves the old connectors folder to the command", async () => {
    const { norm } = await freshState();
    const s = norm({ playbooks: [], scripts: "~/ai-fact/connectors" } as never);
    expect(s).toMatchObject({ agents: [], workflows: [], tasks: [], skills: [], scripts: "ai-fact connector" });
    expect(s.connectors.map((c) => c.type)).toEqual([
      "slack",
      "jira",
      "confluence",
      "mysql",
      "postgres",
      "temporal",
      "newrelic",
      "git",
      "web",
      "memory",
    ]);
    expect(norm({ playbooks: [], scripts: "/my/own" } as never).scripts).toBe("/my/own");
  });

  it("save writes the new key, and posts to the server once typing stops", async () => {
    vi.useFakeTimers();
    const { app, save, state } = await freshState();
    const fetch = vi.fn(() => Promise.resolve(new Response("{}")));
    vi.stubGlobal("fetch", fetch);
    app.server = true;
    state.scripts = "x";
    save();
    save();
    expect(JSON.parse(localStorage.getItem("ai-fact") as string)).toMatchObject({ scripts: "x" });
    expect(fetch).not.toHaveBeenCalled();
    vi.advanceTimersByTime(400);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith("/api/state", expect.objectContaining({ method: "POST", body: JSON.stringify(state) }));
    vi.unstubAllGlobals();
  });

  it("without a server, save keeps it in this browser only", async () => {
    const { save, state } = await freshState();
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    state.scripts = "y";
    save();
    expect(fetch).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});
