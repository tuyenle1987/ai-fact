/* ---------- generators: the Claude Code files a watcher, agent or workflow becomes ---------- */
import { slug } from "./helpers";
import { effortFor } from "./models";
import { SOURCES } from "./sources";
import { state } from "./state";
import type { Agent, HandSkill, Watcher, Workflow } from "./types";
import { ui } from "./ui";
import { agentName, agentOf, agentTools, schedText, toolsFor, wfAgentIds, wfSteps, whoName } from "./workflow";

/** The time zone set in Export & run, which the prompts give times in; "" leaves that sentence out. */
const timeZone = (): string => (state.timeZone || "").trim();

export function genSkill(p: Watcher): string {
  const tz = timeZone();
  const srcLines =
    (p.sources || [])
      .map(
        (s) =>
          `- **${SOURCES[s.type].name}** (${s.target || "…"})${SOURCES[s.type].note ? ` _(${SOURCES[s.type].note})_` : ""}: ${s.index || "what to pull"}`,
      )
      .join("\n") || "- (no sources yet)";
  return `---
name: ${slug(p.name)}
description: ${p.desc || p.name || "watcher"}
---

# ${p.name || "Watcher"}

${p.desc || ""}

## Sources
${srcLines}

## What to do
${p.spec || "(describe what to pull and produce)"}

## Index what you pull
As you read each item, file it into the knowledge layer so any agent can find it later: \`ai-fact knowledge add '<one-line summary>' --space ${slug(p.name)} --topic '<the bucket it belongs in, e.g. the verdict>' --source ${slug(p.name)} --ref '<url or id>'\`.

## Rules
- Read-only. Never post, write, or change anything.
${tz ? `- Times in ${tz}.\n` : ""}- Report goes to: ${p.output || "stdout"}
`;
}

export function genPlaybook(sk: Pick<HandSkill, "name" | "desc" | "body">): string {
  // a Playbook = an Anthropic skill: a SKILL.md job-recipe loaded on demand
  return `---
name: ${slug(sk.name)}
description: ${sk.desc || sk.name || "a job the agent can do on demand"}
---

# ${sk.name || "Playbook"}

${sk.body || "(the step-by-step procedure, edge cases, and what 'done' looks like)"}

<!-- made with ai-fact -->
`;
}

