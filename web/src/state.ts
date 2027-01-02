// The page's state: kept in this browser, and saved to the server's config.json when served by ai-fact.
import seed from "../../src/ai_fact/examples/seed.json";
import { uid } from "./helpers";
import { OLD_SCRIPTS_DEFAULT, SCRIPTS_DEFAULT, SOURCES } from "./sources";
import type { Connector, Limits, State } from "./types";

export const KEY = "ai-fact";
export const OLD_KEY = "playbook-platform";
export const SEED = seed as unknown as State; // the ONE copy of the starter examples, shared with `ai-fact setup`

/** Whether ai-fact serve answered, and what this machine allows. */
export const app = { server: false, agentCap: 24, lim: null as Limits | null };

/** localStorage[key], or once, a value saved under the old name: moved to the new one so saved pages keep their data. */
export function stored(key: string, old: string): string | null {
  try {
    const v = localStorage.getItem(key);
    if (v !== null) return v;
    const o = localStorage.getItem(old);
    if (o !== null) {
      localStorage.setItem(key, o);
      localStorage.removeItem(old);
    }
    return o;
  } catch {
    return null; // storage blocked: start empty
  }
}

export function defaultConnectors(): Connector[] {
  return Object.keys(SOURCES).map((t) => ({ id: uid(), type: t, name: SOURCES[t].name, target: "", note: SOURCES[t].note || "" }));
}

export function norm(s: State): State {
  s.agents = s.agents || [];
  // a blank name gets the form's default. String(): a name edited by hand may be any JSON, and a throw drops the state
  for (const a of s.agents) if (!String(a.name ?? "").trim()) a.name = "agent";
  s.workflows = s.workflows || [];
  s.tasks = s.tasks || [];
  s.playbooks = s.playbooks || [];
  s.skills = s.skills || [];
  if (!s.scripts || s.scripts === OLD_SCRIPTS_DEFAULT) s.scripts = SCRIPTS_DEFAULT;
  if (!s.connectors || !s.connectors.length) s.connectors = defaultConnectors();
  return s;
}

export function load(): State {
  try {
    const s = JSON.parse(stored(KEY, OLD_KEY) ?? "null") as State | null;
    if (s && s.playbooks) return norm(s);
  } catch {
    // not JSON: start empty
  }
  return { playbooks: [], agents: [], workflows: [], tasks: [], skills: [], scripts: SCRIPTS_DEFAULT, connectors: [] };
}

export const state: State = load();

/** Swap in another whole state (the server's, or the starter examples) without breaking the imports of `state`. */
export function replaceState(next: State): void {
  const s = state as unknown as Record<string, unknown>;
  for (const k of Object.keys(s)) delete s[k];
  Object.assign(state, next);
}

let pushTimer: number | undefined;
function pushState(): void {
  if (!app.server) return;
  clearTimeout(pushTimer);
  pushTimer = window.setTimeout(() => {
    fetch("/api/state", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(state) }).catch(
      () => {},
    );
  }, 400);
}

export function save(): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    // storage full or blocked: the server's copy still saves
  }
  pushState();
}
