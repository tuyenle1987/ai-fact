// The kinds of source a watcher reads, the schedules, the task statuses, and the help texts.
import type { SourceKind } from "./types";

export const SOURCES: Record<string, SourceKind> = {
  slack: {
    name: "Slack channel",
    target: "a channel id or name",
    tools: [],
    note: "read-only",
    setup:
      "Give Claude read access to your Slack workspace: add the Slack connector at claude.ai/customize/connectors (or install a Slack MCP / CLI). The read access is set up in Claude, not here — this connector only names the channel. Put the channel id or name in the target.",
  },
  jira: {
    name: "Jira (JQL)",
    target: "a JQL query",
    tools: ["mcp__atlassian__searchJiraIssuesUsingJql", "mcp__atlassian__getJiraIssue"],
    setup:
      "Add Atlassian's MCP server to Claude Code (claude mcp add) under the name atlassian: runs allow its tools only by the names mcp__atlassian__*. No install and no keys here. Put a JQL query in the target.",
  },
  confluence: {
    name: "Confluence",
    target: "a space key or CQL",
    tools: ["mcp__atlassian__searchConfluence", "mcp__atlassian__getConfluenceContent"],
    setup:
      "Add Atlassian's MCP server to Claude Code (claude mcp add) under the name atlassian, as for Jira: runs allow its tools only by the names mcp__atlassian__*. No install and no keys here. Put a space key or CQL in the target.",
  },
  mysql: {
    name: "MySQL",
    target: "a table / what to read",
    tools: ["Bash({scripts} mysql *)"],
    note: "read-only (wrapper refuses writes)",
    setup:
      "1) Install a MySQL client (macOS: brew install mysql-client; Debian/Ubuntu: apt install default-mysql-client). 2) Make a READ-ONLY database user and put its login in ~/.my.cnf (chmod 600) — no password is stored in this app. 3) The read-only mysql wrapper ships with the platform (ai-fact connector mysql), so it's already here. 4) Put the table or what to read in the target.",
  },
  postgres: {
    name: "Postgres",
    target: "a table / what to read",
    tools: ["Bash({scripts} postgres *)"],
    note: "read-only (wrapper refuses writes)",
    setup:
      "1) Install psql (macOS: brew install libpq; Debian/Ubuntu: apt install postgresql-client). 2) Make a READ-ONLY role; put its login in ~/.pgpass (chmod 600) or the PGHOST/PGUSER/PGDATABASE env vars. 3) The read-only postgres wrapper ships with the platform (ai-fact connector postgres). 4) Put the table or what to read in the target.",
  },
  temporal: {
    name: "Temporal",
    target: "a workflow or schedule id",
    tools: ["Bash({scripts} temporal *)"],
    note: "read verbs only",
    setup:
      "1) Install the Temporal CLI (macOS: brew install temporal). 2) Point it at your cluster once with `temporal env set` (address, namespace, any API key). 3) The read-only temporal wrapper ships with the platform (ai-fact connector temporal: list/describe/show only). 4) Put the workflow or schedule id in the target.",
  },
  newrelic: {
    name: "New Relic (NRQL)",
    target: "an NRQL query",
    tools: ["Bash(newrelic nrql query *)"],
    setup:
      "1) Install the New Relic CLI (macOS: brew install newrelic-cli). 2) Export NEW_RELIC_API_KEY and NEW_RELIC_ACCOUNT_ID in the shell that runs the playbooks. 3) Put your NRQL in the target. (nrql query is read-only.)",
  },
  git: {
    name: "GitHub / Git repo",
    target: "owner/repo, or a local path",
    tools: ["Bash({scripts} github *)"],
    note: "read verbs only",
    setup:
      "1) Install the GitHub CLI (macOS: brew install gh) and run `gh auth login`. 2) Clone any repo you want local history for, anywhere. 3) The read-only github wrapper ships with the platform (ai-fact connector github: gh/git read verbs only). 4) Put owner/repo (for GitHub) or a local path (for git) in the target.",
  },
  web: {
    name: "Web URL",
    target: "https://…",
    tools: ["WebFetch"],
    setup: "No setup — WebFetch is built in. Put the URL in the target.",
  },
  memory: {
    name: "Agent memory & index",
    target: "recent runs / stuck-points",
    tools: ["Bash(ai-fact memory *)", "Bash(ai-fact knowledge *)"],
    note: "the platform's own memory",
    setup:
      "No setup — reads the platform's own index.db via ai-fact memory / ai-fact knowledge, which ship with it. Put what to look at in the target.",
  },
};

export const FREQ: Record<string, string> = { hourly: "hourly", daily: "daily", weekly: "weekly" };
export const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
// {scripts} in a tool above: the command that runs the read-only connector wrappers
export const SCRIPTS_DEFAULT = "ai-fact connector";
export const OLD_SCRIPTS_DEFAULT = "~/ai-fact/connectors"; // a page saved before the rename has this
export const STATUSES = ["queued", "running", "needs-you", "done", "failed", "moved"];
export const STATUS_LABEL: Record<string, string> = {
  queued: "Queued",
  running: "Running",
  "needs-you": "Needs you",
  done: "Done",
  failed: "Failed",
  moved: "Moved",
};
export const TASKS_HINT =
  "A task is one ticket run through one workflow. Several tasks can run at the same time, each with its own log. An agent works on one task at a time, so a task waits when its next agent is busy on another one. When a task's agents are done, they meet in the square and suggest playbook changes, which wait for your OK in Playbooks.";
export const MEETING_HELP =
  "<b>Team meeting</b> → when a task's agents have done their last step, they meet in the square in its building. If the workflow ends with a human step, they meet just before it. Each says what the run taught it, hearing the ones before it, then each answers everyone once. A note-taker checks that against what the steps did and turns it into playbook changes: rules added to one playbook, or a new playbook. Nothing changes until you approve it in Main Hall → Playbooks, and approving only adds lines. Approved rules go to that workflow's agents on every later run.";
export const PARALLEL_HELP =
  "<b>Several tasks at once</b> → each task is its own run with its own log, so tickets run side by side. An agent is one Claude Code session, so it does one step at a time: when two tasks need the same agent, the second waits until it is free. More agents means more steps at once. One ticket runs once at a time; a second Run on it is refused.";
export const NO_SERVER = "need the local server (ai-fact serve)";
