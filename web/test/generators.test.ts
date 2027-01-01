import { beforeEach, describe, expect, it } from "vitest";
import { curSel, genAgent, genPlaybook, genPlist, genRun, genSkill, genWorkflowSkill, genWorkflowTrigger } from "../src/generators";
import { SEED, norm, replaceState, state } from "../src/state";
import type { State, Watcher, Workflow } from "../src/types";
import { ui } from "../src/ui";

const watcher: Watcher = {
  id: "w1",
  name: "Night Watch",
  desc: "reads the night's data",
  sources: [
    { type: "mysql", target: "orders", index: "new rows" },
    { type: "memory", target: "recent runs", index: "stuck points" },
  ],
  spec: "Pull the rows.",
  freq: "weekly",
  time: "07:30",
  dow: 2,
  output: "",
};
const flow: Workflow = {
  id: "f1",
  name: "Fix It",
  trigger: "jira",
  jql: "labels = agent",
  steps: [
    { who: "a1", do: "Investigate" },
    { who: "human", do: "Approve" },
    { who: "a2", do: "Ship" },
  ],
  loop: { from: "1", to: "3", until: "it passes", max: "2" },
  transition: "",
};

beforeEach(() => {
  replaceState(
    norm({
      playbooks: [watcher],
      agents: [
        { id: "a1", name: "investigator", model: "opus", effort: "max" },
        { id: "a2", name: "developer", model: "claude-opus-4-5", effort: "max" },
      ],
      workflows: [flow],
      tasks: [],
      skills: [],
      scripts: "ai-fact connector",
      connectors: [],
    }),
  );
  ui.selExp = null;
});

// Everything the old page pointed at the code folder now calls the installed command or the data dir.
const OLD_PATHS = /python3 -I|~\/ai-fact\/|run\.sh|orchestrate\.py/;

