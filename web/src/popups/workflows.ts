// Workflows: the buildings. Their list and the editor for one: steps, who runs each, the loop, the move-to,
// and the workflows a finished task may move on to.
import { byId, esc, field, maybeId } from "../helpers";
import { save, state } from "../state";
import type { Loop, Workflow } from "../types";
import { ensureSteps, stepNumOpts, stepRows, wfAgentsLabel, wfSteps } from "../workflow";
import { openExport } from "./export";
import { openForm } from "./agents";
import { card, closeForm, hideMenu, showForm } from "./frame";

const NO_LOOP = (): Loop => ({ from: "", to: "", until: "", max: "" });

// one box per other workflow that exists: a deleted one's id leaves next the next time a box changes
function nextBoxes(w: Workflow): string {
  const others = state.workflows.filter((x) => x.id !== w.id);
  return others.length
    ? others
        .map(
          (x) =>
            `<label style="display:flex;align-items:center;gap:6px;margin:4px 0;text-transform:none;letter-spacing:0;font-weight:400;font-size:13px;color:var(--fg)"><input type="checkbox" class="w-next" data-id="${esc(x.id)}" ${(w.next || []).includes(x.id) ? "checked" : ""} style="width:auto;margin:0">${esc(x.name || "Untitled")}</label>`,
        )
        .join("")
    : `<div class="hint">No other workflows yet.</div>`;
}

function wfEditor(w: Workflow): string {
  const steps = ensureSteps(w),
    loop = (w.loop ||= NO_LOOP());
  return `<div class="card">
    <label>Name</label><input id="w-name" value="${esc(w.name)}" placeholder="e.g. Triage bug ticket">
    <label>What it does</label><input id="w-desc" value="${esc(w.desc)}" placeholder="one line">
    <label>Trigger</label>
    <select id="w-trigger">
      <option value="manual" ${w.trigger === "manual" ? "selected" : ""}>Manual — I hand it one ticket</option>
      <option value="jira" ${w.trigger === "jira" ? "selected" : ""}>Ticket query — pick up tickets matching a JQL</option>
    </select>
    <div id="w-jql-wrap" style="${w.trigger === "jira" ? "" : "display:none"}">
      <label>JQL</label><input id="w-jql" value="${esc(w.jql)}">
    </div>
    <label>Steps — each names who runs it, in order</label>
    <div id="w-steps-list">${stepRows(w)}</div>
    <button class="btn" id="w-add-step" style="margin-top:6px;width:100%">+ add step</button>
    <p class="hint" style="margin:6px 0 0">Pick an agent per step, or <b>human</b> to stop and wait. Different agents = they hand off on the ticket.</p>
    <label>Loop (optional)</label>
    <div class="looprow" style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;font-size:13px;color:var(--muted)">
      repeat <select id="w-loop-from" style="max-width:66px">${stepNumOpts(steps.length, loop.from)}</select>
      to <select id="w-loop-to" style="max-width:66px">${stepNumOpts(steps.length, loop.to)}</select>
      until <input id="w-loop-until" value="${esc(loop.until || "")}" placeholder="e.g. reviewer says PASS" style="flex:1;min-width:130px">
      max <input id="w-loop-max" type="number" min="1" value="${esc(loop.max || "")}" placeholder="3" style="width:52px"> rounds
    </div>
    <label>When done, move ticket to (optional — blank = leave it where it is)</label>
    <input id="w-transition" value="${esc(w.transition)}" placeholder="e.g. In Review   (blank = never auto-close)">
    <label>When a task finishes here, it can move to:</label>
    <div id="w-next">${nextBoxes(w)}</div>
    <p class="hint" style="margin:6px 0 0">None ticked: the task is done here. Some ticked: after the team meeting, Claude decides if the task is done or moves, with everything it posted, to one of them (at most 10 moves a day per ticket).</p>
    <div class="actions">
      <button class="btn pri" id="go-export-wf">View generated files →</button>
      <button class="btn danger" id="del-wf">Delete</button>
    </div>
  </div>`;
}