export function genPlist(p: Pick<Watcher, "name" | "freq" | "time" | "dow">): string {
  const name = `com.local.${slug(p.name)}`;
  const parts = (p.time || "09:00").split(":").map(Number);
  const h = parts[0],
    mi = parts[1];
  let cal;
  if (p.freq === "hourly") cal = `    <key>StartCalendarInterval</key>\n    <dict><key>Minute</key><integer>0</integer></dict>`;
  else if (p.freq === "monthly")
    cal = `    <key>StartCalendarInterval</key>\n    <dict><key>Day</key><integer>1</integer><key>Hour</key><integer>${h}</integer><key>Minute</key><integer>${mi}</integer></dict>`;
  else if (p.freq === "weekly")
    cal = `    <key>StartCalendarInterval</key>\n    <dict><key>Weekday</key><integer>${p.dow}</integer><key>Hour</key><integer>${h}</integer><key>Minute</key><integer>${mi}</integer></dict>`;
  else cal = `    <key>StartCalendarInterval</key>\n    <dict><key>Hour</key><integer>${h}</integer><key>Minute</key><integer>${mi}</integer></dict>`;
  // No StandardOutPath/StandardErrorPath: launchd does not expand ~ in path keys, and the runner writes its
  // own log in the data dir. Install pins `ai-fact` to this install, and its data dir when one is set.
  return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
    <key>Label</key><string>${name}</string>
    <key>ProgramArguments</key>
    <array>
      <string>/bin/zsh</string><string>-lc</string>
      <string>ai-fact run ${slug(p.name)}</string>
    </array>
${cal}
</dict></plist>`;
}

const KNOWLEDGE_TOOL = "Bash(ai-fact knowledge *)";

export function genRun(p: Watcher): string {
  const tools = [...toolsFor(p), KNOWLEDGE_TOOL];
  const allowed = tools.length ? ` \\\n  --allowedTools ${tools.map((t) => `'${t}'`).join(" ")}` : "";
  return `claude -p --model opus --restricted --tools Bash --permission-mode dontAsk${allowed} \\
  --append-system-prompt "$(cat ~/.claude/skills/${slug(p.name)}/SKILL.md)" \\
  "Run the ${p.name || "watcher"} now. Follow the skill. Print only the report."`;
}

export function genAgent(a: Agent): string {
  const tz = timeZone();
  const pbs = state.playbooks; // generic agent: all playbooks
  const wfs = state.workflows.filter((w) => wfAgentIds(w).includes(a.id));
  return `---
name: ${slug(a.name)}
description: ${a.name || "agent"}
model: ${a.model || "opus"}
---

${a.persona || "You are an agent."}

## Watchers (scheduled)
${pbs.length ? pbs.map((p) => `- **${p.name}** (${schedText(p)}): ${p.desc || ""}`).join("\n") : "- (pick watchers in the builder)"}

## Workflows (on a task)
${wfs.length ? wfs.map((w) => `- **${w.name}** (${w.trigger === "jira" ? "ticket trigger" : "manual"}): ${w.desc || ""}`).join("\n") : "- (none)"}

Read-only until a gate is cleared by a human.${tz ? ` Times in ${tz}.` : ""}`;
}

export function genWorkflowSkill(w: Workflow): string {
  const tz = timeZone();
  const steps = wfSteps(w).filter((s) => s.do);
  const stepLines = steps.length
    ? steps.map((s, i) => `${i + 1}. [${whoName(s.who)}] ${s.do}`).join("\n")
    : "1. (add steps in the builder)";
  const runners = wfAgentIds(w).map(agentName);
  const hasHuman = steps.some((s) => s.who === "human");
  const first = steps[0] ? whoName(steps[0].who) : "the first agent";
  const lp = w.loop || {};
  const loopSec =
    lp.from && lp.to
      ? `\n\n## Loop\nAfter step ${lp.to}, go back to step ${lp.from} and repeat steps ${lp.from}–${lp.to}${lp.until ? ` until ${lp.until}` : ""}${lp.max ? `, at most ${lp.max} rounds` : ""}. Each round re-runs those steps on the latest state. Stop as soon as the condition holds or the cap is hit, then continue.`
      : ``;
  const trans = w.transition
    ? `comment the result + any PR link, then move the ticket to "${w.transition}"`
    : `comment the result + any PR link. Do NOT move or close the ticket`;
  return `---
name: ${slug(w.name)}
description: ${w.desc || w.name || "workflow"}
---

# ${w.name || "Workflow"}

Triggered by: ${w.trigger === "jira" ? `a ticket matching \`${w.jql || "…"}\`` : "a ticket handed to it"}.
Agents: ${runners.length ? runners.join(", ") : "one agent"}.${hasHuman ? " Some steps are done by a human." : ""}

## Steps
${stepLines}

Each step names who runs it in [brackets]. When the owner changes between steps, the current agent hands off: it leaves a ticket comment with what it found so the next agent has the context, then the next one takes over. A [human] step means STOP and wait for the human to do it or approve, then continue. As you begin each step, report your position so the factory view can show it: run \`ai-fact progress ${slug(w.name)} KEY <this step's number>\`. When you finish your step, save a one-line note to your own memory so you can recall it later: \`ai-fact memory remember <your [bracket] name> '<what you did>'\`.${loopSec}

## Track on the ticket
- Start: comment "picked up, starting — ${first}".
- Each finding or handoff: one comment, naming which agent is taking over.
- Gate — billing or payments, a P1 incident, a design change, any prod write, or anything you're unsure of: STOP. Comment "needs you: <why>". Do not proceed.
- Done: ${trans}.
- Append one line to ~/.ai-fact/runs.jsonl: {"ticket","workflow","status","pr","at"}.

## Rules
- Each agent uses the skills installed in its Claude Code for the real work of its step.
- Read-only until a gate or human step is cleared. Ticket comments only; no other posting.${tz ? ` Times in ${tz}.` : ""}`;
}

export function genWorkflowTrigger(w: Workflow): string {
  const s = slug(w.name);
  const note = `# Each [agent] step runs as its OWN claude session (ai-fact orchestrate), handing off down the line.\n`;
  const run = `ai-fact run ${s} KEY   # KEY = the ticket, e.g. PROJ-1234`;
  if (w.trigger === "jira") {
    return (
      note +
      `# Poll every 10 min; run the workflow on each newly-matched ticket.\n# JQL: ${w.jql || ""}\n` +
      `*/10 * * * * ~/run-workflow.sh ${s}\n\n# run-workflow.sh: for each new KEY the JQL returns:\n` +
      run
    );
  }
  return note + `# Run it on one ticket:\n` + run;
}

