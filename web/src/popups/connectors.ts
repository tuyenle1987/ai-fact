// Connectors: named data sources. Watchers pick one per source; each grants its read-only tools.
import { byId, esc, field, maybeId, uid } from "../helpers";
import { SOURCES } from "../sources";
import { save, state } from "../state";
import type { Connector } from "../types";
import { card, closeForm, hideMenu, showForm } from "./frame";

export function openConnectors(): void {
  hideMenu();
  const fcard = card();
  const rows =
    (state.connectors || [])
      .map(
        (cn) =>
          `<div class="item cn-row" data-id="${cn.id}" style="cursor:pointer"><span><span class="nm">${esc(cn.name || SOURCES[cn.type]?.name || cn.type)}</span><br><span class="meta">${esc(SOURCES[cn.type]?.name || cn.type)}${cn.target ? " · " + esc(cn.target) : ""} · ${(SOURCES[cn.type]?.tools || []).length ? SOURCES[cn.type].tools.length + " tool(s)" : "read by hand"}</span></span></div>`,
      )
      .join("") || `<div class="empty">No connectors.</div>`;
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px">Connectors · ${(state.connectors || []).length}</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <p class="hint" style="margin:0 0 10px;line-height:1.5">A connector is a named data source — the kind (Slack, MySQL, Jira…), what to read, and the read-only tool it grants. Watchers pick a connector per source.</p>
      <div class="list" style="max-height:46vh;overflow:auto">${rows}</div>
      <div class="actions"><button class="btn pri" id="cn-new">+ New connector</button></div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  byId("cn-new").onclick = () =>
    openConnEdit({ id: uid(), type: "slack", name: SOURCES.slack.name, target: "", note: SOURCES.slack.note || "", _new: true });
  fcard.querySelectorAll<HTMLElement>(".cn-row").forEach(
    (r) =>
      (r.onclick = () => {
        const cn = state.connectors.find((x) => x.id === r.dataset.id);
        if (cn) openConnEdit(cn);
      }),
  );
}

function openConnEdit(cn: Connector): void {
  const types = Object.keys(SOURCES);
  card().innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><button class="btn sm" id="pop-back">← Connectors</button><button class="btn sm" id="cf-cancel">✕</button></div>
      <b style="font-size:16px">${cn._new ? "+ New connector" : "Edit connector"}</b>
      <label>Name</label><input id="cn-name" value="${esc(cn.name || "")}" placeholder="e.g. Support escalations">
      <label>Kind</label><select id="cn-type">${types.map((t) => `<option value="${t}" ${cn.type === t ? "selected" : ""}>${esc(SOURCES[t].name)}</option>`).join("")}</select>
      <label>What to read (target)</label><input id="cn-target" value="${esc(cn.target || "")}" placeholder="${esc(SOURCES[cn.type]?.target || "")}">
      <label>Note</label><input id="cn-note" value="${esc(cn.note || "")}" placeholder="read-only">
      <p class="hint" id="cn-tools" style="margin:8px 0 0;line-height:1.5"></p>
      <div id="cn-setup" style="margin:8px 0 0;padding:10px 12px;border:1px solid var(--line);border-radius:8px;font-size:12.5px;line-height:1.55"></div>
      <div class="actions"><button class="btn pri" id="cn-save">${cn._new ? "Create" : "Save"}</button>${cn._new ? "" : '<button class="btn danger" id="cn-del">Delete</button>'}<button class="btn" id="cf-cancel2">Cancel</button></div>`;
  showForm();
  const type = field("cn-type"),
    name = field("cn-name"),
    target = byId<HTMLInputElement>("cn-target");
  const showTools = (): void => {
    const t = type.value,
      S = SOURCES[t],
      tools = S?.tools || [],
      scr = state.scripts || "your scripts folder";
    target.placeholder = S?.target || "";
    byId("cn-tools").innerHTML = tools.length
      ? `Grants (read-only): ${tools.map((x) => `<code>${esc(x.replace("{scripts}", scr))}</code>`).join(" · ")}`
      : "No tool wired — the agent reads this kind by hand.";
    const steps = (S?.setup || "No special setup.").replace(/\{scripts\}/g, scr);
    byId("cn-setup").innerHTML = `<b>⚙ How to set up ${esc(S?.name || t)}</b><br>${esc(steps)}`;
  };
  showTools();
  type.onchange = () => {
    if (!name.value) name.value = SOURCES[type.value].name;
    showTools();
  };
  byId("pop-back").onclick = openConnectors;
  byId("cf-cancel").onclick = closeForm;
  byId("cf-cancel2").onclick = closeForm;
  const del = maybeId("cn-del");
  if (del)
    del.onclick = () => {
      state.connectors = state.connectors.filter((x) => x.id !== cn.id);
      save();
      openConnectors();
    };
  byId("cn-save").onclick = () => {
    const data = {
      type: type.value,
      name: (name.value || SOURCES[type.value].name).trim(),
      target: target.value,
      note: field("cn-note").value,
    };
    if (cn._new) state.connectors.push({ id: cn.id, ...data });
    else Object.assign(cn, data);
    save();
    openConnectors();
  };
}
