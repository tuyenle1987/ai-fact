// The page's saved state (config.json, or localStorage when there is no server) and the API's replies.

export interface SourceKind {
  name: string;
  target: string;
  tools: string[];
  note?: string;
  setup: string;
}

export interface Source {
  type: string;
  target?: string;
  index?: string;
}

/** A watcher: a scheduled read-only indexer. Saved under `playbooks`, its old name. */
export interface Watcher {
  id: string;
  name: string;
  desc?: string;
  sources: Source[];
  spec?: string;
  freq?: string;
  time?: string;
  dow?: number | string;
  output?: string;
}

export interface Agent {
  id: string;
  name: string;
  persona?: string;
  model?: string;
  effort?: string;
  playbookIds?: string[];
}

export interface Step {
  who: string;
  do: string;
}

export interface Loop {
  from?: string;
  to?: string;
  until?: string;
  max?: string;
}

export interface Workflow {
  id: string;
  name: string;
  desc?: string;
  trigger?: string;
  jql?: string;
  steps?: Step[] | string; // a string: one step per line, from before steps named who runs them
  agentId?: string;
  loop?: Loop;
  transition?: string;
  next?: string[]; // the workflows a task finished here may move on to; empty: it is done here
}

export interface Task {
  id: string;
  ticket: string;
  wfId: string;
  status: string; // queued, running, needs-you, done, failed, or moved (on to another workflow)
  note?: string;
  at?: string;
  started?: number;
  movedTo?: string; // a moved task: the name of the workflow it went to
}

export interface Connector {
  id: string;
  type: string;
  name: string;
  target: string;
  note: string;
  _new?: boolean;
}

/** A playbook written by hand on the page: a SKILL.md it installs. */
export interface HandSkill {
  id: string;
  name: string;
  desc?: string;
  body?: string;
  _new?: boolean;
}

export interface State {
  playbooks: Watcher[];
  agents: Agent[];
  workflows: Workflow[];
  tasks: Task[];
  skills: HandSkill[];
  scripts: string;
  connectors: Connector[];
  trackerBase?: string; // a ticket key links to trackerBase + key; empty: no link
  timeZone?: string; // generated prompts say "Times in <this>."; empty: no such sentence
}

// ---------- replies ----------

export interface Limits {
  cores: number;
  memGB: number | null;
  maxAgents: number;
}

export interface Usage {
  meters?: { label: string; used: number; resets: string }[];
  checked?: number;
}

export interface RunRow {
  slug?: string;
  key?: string;
  status?: string;
  at?: string;
  to?: string; // a "moved" line: the slug and id of the workflow the task went to
  toId?: string;
}

export interface ProgressRow {
  slug?: string;
  key?: string;
  step?: number | string;
  who?: string;
  status?: string;
  said?: string;
  by?: string;
}

export interface LogReply {
  log?: string;
  running?: boolean | null;
}

export interface Reply {
  ok?: boolean;
  error?: string;
  warn?: string;
}

export interface Draft {
  slug: string;
  stuck: string;
  seen: number;
  sessions: number;
  status: string;
  pass: number;
  total: number;
  patched: boolean | null;
  uses: number;
  days?: number; // how many days its moments were seen on: none on a draft from before that rule
  again?: number; // an installed one: how often its mistake was seen again since (none: installed before counting)
}

// A one-line rule discovery offered: where is "every task" (this app's block in ~/.claude/CLAUDE.md) or a playbook's slug
export interface Rule {
  id: string;
  rule: string;
  example?: string;
  where: string;
  ids: string[];
  days: number;
  applied_at?: string | null;
  again?: string[]; // the local day of each time its mistake was seen again after it was applied
}

export interface Term {
  id: string;
  term: string;
  means: string;
  stuck?: string;
  ids: string[];
}

export interface Proposal {
  id: string;
  action: string;
  targets: string[];
  status: string;
  reason?: string;
  from?: string;
  new?: boolean;
  talk?: [string, string][];
  diff?: string;
}

export interface PlaybooksOverview {
  drafts: Draft[];
  installed: Draft[];
  terms: Term[];
  rules?: Rule[];
  rules_in_use?: Rule[];
  proposals: Proposal[];
  last: { discover?: { at: string; moments: number; drafts: number; cost: number } | null };
  schedule: Record<string, string>;
  skills?: { slug: string; name: string; description: string }[];
  running?: boolean;
}

export interface Library {
  total: number;
  items: { slug: string; name: string; description: string }[];
}

export interface LibraryText {
  slug?: string;
  text?: string;
  error?: string;
}

export interface PlaybookView {
  error?: string;
  skill: string;
  meta: {
    status: string;
    stuck: string;
    sessions: number;
    patched?: boolean;
    tests: { pass: boolean; request: string; must: string; why: string; plan: string }[];
  };
  moments: { at: string; kind: string; agent: string; person: string }[];
}

export interface Memory {
  at?: string;
  text: string;
  kind?: string;
  meta?: { space?: string; topic?: string; ref?: string };
}

export interface Recall {
  mode?: string;
  results?: Memory[];
}

export interface KnowledgeTree {
  spaces?: Record<string, { count: number; topics: Record<string, { count: number }> }>;
}

export interface ReasonReply {
  answer?: string;
  error?: string;
  used?: number;
  mode?: "session" | "memory"; // what answered: a copy of the agent's Claude Code session, or its memory
}

/** One message of a chat in the chat box, the advisor's or an agent's. */
export interface ChatLine {
  who: string; // "you", or who answered: "advisor", or the agent's name
  text: string;
  at: string;
}

/** A chat as the server reads it: an answer that lands moves its question from asking into history, in one step. */
export interface ChatSoFar {
  history: ChatLine[]; // the chat's last 50 messages, oldest first
  asking: string | null; // the question being answered now; null when none
  failed?: { q: string; error: string } | null; // the advisor's last turn, when it failed: its question and error
}

export interface AgentChat extends ChatSoFar {
  agent: string;
}

export interface AdvisorStatus extends ChatSoFar {
  canInstall: boolean; // this is macOS or Linux, the systems the advisor installs Claude Code on
  installed: boolean;
  version: string | null;
  loggedIn: boolean;
  installing: boolean;
  signingIn: boolean;
}

export interface AdvisorInstall {
  ok: boolean;
  log: string; // the installer's last lines
  status: AdvisorStatus;
}

export interface AdvisorReply {
  answer?: string;
  error?: string;
}
