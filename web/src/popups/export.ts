// Export & run: the real Claude Code files. A watcher runs here; a workflow runs on a ticket from Tasks.
import { post } from "../api";
import { curSel, genAgent, genPlist, genRun, genSkill, genWorkflowSkill, genWorkflowTrigger } from "../generators";
import { byId, esc, field, maybeId, slug, toast } from "../helpers";
import { liveLog } from "../logs";
import { SCRIPTS_DEFAULT } from "../sources";
import { app, save, state } from "../state";
import type { Reply, Workflow } from "../types";
import { ui } from "../ui";
import { card, closeForm, hideMenu, showForm } from "./frame";
import { openTasks } from "./tasks";

function block(title: string, code: string): string {
  return `<div class="exp-item"><h3>${esc(title)} <button class="btn sm" data-copy>Copy</button></h3><pre>${esc(code)}</pre></div>`;
}

async function installSel(): Promise<void> {
  const c = curSel();
  if (!c) {
    toast("nothing selected");
    return;
  }
  try {
    const j = await post<Reply>("/api/install", c);
    toast(j.ok ? "installed " + c.slug + (j.warn ? " — " + j.warn : "") : "error: " + (j.error || "?"));
  } catch {
    toast("install failed — is the server running?");
  }
}

// a watcher; workflows run from Tasks
async function runSel(): Promise<void> {
  const c = curSel();
  if (!c || !c.run) {
    toast("can't run this");
    return;
  }
  try {
    const since = Date.now(),
      j = await post<Reply>("/api/run", { slug: c.slug });
    if (!j.ok) {
      toast("error: " + (j.error || "?"));
      return;
    }
    const el = maybeId("exp-log");
    if (el) liveLog(el, c.slug, "", since);
    else toast("started " + c.slug);
  } catch {
    toast("run failed — is the server running?");
  }
}

export function openExport(sel?: string): void {
  hideMenu();
  const fcard = card();
  fcard.style.width = "min(760px,94%)";
  fcard.dataset.task = "";
  if (sel != null) ui.selExp = sel;
  const nothing = !state.playbooks.length && !state.agents.length && !state.workflows.length;
  if (!nothing && !ui.selExp && !state.playbooks.length)
    ui.selExp = state.workflows.length ? "wf:" + state.workflows[0].id : "ag:" + state.agents[0].id;
  const e = ui.selExp || "",
    kind = e.startsWith("ag:") ? "agent" : e.startsWith("wf:") ? "workflow" : "watcher";
  let body: string,
    w: Workflow | null = null;
  if (nothing) {
    body = `<div class="empty" style="padding:0">Nothing to export yet. Make a watcher or workflow.</div>`;
  } else if (kind === "agent") {
    const a = state.agents.find((x) => x.id === e.slice(3)) || state.agents[0];
    body =
      block(`~/.claude/agents/${slug(a.name)}.md`, genAgent(a)) +
      `<p class="hint">Drop this at the path above. Claude Code loads it as an agent; its watchers and workflows are its skills.</p>`;
  } else if (kind === "workflow") {
    w = state.workflows.find((x) => x.id === e.slice(3)) || state.workflows[0];
    body =
      block(`~/.claude/skills/${slug(w.name)}/SKILL.md`, genWorkflowSkill(w)) +
      block(w.trigger === "jira" ? "trigger (ticket poll)" : "run it on one ticket", genWorkflowTrigger(w)) +
      `<p class="hint">The skill is the steps + the tracking rules. The trigger is how a ticket reaches it. Or just tell Claude Code: "run the ${esc(w.name || "workflow")} on PROJ-1234".</p>`;
  } else {
    const p = state.playbooks.find((x) => x.id === e) || state.playbooks[0];
    body =
      block(`~/.claude/skills/${slug(p.name)}/SKILL.md`, genSkill(p)) +
      block(`~/Library/LaunchAgents/com.local.${slug(p.name)}.plist`, genPlist(p)) +
      block("run it now (test)", genRun(p)) +
      `<p class="hint">Install: save the SKILL.md, save the plist, then <code>launchctl load</code> it. Or tell Claude Code: "install the ${esc(p.name || "watcher")} watcher".</p>`;
  }
  const act = nothing
    ? ""
    : app.server
      ? `<div class="actions" style="margin:12px 0 6px"><button class="btn pri" id="exp-install">Install to Claude Code</button>${kind === "watcher" ? '<button class="btn" id="exp-run">Run now</button>' : kind === "workflow" ? '<button class="btn" id="exp-task">Run on a ticket →</button>' : ""}</div><div id="exp-log"></div>`
      : `<p class="hint" style="margin:12px 0">Open this from <code>ai-fact serve</code> and Install &amp; Run appear here. As a static page, copy the files below.</p>`;
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px">Export &amp; run</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <p class="hint" style="margin:0 0 10px">The real Claude Code files this becomes.</p>
      <label>Showing</label>
      <select id="exp-pick">
        <optgroup label="Watchers">${state.playbooks.map((p) => `<option value="${p.id}" ${e === p.id ? "selected" : ""}>${esc(p.name || "Untitled")}</option>`).join("")}</optgroup>
        <optgroup label="Workflows">${state.workflows.map((x) => `<option value="wf:${x.id}" ${e === "wf:" + x.id ? "selected" : ""}>${esc(x.name || "Untitled")} (workflow)</option>`).join("")}</optgroup>
        <optgroup label="Agents">${state.agents.map((a) => `<option value="ag:${a.id}" ${e === "ag:" + a.id ? "selected" : ""}>${esc(a.name || "Untitled")} (agent)</option>`).join("")}</optgroup>
      </select>
      <label>Connector command</label><input id="exp-scripts" value="${esc(state.scripts || SCRIPTS_DEFAULT)}">
      <p class="hint">The read-only connector wrappers (mysql, postgres, temporal, github) run as this command plus the connector's name.</p>
      <label>Ticket link base</label><input id="exp-tracker" value="${esc(state.trackerBase || "")}" placeholder="e.g. https://your-site.atlassian.net/browse/">
      <p class="hint">A task's ticket links to this plus its key. Blank: no link.</p>
      <label>Time zone</label><input id="exp-tz" value="${esc(state.timeZone || "")}" placeholder="e.g. UTC">
      <p class="hint">Generated prompts say "Times in &lt;this&gt;." Blank: no time-zone line.</p>
      ${act}
      <div class="exp" style="margin-top:12px">${body}</div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  const pick = field("exp-pick"),
    scripts = field("exp-scripts"),
    tracker = field("exp-tracker"),
    tz = field("exp-tz");
  pick.onchange = () => openExport(pick.value);
  scripts.onchange = () => {
    state.scripts = scripts.value;
    save();
    openExport();
  };
  tracker.onchange = () => {
    state.trackerBase = tracker.value.trim();
    save();
  };
  tz.onchange = () => {
    state.timeZone = tz.value.trim();
    save();
    openExport(); // the files shown say the new zone
  };
  const bi = maybeId("exp-install");
  if (bi) bi.onclick = () => void installSel();
  const br = maybeId("exp-run");
  if (br) br.onclick = () => void runSel();
  const bt = maybeId("exp-task");
  if (bt) bt.onclick = () => openTasks(w?.id);
  fcard.querySelectorAll<HTMLElement>("[data-copy]").forEach(
    (b) =>
      (b.onclick = () => {
        const text = b.closest(".exp-item")?.querySelector("pre")?.textContent || "";
        void navigator.clipboard.writeText(text).then(() => toast("copied"));
      }),
  );
}
