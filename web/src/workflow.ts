// What a watcher, agent or workflow in the state means: names, steps, schedules and the tools they get.
import { esc } from "./helpers";
import { DOW, SCRIPTS_DEFAULT, SOURCES } from "./sources";
import { state } from "./state";
import type { Agent, Step, Watcher, Workflow } from "./types";

export function agentName(id: string): string {
  return state.agents.find((a) => a.id === id)?.name || "no agent";
}

export function agentOf(id: string | undefined): Agent | undefined {
  return state.agents.find((a) => a.id === id);
}

export function whoName(id: string | undefined): string {
  return id === "human" ? "human" : agentName(id as string);
}

export function wfSteps(w: Workflow): Step[] {
  if (Array.isArray(w.steps)) return w.steps;
  const def = w.agentId || state.agents[0]?.id || "human";
  return (w.steps || "")
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean)
    .map((d) => ({ who: def, do: d }));
}

/** The workflow's steps as an array saved on it, so editing them edits the workflow. */
export function ensureSteps(w: Workflow): Step[] {
  if (!Array.isArray(w.steps)) w.steps = wfSteps(w);
  return w.steps;
}

export function wfAgentIds(w: Workflow): string[] {
  return [...new Set(wfSteps(w).map((s) => s.who).filter((id) => id && id !== "human" && state.agents.some((a) => a.id === id)))];
}

export function wfAgentsLabel(w: Workflow | undefined): string {
  if (!w) return "";
  const n = wfAgentIds(w).map(agentName);
  const h = wfSteps(w).some((s) => s.who === "human");
  return (n.length ? n.join(", ") : "no agents") + (h ? " +human" : "");
}

export function whoOptions(sel: string): string {
  const ags = state.agents
    .map((a) => `<option value="${a.id}" ${sel === a.id ? "selected" : ""}>${esc(a.name || "Untitled")}</option>`)
    .join("");
  return ags + `<option value="human" ${sel === "human" ? "selected" : ""}>— human —</option>`;
}

export function stepNumOpts(n: number, sel: string | undefined): string {
  let o = `<option value="">—</option>`;
  for (let i = 1; i <= n; i++) o += `<option value="${i}" ${String(sel) === String(i) ? "selected" : ""}>${i}</option>`;
  return o;
}

export function stepRows(w: Workflow): string {
  const rows = wfSteps(w);
  if (!rows.length) return `<div class="empty" style="padding:6px">No steps yet.</div>`;
  return rows
    .map(
      (s, i) => `<div class="steprow" style="display:flex;gap:6px;margin-bottom:6px;align-items:center">
    <span class="num" style="color:var(--muted);min-width:14px">${i + 1}</span>
    <select class="w-who" data-i="${i}" style="max-width:120px">${whoOptions(s.who)}</select>
    <input class="w-do" data-i="${i}" value="${esc(s.do)}" placeholder="what happens here" style="flex:1">
    <button class="btn danger w-rm" data-i="${i}" style="padding:2px 9px">✕</button>
  </div>`,
    )
    .join("");
}

export function schedText(p: Pick<Watcher, "freq" | "time" | "dow">): string {
  if (p.freq === "hourly") return "every hour";
  if (p.freq === "weekly") return `${DOW[Number(p.dow)]} ${p.time || "09:00"}`;
  return `daily ${p.time || "09:00"}`;
}

const withScripts = (t: string): string => t.replace("{scripts}", state.scripts || SCRIPTS_DEFAULT);

export function toolsFor(p: Watcher): string[] {
  const set = new Set<string>();
  (p.sources || []).forEach((s) => (SOURCES[s.type]?.tools || []).forEach((t) => set.add(withScripts(t))));
  return [...set];
}

export function agentTools(): string[] {
  const set = new Set<string>();
  (state.playbooks || []).forEach((p) => toolsFor(p).forEach((t) => set.add(t))); // generic: every agent carries ALL playbooks
  return [...set];
}

// What a ▶ run may use: every connector's read-only tools. Not "web": a run that reads
// your data should not also be able to send it to any URL.
export function connectorTools(): string[] {
  const set = new Set<string>();
  (state.connectors || [])
    .filter((c) => c.type !== "web")
    .forEach((c) => (SOURCES[c.type]?.tools || []).forEach((t) => set.add(withScripts(t))));
  return [...set];
}