describe("generated files", () => {
  it("a watcher's plist runs `ai-fact run <slug>`, the line the server pins to this install", () => {
    const plist = genPlist(watcher);
    // tests/integration/test_api_install.py pins exactly this <string> line
    expect(plist).toContain("<string>/bin/zsh</string><string>-lc</string>\n      <string>ai-fact run night-watch</string>");
    expect(plist).toContain("<key>Label</key><string>com.local.night-watch</string>");
    expect(plist).toContain("<dict><key>Weekday</key><integer>2</integer><key>Hour</key><integer>7</integer><key>Minute</key><integer>30</integer></dict>");
    expect(plist).not.toMatch(OLD_PATHS);
  });

  it("each schedule gets its calendar interval", () => {
    expect(genPlist({ name: "x", freq: "hourly" })).toContain("<dict><key>Minute</key><integer>0</integer></dict>");
    expect(genPlist({ name: "x", freq: "daily", time: "09:05" })).toContain(
      "<dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>5</integer></dict>",
    );
    expect(genPlist({ name: "x", freq: "monthly", time: "09:00" })).toContain("<key>Day</key><integer>1</integer>");
  });

  it("a watcher's skill indexes through `ai-fact knowledge`", () => {
    const skill = genSkill(watcher);
    expect(skill).toContain("name: night-watch\ndescription: reads the night's data");
    expect(skill).toContain("`ai-fact knowledge add '<one-line summary>' --space night-watch");
    expect(skill).toContain("- **MySQL** (orders) _(read-only (wrapper refuses writes))_: new rows");
    expect(skill).not.toMatch(OLD_PATHS);
  });

  it("a test run allows the connector, memory and knowledge commands", () => {
    const run = genRun(watcher);
    expect(run).toContain(
      "--allowedTools 'Bash(ai-fact connector mysql *)' 'Bash(ai-fact memory *)' 'Bash(ai-fact knowledge *)' 'Bash(ai-fact knowledge *)' \\\n",
    );
    expect(run).toContain('--append-system-prompt "$(cat ~/.claude/skills/night-watch/SKILL.md)"');
  });

  it("the connector command comes from the saved setting", () => {
    state.scripts = "/opt/bin/ai-fact connector";
    expect(genRun(watcher)).toContain("'Bash(/opt/bin/ai-fact connector mysql *)'");
  });

  it("a workflow's skill reports progress and memory through the command, and names no person", () => {
    const skill = genWorkflowSkill(flow);
    expect(skill).toContain("1. [investigator] Investigate\n2. [human] Approve\n3. [developer] Ship");
    expect(skill).toContain("run `ai-fact progress fix-it KEY <this step's number>`");
    expect(skill).toContain("`ai-fact memory remember <your [bracket] name> '<what you did>'`");
    expect(skill).toContain("Append one line to ~/.ai-fact/runs.jsonl");
    expect(skill).toContain("A [human] step means STOP and wait for the human to do it or approve");
    expect(skill).toContain("repeat steps 1–3 until it passes, at most 2 rounds");
    expect(skill).toContain("Do NOT move or close the ticket");
    expect(skill).not.toMatch(OLD_PATHS);
  });

  it("a workflow's trigger runs `ai-fact run <slug> KEY`", () => {
    const trig = genWorkflowTrigger(flow);
    expect(trig).toContain("(ai-fact orchestrate)");
    expect(trig).toContain("# JQL: labels = agent");
    expect(trig).toContain("ai-fact run fix-it KEY   # KEY = the ticket, e.g. PROJ-1234");
    expect(genWorkflowTrigger({ ...flow, trigger: "manual" })).toContain("# Run it on one ticket:\nai-fact run fix-it KEY");
    expect(trig).not.toMatch(OLD_PATHS);
  });

  it("an agent file lists every watcher and its own workflows", () => {
    const md = genAgent(state.agents[0]);
    expect(md).toContain("name: investigator\ndescription: investigator\nmodel: opus");
    expect(md).toContain("- **Night Watch** (Tue 07:30): reads the night's data");
    expect(md).toContain("- **Fix It** (ticket trigger): ");
    expect(md).toContain("Read-only until a gate is cleared by a human.");
  });

  it("a set time zone appears in the watcher, agent and workflow prompts", () => {
    state.timeZone = "UTC";
    expect(genSkill(watcher)).toContain("- Read-only. Never post, write, or change anything.\n- Times in UTC.\n- Report goes to: stdout\n");
    expect(genAgent(state.agents[0])).toMatch(/\nRead-only until a gate is cleared by a human\. Times in UTC\.$/);
    expect(genWorkflowSkill(flow)).toMatch(/\n- Read-only until a gate or human step is cleared\. Ticket comments only; no other posting\. Times in UTC\.$/);
  });

  it("no time zone (unset, as in a state saved before the setting, or blank) leaves the sentence out", () => {
    const prompts = () => [genSkill(watcher), genAgent(state.agents[0]), genWorkflowSkill(flow)];
    for (const md of prompts()) expect(md).not.toContain("Times in");
    state.timeZone = "  ";
    for (const md of prompts()) expect(md).not.toContain("Times in");
    expect(genSkill(watcher)).toContain("- Read-only. Never post, write, or change anything.\n- Report goes to: stdout\n"); // no empty bullet
    expect(genAgent(state.agents[0])).toMatch(/\nRead-only until a gate is cleared by a human\.$/);
    expect(genWorkflowSkill(flow)).toMatch(/\n- Read-only until a gate or human step is cleared\. Ticket comments only; no other posting\.$/);
  });

  it("a hand-written playbook is a plain SKILL.md", () => {
    expect(genPlaybook({ name: "Ship It", desc: "when shipping", body: "1) ship" })).toBe(
      "---\nname: ship-it\ndescription: when shipping\n---\n\n# Ship It\n\n1) ship\n\n<!-- made with ai-fact -->\n",
    );
  });
});

