// Watchers: scheduled read-only indexers (saved as `playbooks`, their old name). Their list and editor.
import { byId, esc, field, uid } from "../helpers";
import { DOW, FREQ, SOURCES } from "../sources";
import { save, state } from "../state";
import type { Source, Watcher } from "../types";
import { schedText } from "../workflow";
import { openExport } from "./export";
import { card, closeForm, hideMenu, showForm } from "./frame";

function pbEditor(p: Watcher): string {
  return `<div class="card">
    <label>Name</label><input id="f-name" value="${esc(p.name)}" placeholder="e.g. Support triage">
    <label>What it does</label><input id="f-desc" value="${esc(p.desc)}" placeholder="one line">
    <label>Sources</label>
    <div id="srcs">${(p.sources || []).map((s, i) => srcRow(s, i)).join("")}</div>
    <button class="btn sm" id="add-src">+ add source</button>
    <label>Spec — what to index / what to produce</label>
    <textarea id="f-spec" placeholder="Read the sources above. Pull X. Group by Y. Flag anything that looks like Z. Write a short report.">${esc(p.spec)}</textarea>
    <label>How often</label>
    <div class="freq">
      <select id="f-freq">${Object.keys(FREQ)
        .map((k) => `<option value="${k}" ${p.freq === k ? "selected" : ""}>${FREQ[k]}</option>`)
        .join("")}</select>
      <input id="f-time" type="time" value="${p.time || "09:00"}" ${p.freq === "hourly" ? "disabled" : ""}>
      <select id="f-dow" ${p.freq === "weekly" ? "" : "disabled"}>${DOW.map((d, i) => `<option value="${i}" ${Number(p.dow) === i ? "selected" : ""}>${d}</option>`).join("")}</select>
      <span class="hint" style="align-self:center">${esc(schedText(p))}</span>
    </div>
    <label>Report goes to</label><input id="f-output" value="${esc(p.output)}" placeholder="~/reports/ (and open as a page)">
    <div class="actions">
      <button class="btn pri" id="go-export">View generated files →</button>
      <button class="btn danger" id="del-pb">Delete</button>
    </div>
  </div>`;
}

function srcRow(s: Source, i: number): string {
  return `<div class="srcrow" data-i="${i}">
    <select class="s-conn" title="fill from a connector"><option value="">connector…</option>${(state.connectors || []).map((cn) => `<option value="${cn.id}">${esc(cn.name)}</option>`).join("")}</select>
    <select class="s-type">${Object.keys(SOURCES)
      .map((k) => `<option value="${k}" ${s.type === k ? "selected" : ""}>${SOURCES[k].name}</option>`)
      .join("")}</select>
    <input class="s-target" value="${esc(s.target)}" placeholder="${esc(SOURCES[s.type || "slack"].target)}">
    <input class="s-index" value="${esc(s.index)}" placeholder="what to pull from it">
    <button class="x" title="remove">&times;</button>
  </div>`;
}

export function openWatchers(): void {
  hideMenu();
  const fcard = card();
  const rows = state.playbooks.length
    ? state.playbooks
        .map(
          (p) =>
            `<div class="item pb-row" data-id="${p.id}" style="cursor:pointer"><span><span class="nm">${esc(p.name || "Untitled")}</span><br><span class="meta">${esc(schedText(p))} · ${(p.sources || []).length} source(s)</span></span></div>`,
        )
        .join("")
    : `<div class="empty">No watchers yet.</div>`;
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><b style="font-size:16px">Watchers · ${state.playbooks.length}</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <p class="hint" style="margin:0 0 10px;line-height:1.5">A watcher is a scheduled read-only indexer — on a timer it pulls from its sources and files what it finds into the knowledge layer. (Not an Anthropic "playbook"; that's a skill an agent loads on demand.)</p>
      <div class="list" style="max-height:48vh;overflow:auto">${rows}</div>
      <div class="actions"><button class="btn pri" id="pb-new">+ New watcher</button></div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  byId("pb-new").onclick = () => {
    const p: Watcher = { id: uid(), name: "", desc: "", sources: [], spec: "", freq: "daily", time: "09:00", dow: 1, output: "" };
    state.playbooks.push(p);
    save();
    openWatcher(p);
  };
  fcard.querySelectorAll<HTMLElement>(".pb-row").forEach(
    (r) =>
      (r.onclick = () => {
        const p = state.playbooks.find((x) => x.id === r.dataset.id);
        if (p) openWatcher(p);
      }),
  );
}

function openWatcher(p: Watcher): void {
  const fcard = card();
  fcard.innerHTML =
    `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><button class="btn sm" id="pop-back">← Watchers</button><button class="btn sm" id="cf-cancel">✕</button></div>` +
    pbEditor(p);
  showForm();
  byId("cf-cancel").onclick = closeForm;
  byId("pop-back").onclick = openWatchers;
  const bind = (id: string, k: "name" | "desc" | "spec" | "output"): void => {
    const el = field(id);
    el.addEventListener("input", () => {
      p[k] = el.value;
      save();
    });
  };
  bind("f-name", "name");
  bind("f-desc", "desc");
  bind("f-spec", "spec");
  bind("f-output", "output");
  const freq = field("f-freq"),
    time = field("f-time"),
    dow = field("f-dow");
  freq.addEventListener("change", () => {
    p.freq = freq.value;
    save();
    openWatcher(p);
  });
  time.addEventListener("input", () => {
    p.time = time.value;
    save();
  });
  dow.addEventListener("change", () => {
    p.dow = +dow.value;
    save();
  });
  byId("add-src").onclick = () => {
    p.sources.push({ type: "slack", target: "", index: "" });
    save();
    openWatcher(p);
  };
  fcard.querySelectorAll<HTMLElement>("#srcs .srcrow").forEach((row) => {
    const i = +(row.dataset.i as string),
      q = <T extends HTMLElement>(sel: string): T => row.querySelector(sel) as T;
    const sc = q<HTMLSelectElement>(".s-conn"),
      ty = q<HTMLSelectElement>(".s-type"),
      tg = q<HTMLInputElement>(".s-target"),
      ix = q<HTMLInputElement>(".s-index");
    sc.addEventListener("change", () => {
      const cn = (state.connectors || []).find((x) => x.id === sc.value);
      if (cn) {
        p.sources[i].type = cn.type;
        if (cn.target) p.sources[i].target = cn.target;
        save();
        openWatcher(p);
      }
    });
    ty.addEventListener("change", () => {
      p.sources[i].type = ty.value;
      save();
      openWatcher(p);
    });
    tg.addEventListener("input", () => {
      p.sources[i].target = tg.value;
      save();
    });
    ix.addEventListener("input", () => {
      p.sources[i].index = ix.value;
      save();
    });
    q(".x").onclick = () => {
      p.sources.splice(i, 1);
      save();
      openWatcher(p);
    };
  });
  byId("del-pb").onclick = () => {
    state.playbooks = state.playbooks.filter((x) => x.id !== p.id);
    save();
    openWatchers();
  };
  byId("go-export").onclick = () => openExport(p.id);
}
