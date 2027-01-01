// Agents: the characters. Their list, and the form that makes or edits one (it also makes a new workflow).
import { byId, esc, field, maybeId, toast, uid } from "../helpers";
import { effortFor, effortOpts, modelLine, modelOpts } from "../models";
import { avatarSVG } from "../people";
import { app, save, state } from "../state";
import type { Agent, Step } from "../types";
import { ui } from "../ui";
import { card, closeForm, hideMenu, showForm } from "./frame";

export function openAgents(): void {
  hideMenu();
  const fcard = card();
  const rows = state.agents.length
    ? state.agents
        .map(
          (a) =>
            `<div class="item ag-row" data-id="${a.id}" style="cursor:pointer;display:flex;gap:10px;align-items:center">${avatarSVG(a)}<span><span class="nm">${esc(a.name || "Untitled")}</span><br><span class="meta">${esc(modelLine(a))} · ${esc((a.persona || "(no persona)").slice(0, 38))}</span></span></div>`,
        )
        .join("")
    : `<div class="empty">No agents yet.</div>`;
  const cap = app.agentCap,
    full = state.agents.length >= cap,
    lim = app.lim;
  const why = lim
    ? `Cap is ${cap} on this machine — ${lim.cores} CPU cores${lim.memGB ? `, ${lim.memGB} GB RAM` : ""}. Each agent can run its own Claude session, so the limit is 2 per core, held down by RAM (1 per GB).`
    : `Cap is ${cap} agents (about 2 per CPU core). Each agent can run its own Claude session. Start the local server to size it to this machine's RAM.`;
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px">Agents · ${state.agents.length}/${cap}</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <p class="hint" style="margin:0 0 10px;line-height:1.5">${why}${full ? ` <b style="color:#e5533d">— cap reached</b>` : ""}</p>
      <div class="list" style="max-height:44vh;overflow:auto">${rows}</div>
      <div class="actions"><button class="btn pri" id="ag-new" ${full ? 'disabled style="opacity:.5"' : ""}>+ New agent</button></div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  byId("ag-new").onclick = () => openForm("agent");
  fcard.querySelectorAll<HTMLElement>(".ag-row").forEach(
    (r) =>
      (r.onclick = () => {
        const a = state.agents.find((x) => x.id === r.dataset.id);
        if (a) openForm("agent", a);
      }),
  );
}

export function openForm(kind: "agent" | "workflow", edit?: Agent): void {
  if (kind === "agent" && !edit && state.agents.length >= app.agentCap) {
    toast("Agent cap for this machine: " + app.agentCap + " (CPU/RAM)");
    return;
  }
  hideMenu();
  const fcard = card();
  if (kind === "agent") {
    const a: Partial<Agent> = edit || {};
    fcard.innerHTML = `<b style="font-size:16px">${edit ? "Edit agent" : "+ New agent (character)"}</b>
        <div id="cf-avatar" style="display:flex;justify-content:center;margin:8px 0"></div>
        <label>Name</label><input id="cf-name" value="${esc(a.name || "")}" placeholder="e.g. investigator">
        <label>Persona</label><textarea id="cf-persona" placeholder="You investigate read-only. Trace root cause…">${esc(a.persona || "")}</textarea>
        <label>Model</label><select id="cf-model">${modelOpts(a.model)}</select>
        <label>Effort — hair length (max = super saiyan)</label><select id="cf-effort" ${effortFor(a.model, a.effort) ? "" : "disabled"}>${effortOpts(a.model, a.effort)}</select>
        <div class="actions"><button class="btn pri" id="cf-create">${edit ? "Save" : "Create"}</button>${edit ? `<button class="btn danger" id="cf-del">Delete</button>` : ""}<button class="btn" id="cf-cancel">Cancel</button></div>`;
  } else {
    fcard.innerHTML = `<b style="font-size:16px">+ New workflow (factory)</b>
        <label>Name</label><input id="cf-name" placeholder="e.g. Tackle a bug ticket">
        <label>What it does</label><input id="cf-desc" placeholder="one line">
        <label>Trigger</label><select id="cf-trigger"><option value="manual">Manual — I hand it a ticket</option><option value="jira">Ticket query (JQL)</option></select>
        <label>Steps — one per line (start a line with "human:" for a human step)</label>
        <textarea id="cf-steps" placeholder="Investigate the ticket
Review the result
human: approve and merge"></textarea>
        <div class="actions"><button class="btn pri" id="cf-create">Create</button><button class="btn" id="cf-cancel">Cancel</button></div>`;
  }
  showForm();
  if (kind === "agent") {
    const prev = (): void => {
      byId("cf-avatar").innerHTML = avatarSVG(
        { effort: field("cf-effort").value, _idx: edit ? state.agents.indexOf(edit) : state.agents.length },
        96,
      );
    };
    ["cf-name", "cf-effort"].forEach((id) => {
      const el = maybeId(id);
      if (el) {
        el.oninput = prev;
        el.onchange = prev;
      }
    });
    const mEl = field("cf-model"),
      eEl = field("cf-effort");
    mEl.onchange = () => {
      const e = effortFor(mEl.value, eEl.value);
      eEl.innerHTML = effortOpts(mEl.value, e);
      eEl.disabled = !e;
      prev();
    };
    prev();
  }
  byId("cf-cancel").onclick = closeForm;
  const del = maybeId("cf-del");
  if (del && edit)
    del.onclick = () => {
      state.agents = state.agents.filter((x) => x.id !== edit.id);
      save();
      closeForm();
      ui.paint();
    };
  byId("cf-create").onclick = () => {
    if (kind === "agent") {
      const data = {
        name: (field("cf-name").value || "agent").trim(),
        persona: field("cf-persona").value,
        model: field("cf-model").value,
        effort: field("cf-effort").value,
      };
      if (edit) Object.assign(edit, data);
      else state.agents.push({ id: uid(), playbookIds: state.playbooks.map((p) => p.id), ...data });
    } else {
      const first = state.agents[0]?.id || "human";
      const steps: Step[] = (field("cf-steps").value || "")
        .split("\n")
        .map((l) => l.trim())
        .filter(Boolean)
        .map((l) => (/^human:/i.test(l) ? { who: "human", do: l.replace(/^human:/i, "").trim() } : { who: first, do: l }));
      if (!steps.length) steps.push({ who: first, do: "" });
      state.workflows.push({
        id: uid(),
        name: (field("cf-name").value || "workflow").trim(),
        desc: field("cf-desc").value,
        trigger: field("cf-trigger").value,
        jql: 'assignee = currentUser() AND status = "To Do" AND labels = agent',
        steps,
        loop: { from: "", to: "", until: "", max: "" },
        transition: "",
      });
    }
    save();
    closeForm();
    ui.paint();
  };
}
