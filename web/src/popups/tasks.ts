// Tasks: one ticket run through one workflow. Same list → open pattern as Agents.
import { getJSON } from "../api";
import { byId, esc, field, maybeId, nowStr, slug, ticketKey, uid } from "../helpers";
import { liveLog } from "../logs";
import { STATUSES, STATUS_LABEL, TASKS_HINT } from "../sources";
import { app, save, state } from "../state";
import { startTask, syncTasks } from "../tasks";
import type { PlaybooksOverview, Task } from "../types";
import { wfAgentsLabel } from "../workflow";
import { WIDE, card, closeForm, hideMenu, showForm } from "./frame";
import { openPlaybooks } from "./playbooks";

const RANK: Record<string, number> = { running: 0, "needs-you": 1, queued: 2, failed: 3, done: 4 };

export function openTasks(wfPick?: string): void {
  hideMenu();
  const fcard = card();
  fcard.style.width = WIDE;
  fcard.dataset.task = "";
  const ts = state.tasks.slice().sort((a, b) => (RANK[a.status] ?? 9) - (RANK[b.status] ?? 9));
  const nq = state.tasks.filter((t) => t.status === "queued").length;
  const rows = ts.length
    ? ts
        .map((t) => {
          const w = state.workflows.find((x) => x.id === t.wfId);
          return `<div class="item tk-row" data-id="${t.id}"><span><span class="nm"><span class="sb ${(t.status || "").replace("-", "")}"></span>${esc(t.ticket)}</span><br><span class="meta">${esc(w?.name || "no workflow")} · ${esc(STATUS_LABEL[t.status] || t.status)}${t.note ? " · " + esc(t.note.slice(0, 40)) : ""}</span></span><span class="meta">${esc(t.at || "")}</span></div>`;
        })
        .join("")
    : `<div class="empty">No tasks yet. Add a ticket above.</div>`;
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px">Tasks · ${state.tasks.length}</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <p class="hint" style="margin:0 0 10px;line-height:1.5">${TASKS_HINT}</p>
      <div style="display:flex;gap:6px;flex-wrap:wrap"><input id="tk-key" placeholder="PROJ-1234" style="width:110px"><select id="tk-wf" style="flex:1;width:auto;min-width:150px">${state.workflows.map((w) => `<option value="${w.id}" ${w.id === wfPick ? "selected" : ""}>${esc(w.name || "Untitled")}</option>`).join("") || '<option value="">(no workflows)</option>'}</select><button class="btn" id="tk-add">Add</button>${app.server ? '<button class="btn pri" id="tk-run">▶ Run</button>' : ""}</div>
      <div class="hint" id="tk-msg"></div>
      <div class="list" style="max-height:44vh;overflow:auto;margin-top:8px">${rows}</div>
      ${app.server && nq ? `<div class="actions"><button class="btn" id="tk-all">▶ Run all ${nq} queued</button></div>` : ""}`;
  showForm();
  const msg = (m: string): void => {
    byId("tk-msg").textContent = m;
  };
  byId("cf-cancel").onclick = closeForm;
  const add = (): Task | null => {
    const tk = field("tk-key").value.trim(),
      wf = field("tk-wf").value;
    if (!wf) {
      msg("make a workflow first");
      return null;
    }
    if (!tk) {
      msg("type a ticket key");
      return null;
    }
    const t: Task = { id: uid(), ticket: tk, wfId: wf, status: "queued", note: "", at: nowStr() };
    state.tasks.unshift(t);
    save();
    return t;
  };
  byId("tk-add").onclick = () => {
    if (add()) openTasks(wfPick);
  };
  const rb = maybeId<HTMLButtonElement>("tk-run");
  if (rb)
    rb.onclick = async () => {
      const t = add();
      if (!t) return;
      rb.disabled = true;
      msg("starting " + t.ticket + "…");
      const e = await startTask(t);
      if (e) {
        openTasks(wfPick);
        msg("✕ " + t.ticket + ": " + e);
      } else openTask(t);
    };
  const ab = maybeId<HTMLButtonElement>("tk-all");
  if (ab)
    ab.onclick = async () => {
      ab.disabled = true;
      msg("starting…");
      const errs: string[] = [];
      for (const t of state.tasks.filter((x) => x.status === "queued")) {
        const e = await startTask(t);
        if (e) errs.push(t.ticket + ": " + e);
      }
      openTasks(wfPick);
      if (errs.length) msg("✕ " + errs.join(" · "));
    };
  fcard.querySelectorAll<HTMLElement>(".tk-row").forEach(
    (r) =>
      (r.onclick = () => {
        const t = state.tasks.find((x) => x.id === r.dataset.id);
        if (t) openTask(t);
      }),
  );
  // only while the list is still the open view
  if (app.server)
    syncTasks(() => {
      if (maybeId("tk-add")) openTasks(wfPick);
    });
}

function openTask(t: Task): void {
  const fcard = card();
  fcard.style.width = WIDE;
  fcard.dataset.task = t.id;
  const w = state.workflows.find((x) => x.id === t.wfId),
    key = ticketKey(t.ticket);
  const run = app.server && w && t.status !== "running";
  const base = state.trackerBase || ""; // a ticket links only when a link base is set, and only to http(s)
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><button class="btn sm" id="pop-back">← Tasks</button><button class="btn sm" id="cf-cancel">✕</button></div>
      <b style="font-size:16px">${key && /^https?:/.test(base) ? `<a id="tk-link" target="_blank" rel="noopener">${esc(t.ticket)}</a>` : esc(t.ticket)}</b>
      <div class="hint">${esc(w?.name || "no workflow")}${w ? " · " + esc(wfAgentsLabel(w)) : ""}</div>
      <label>Status</label><select id="tk-status">${STATUSES.map((s) => `<option value="${s}" ${t.status === s ? "selected" : ""}>${STATUS_LABEL[s]}</option>`).join("")}</select>
      <label>Note</label><input id="tk-note" value="${esc(t.note)}" placeholder="note / PR link">
      <div class="actions">${run ? `<button class="btn pri" id="tk-go">${t.status === "needs-you" ? "▶ Continue" : "▶ Run"}</button>` : ""}<button class="btn danger" id="tk-del">Delete</button></div>
      <div class="hint" id="tk-msg"></div><div class="hint" id="tk-meet"></div><div id="tk-log"></div>`;
  showForm();
  const link = maybeId<HTMLAnchorElement>("tk-link");
  if (link) link.href = base + key; // a property, not markup: the base is the user's text
  const here = (): boolean => fcard.dataset.task === t.id && !!maybeId("tk-status");
  byId("cf-cancel").onclick = closeForm;
  byId("pop-back").onclick = () => openTasks();
  const status = field("tk-status"),
    note = field("tk-note");
  status.onchange = () => {
    t.status = status.value;
    t.at = nowStr();
    save();
  };
  note.oninput = () => {
    t.note = note.value;
    save();
  };
  byId("tk-del").onclick = () => {
    state.tasks = state.tasks.filter((x) => x.id !== t.id);
    save();
    openTasks();
  };
  const go = maybeId<HTMLButtonElement>("tk-go");
  if (go)
    go.onclick = async () => {
      go.disabled = true;
      byId("tk-msg").textContent = "starting…";
      const e = await startTask(t);
      if (e) {
        byId("tk-msg").textContent = "✕ " + e;
        go.disabled = false;
      } else openTask(t);
    };
  if (!(app.server && w && key)) return;
  liveLog(byId("tk-log"), slug(w.name), key, t.status === "running" ? t.started || 0 : 0, () =>
    syncTasks(() => {
      if (here()) openTask(t);
    }),
  );
  getJSON<PlaybooksOverview>("/api/playbooks")
    .then((d) => {
      const n = (d.proposals || []).filter((p) => p.action === "learn" && p.from === slug(w.name) + " " + key).length,
        el = maybeId("tk-meet");
      if (n && el && here()) {
        el.innerHTML = `The team met after this run: ${n} playbook change${n > 1 ? "s" : ""} wait${n > 1 ? "" : "s"} for your OK. <button class="btn sm" id="tk-review">Review in Playbooks</button>`;
        byId("tk-review").onclick = () => void openPlaybooks();
      }
    })
    .catch(() => {});
}