export function openWorkflows(): void {
  hideMenu();
  const fcard = card();
  const rows = state.workflows.length
    ? state.workflows
        .map(
          (w) =>
            `<div class="item wf-row" data-id="${w.id}" style="cursor:pointer"><span><span class="nm">${esc(w.name || "Untitled")}</span><br><span class="meta">${w.trigger === "jira" ? "ticket trigger" : "manual"} · ${esc(wfAgentsLabel(w))} · ${wfSteps(w).length} step(s)</span></span></div>`,
        )
        .join("")
    : `<div class="empty">No workflows yet.</div>`;
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><b style="font-size:16px">Workflows · ${state.workflows.length}</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <div class="list" style="max-height:48vh;overflow:auto">${rows}</div>
      <div class="actions"><button class="btn pri" id="wf-new">+ New workflow</button></div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  byId("wf-new").onclick = () => openForm("workflow");
  fcard.querySelectorAll<HTMLElement>(".wf-row").forEach(
    (r) =>
      (r.onclick = () => {
        const w = state.workflows.find((x) => x.id === r.dataset.id);
        if (w) openWfEdit(w);
      }),
  );
}

function openWfEdit(w: Workflow): void {
  const steps = ensureSteps(w),
    loop = (w.loop ||= NO_LOOP());
  card().innerHTML =
    `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><button class="btn sm" id="pop-back">← Workflows</button><button class="btn sm" id="cf-cancel">✕</button></div>` +
    wfEditor(w);
  showForm();
  byId("cf-cancel").onclick = closeForm;
  byId("pop-back").onclick = openWorkflows;
  const g = field;
  g("w-name").addEventListener("input", () => {
    w.name = g("w-name").value;
    save();
  });
  g("w-desc").addEventListener("input", () => {
    w.desc = g("w-desc").value;
    save();
  });
  g("w-trigger").addEventListener("change", () => {
    w.trigger = g("w-trigger").value;
    save();
    const wr = maybeId("w-jql-wrap");
    if (wr) wr.style.display = w.trigger === "jira" ? "" : "none";
  });
  const jq = maybeId<HTMLInputElement>("w-jql");
  if (jq)
    jq.addEventListener("input", () => {
      w.jql = jq.value;
      save();
    });
  const reLoop = (): void => {
    const n = steps.length,
      f = maybeId("w-loop-from"),
      t = maybeId("w-loop-to");
    if (f) f.innerHTML = stepNumOpts(n, loop.from);
    if (t) t.innerHTML = stepNumOpts(n, loop.to);
  };
  const list = byId("w-steps-list");
  function wireSteps(): void {
    list.querySelectorAll<HTMLInputElement>(".w-do").forEach(
      (el) =>
        (el.oninput = () => {
          steps[+(el.dataset.i as string)].do = el.value;
          save();
        }),
    );
    list.querySelectorAll<HTMLSelectElement>(".w-who").forEach(
      (el) =>
        (el.onchange = () => {
          steps[+(el.dataset.i as string)].who = el.value;
          save();
        }),
    );
    list.querySelectorAll<HTMLElement>(".w-rm").forEach(
      (el) =>
        (el.onclick = () => {
          steps.splice(+(el.dataset.i as string), 1);
          save();
          reSteps();
        }),
    );
  }
  function reSteps(): void {
    list.innerHTML = stepRows(w);
    wireSteps();
    reLoop();
  }
  wireSteps();
  byId("w-add-step").onclick = () => {
    steps.push({ who: state.agents[0]?.id || "human", do: "" });
    save();
    reSteps();
  };
  (["from", "to", "until", "max"] as const).forEach((k) => {
    const el = maybeId<HTMLInputElement | HTMLSelectElement>("w-loop-" + k);
    if (el)
      el.addEventListener(el.tagName === "SELECT" ? "change" : "input", () => {
        loop[k] = el.value;
        save();
      });
  });
  g("w-transition").addEventListener("input", () => {
    w.transition = g("w-transition").value;
    save();
  });
  const nextList = byId("w-next");
  nextList.querySelectorAll<HTMLInputElement>(".w-next").forEach(
    (el) =>
      (el.onchange = () => {
        w.next = Array.from(nextList.querySelectorAll<HTMLInputElement>(".w-next:checked")).map((x) => x.dataset.id as string);
        save();
      }),
  );
  byId("del-wf").onclick = () => {
    state.workflows = state.workflows.filter((x) => x.id !== w.id);
    save();
    openWorkflows();
  };
  byId("go-export-wf").onclick = () => openExport("wf:" + w.id);
}