/** The workflows a task finished in w may move to, as its run-spec names them: each one that still exists, never w. */
export function nextOf(w: Workflow): { id: string; slug: string; name: string; desc: string }[] {
  return (w.next || [])
    .filter((id) => id !== w.id)
    .map((id) => state.workflows.find((x) => x.id === id))
    .filter((x): x is Workflow => Boolean(x))
    .map((x) => ({ id: x.id, slug: slug(x.name), name: x.name || "", desc: x.desc || "" }));
}

export interface InstallFile {
  path: string;
  content: string;
}

export interface Selection {
  kind: string;
  slug: string;
  files: InstallFile[];
  run?: Record<string, unknown>;
}

/** What Install sends for the selected watcher ("<id>"), workflow ("wf:<id>") or agent ("ag:<id>"). */
export function curSel(sel?: string): Selection | null {
  const e = sel || ui.selExp || "";
  if (e.startsWith("ag:")) {
    const a = state.agents.find((x) => x.id === e.slice(3));
    if (!a) return null;
    return { kind: "agent", slug: slug(a.name), files: [{ path: `~/.claude/agents/${slug(a.name)}.md`, content: genAgent(a) }] };
  }
  if (e.startsWith("wf:")) {
    const w = state.workflows.find((x) => x.id === e.slice(3));
    if (!w) return null;
    const ags = wfAgentIds(w)
      .map(agentOf)
      .filter((a): a is Agent => Boolean(a));
    const baseTools = [
      "mcp__atlassian__getJiraIssue",
      "mcp__atlassian__searchJiraIssuesUsingJql",
      "mcp__atlassian__addOrEditJiraIssueComment",
      "Bash(ai-fact progress *)",
      "Bash(ai-fact memory *)",
    ];
    const tools = [...baseTools, ...new Set(ags.flatMap(() => agentTools()))];
    const plan = wfSteps(w)
      .filter((s) => s.do)
      .map((s, idx) => {
        const human = s.who === "human";
        const a = human ? undefined : agentOf(s.who);
        return {
          n: idx + 1,
          who: s.who,
          name: human ? "human" : whoName(s.who),
          do: s.do,
          agentFile: human ? null : `~/.claude/agents/${slug(a?.name || "agent")}.md`,
          model: a?.model || "opus",
          effort: effortFor(a?.model, a?.effort),
          tools: human ? [] : [...baseTools, ...agentTools()],
        };
      });
    return {
      kind: "workflow",
      slug: slug(w.name),
      files: [{ path: `~/.claude/skills/${slug(w.name)}/SKILL.md`, content: genWorkflowSkill(w) }],
      run: {
        skillPath: `~/.claude/skills/${slug(w.name)}/SKILL.md`,
        model: ags[0]?.model || "opus",
        tools,
        kind: "workflow",
        steps: plan,
        loop: w.loop || {},
        transition: w.transition || "",
        id: w.id, // a move goes only to the workflow its run-spec was installed from, not another with this slug
        name: w.name || "", // the decider at a task's end says which workflow finished, and what it does
        desc: w.desc || "",
        next: nextOf(w),
        prompt: `Run KEY through the ${w.name || "workflow"} workflow. Do each step as the agent named in [brackets], loop where the skill says to, and stop at [human] steps.`,
      },
    };
  }
  const p = state.playbooks.find((x) => x.id === e) || state.playbooks[0];
  if (!p) return null;
  return {
    kind: "playbook",
    slug: slug(p.name),
    files: [
      { path: `~/.claude/skills/${slug(p.name)}/SKILL.md`, content: genSkill(p) },
      { path: `~/Library/LaunchAgents/com.local.${slug(p.name)}.plist`, content: genPlist(p) },
    ],
    run: {
      skillPath: `~/.claude/skills/${slug(p.name)}/SKILL.md`,
      model: "opus",
      tools: [...toolsFor(p), KNOWLEDGE_TOOL],
      kind: "playbook",
      prompt: `Run the ${p.name || "watcher"} now. Follow the skill. Print only the report.`,
    },
  };
}