describe("what Install sends", () => {
  it("a watcher: its skill and plist, and a run-spec with its tools", () => {
    const c = curSel("w1");
    expect(c?.slug).toBe("night-watch");
    expect(c?.files.map((f) => f.path)).toEqual([
      "~/.claude/skills/night-watch/SKILL.md",
      "~/Library/LaunchAgents/com.local.night-watch.plist",
    ]);
    // as before: a memory source's knowledge tool repeats the one every watcher gets
    const tools = ["Bash(ai-fact connector mysql *)", "Bash(ai-fact memory *)", "Bash(ai-fact knowledge *)", "Bash(ai-fact knowledge *)"];
    expect(c?.run).toMatchObject({ kind: "playbook", model: "opus", tools });
  });

  it("a workflow: one step plan per step, each with its agent's model and the effort that model takes", () => {
    const c = curSel("wf:f1");
    const run = c?.run as { tools: string[]; steps: Record<string, unknown>[]; loop: unknown };
    expect(run.tools.slice(0, 5)).toEqual([
      "mcp__atlassian__getJiraIssue",
      "mcp__atlassian__searchJiraIssuesUsingJql",
      "mcp__atlassian__addOrEditJiraIssueComment",
      "Bash(ai-fact progress *)",
      "Bash(ai-fact memory *)",
    ]);
    expect(run.steps.map((s) => [s.n, s.name, s.model, s.effort, s.agentFile])).toEqual([
      [1, "investigator", "opus", "max", "~/.claude/agents/investigator.md"],
      [2, "human", "opus", "medium", null],
      [3, "developer", "claude-opus-4-5", "high", "~/.claude/agents/developer.md"], // Opus 4.5 tops out at high
    ]);
    expect(run.loop).toEqual(flow.loop);
  });

  it("a workflow's run-spec names it, and lists where its tasks may move: each workflow that exists, never itself", () => {
    state.workflows = [
      { ...flow, next: ["f2", "gone", "f1", "f3"] },
      { id: "f2", name: "Review It", desc: "reviews the fix", next: ["f1"] },
      { id: "f3", name: "Ship" },
    ];
    expect(curSel("wf:f1")?.run).toMatchObject({
      id: "f1", // the server moves a task only to a slug whose run-spec holds the id it was offered
      name: "Fix It",
      desc: "",
      next: [
        { id: "f2", slug: "review-it", name: "Review It", desc: "reviews the fix" },
        { id: "f3", slug: "ship", name: "Ship", desc: "" },
      ],
    });
    expect(curSel("wf:f2")?.run).toMatchObject({ id: "f2", name: "Review It", desc: "reviews the fix" });
    expect(curSel("wf:f3")?.run?.next).toEqual([]); // none set: the task is done there
  });

  it("an agent: its agent file only", () => {
    expect(curSel("ag:a2")?.files).toEqual([{ path: "~/.claude/agents/developer.md", content: genAgent(state.agents[1]) }]);
  });

  it("nothing to send for an id that is gone", () => {
    expect(curSel("wf:nope")).toBeNull();
    expect(curSel("ag:nope")).toBeNull();
  });
});

describe("the starter examples", () => {
  it("make every generated file without a person, a company or the code folder in it", () => {
    replaceState(norm(JSON.parse(JSON.stringify(SEED)) as State));
    const all = [
      ...state.playbooks.flatMap((p) => [genSkill(p), genPlist(p), genRun(p)]),
      ...state.agents.map(genAgent),
      ...state.workflows.flatMap((w) => [genWorkflowSkill(w), genWorkflowTrigger(w)]),
    ].join("\n");
    expect(all).not.toMatch(OLD_PATHS);
    expect(all).not.toMatch(/[\w.+-]+@[\w-]+\.\w/); // an email
    expect(all).not.toMatch(/\/Users\/|\/home\//); // a home folder
    expect(all).not.toMatch(/\b[CU]0[0-9A-Z]{8,}\b/); // a chat channel or user id
    expect(all).not.toMatch(/atlassian\.net/); // a real tracker host
  });
});
