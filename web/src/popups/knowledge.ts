// Knowledge: what the watchers index as they run — spaces, topics and entries, searchable by meaning.
import { getJSON, query } from "../api";
import { byId, esc, field } from "../helpers";
import { app } from "../state";
import type { KnowledgeTree, Memory, Recall } from "../types";
import { card, closeForm, hideMenu, showForm } from "./frame";

const HEAD = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><b style="font-size:16px">🧠 Knowledge</b><button class="btn sm" id="cf-cancel">✕</button></div>`;

const renderList = (rs: Memory[]): string =>
  rs.length
    ? rs
        .map((x) => {
          const m = x.meta || {},
            ref = m.ref;
          const link =
            ref && /^https?:/.test(ref)
              ? ` <a href="${esc(ref)}" target="_blank" rel="noopener">ref</a>`
              : ref
                ? ` <span class="hint">${esc(ref)}</span>`
                : "";
          return `<div style="padding:8px 0;border-top:1px solid var(--line)"><span class="pill">${esc(m.space || "unfiled")}${m.topic ? " / " + esc(m.topic) : ""}</span> <span class="hint">${esc((x.at || "").replace("T", " ").slice(0, 16))}</span><br>${esc(x.text)}${link}</div>`;
        })
        .join("")
    : `<div class="empty" style="padding:4px">nothing here</div>`;

export function openKnowledge(): void {
  hideMenu();
  const fcard = card();
  if (!app.server) {
    fcard.innerHTML = `${HEAD}
        <p class="hint" style="line-height:1.5">The knowledge layer is what the playbooks index as they run — spaces → topics → entries, searchable by meaning. Start the local server (<code>ai-fact serve</code>) to browse and search it; the shared page has no backend.</p>`;
    showForm();
    byId("cf-cancel").onclick = closeForm;
    return;
  }
  fcard.innerHTML = `${HEAD}
      <div style="display:flex;gap:6px;margin-bottom:8px"><input id="kl-q" placeholder="search everything by meaning…" style="flex:1"><button class="btn pri" id="kl-go">Search</button></div>
      <div id="kl-out" style="max-height:52vh;overflow:auto"><div class="empty" style="padding:4px">loading…</div></div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  const out = byId("kl-out");
  const entries = (space: string, topic: string): void => {
    out.innerHTML = `<div class="hint">…</div>`;
    void getJSON<Recall>("/api/knowledge?" + query({ space, topic })).then((d) => {
      out.innerHTML = `<button class="btn sm" id="kl-back">← all</button> <b>${esc(space)} / ${esc(topic)}</b>` + renderList(d.results || []);
      byId("kl-back").onclick = tree;
    });
  };
  const tree = (): Promise<void> =>
    getJSON<KnowledgeTree>("/api/knowledge")
      .then((d) => {
        const sp = d.spaces || {};
        if (!Object.keys(sp).length) {
          out.innerHTML = `<div class="empty" style="padding:4px">empty — playbooks fill this as they run</div>`;
          return;
        }
        out.innerHTML = Object.keys(sp)
          .map(
            (s) =>
              `<div style="margin-bottom:10px"><div style="font-weight:700;margin-bottom:4px">${esc(s)} <span class="hint">(${sp[s].count})</span></div>${Object.keys(
                sp[s].topics,
              )
                .map(
                  (t) =>
                    `<button class="btn sm kl-topic" data-space="${esc(s)}" data-topic="${esc(t)}" style="margin:0 6px 6px 0">${esc(t)} · ${sp[s].topics[t].count}</button>`,
                )
                .join("")}</div>`,
          )
          .join("");
        out.querySelectorAll<HTMLElement>(".kl-topic").forEach(
          (b) => (b.onclick = () => entries(b.dataset.space as string, b.dataset.topic as string)),
        );
      })
      .catch(() => {
        out.innerHTML = `<div class="empty" style="padding:4px">need the local server</div>`;
      });
  const search = (): void => {
    const q = field("kl-q").value;
    if (!q) {
      void tree();
      return;
    }
    out.innerHTML = `<div class="hint">…</div>`;
    getJSON<Recall>("/api/search?" + query({ q, k: "15" }))
      .then((d) => {
        out.innerHTML = `<div class="hint" style="margin-bottom:6px">${esc(d.mode || "")}</div>` + renderList(d.results || []);
      })
      .catch(() => {
        out.innerHTML = `<div class="empty">search needs the server</div>`;
      });
  };
  byId("kl-go").onclick = search;
  byId("kl-q").addEventListener("keydown", (e) => {
    if (e.key === "Enter") search();
  });
  void tree();
}
