// The factory screen: one building's line. Play or scrub its steps, follow it live, or ask an agent about its work.
import { getJSON, post, query } from "../api";
import { factory3d } from "../factory";
import { byId, esc, field, slug, toast } from "../helpers";
import { manaHTML } from "../hud";
import { STATUS_LABEL } from "../sources";
import { state } from "../state";
import { syncTasks } from "../tasks";
import type { ProgressRow, ReasonReply, Recall } from "../types";
import { goTab, ui } from "../ui";
import { agentOf, wfAgentIds, wfSteps, whoName } from "../workflow";

export function paintFactory(): void {
  const m = byId("main");
  if (ui.factoryApi) {
    ui.factoryApi.dispose();
    ui.factoryApi = null;
  }
  if (!state.workflows.length) {
    m.innerHTML = `<h2>Building</h2><p class="lede">A building is one workflow's line. Make a workflow first.</p>`;
    return;
  }
  if (!ui.selFac || !state.workflows.find((w) => w.id === ui.selFac)) ui.selFac = state.workflows[0].id;
  const sel = ui.selFac;
  const w = state.workflows.find((x) => x.id === sel)!;
  const steps = wfSteps(w).filter((s) => s.do);
  m.innerHTML = `<h2>Building</h2>
    <p class="lede">This building is one workflow's line, with an agent standing at every step that has one. Click a step to see its input/output, or ask that agent.</p>
    <div id="fac-stage" style="position:relative;height:62vh;border:1px solid var(--line);border-radius:10px;background:linear-gradient(180deg,var(--bg),var(--panel));overflow:hidden">
      <div id="fac-hud" style="position:absolute;top:12px;left:12px;z-index:4;background:#000a;color:#fff;border-radius:10px;padding:9px 13px;font-size:12.5px;line-height:1.5;pointer-events:none">
        <div style="font-weight:700;font-size:13px" id="hud-name"></div><div id="hud-step"></div><div id="hud-meta" style="opacity:.8"></div><div class="mana-bars">${manaHTML()}</div>
      </div>
      <div id="fac-controls" style="position:absolute;left:0;right:0;bottom:0;z-index:6;background:#000b;color:#fff;padding:10px 14px">
        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
          <button class="btn sm" id="fac-back">← Factory</button>
          <select id="fac-pick" style="max-width:200px;width:auto">${state.workflows.map((x) => `<option value="${x.id}" ${x.id === sel ? "selected" : ""}>${esc(x.name || "Untitled")}</option>`).join("")}</select>
          <button class="btn sm pri" id="fac-play">▶ Play</button>
          <button class="btn sm" id="fac-reset">Reset</button>
          <label style="text-transform:none;font-weight:400;font-size:12px;color:#fff"><input type="checkbox" id="fac-live" style="width:auto;margin-right:4px">live</label>
          <input id="fac-scrub" type="range" min="1" max="${Math.max(steps.length, 1)}" value="1" style="flex:1;min-width:120px">
        </div>
        <div class="hint" id="fac-status" style="color:#cfd4da;margin-top:6px">drag to orbit · scroll to zoom · click an agent to see its I/O or ask it</div>
        <div class="hint" id="fac-queue" style="color:#cfd4da;margin-top:4px"></div>
      </div>
      <div id="fac-ask" style="display:none;position:absolute;top:12px;right:12px;z-index:5;width:300px;max-width:calc(100% - 24px);background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px;box-shadow:0 6px 24px #0003">
        <div style="display:flex;justify-content:space-between;align-items:center"><b id="fac-ask-who">Ask</b><button class="btn sm" id="fac-ask-x">✕</button></div>
        <div class="actions" style="margin:8px 0"><button class="btn sm" data-since="1">Yesterday</button><button class="btn sm" data-since="7">This week</button></div>
        <input id="fac-ask-q" placeholder="ask about its work…" style="margin-bottom:8px">
        <div class="inline" style="gap:6px"><button class="btn sm" id="fac-ask-go" style="flex:1">Recall</button><button class="btn pri sm" id="fac-ask-reason" style="flex:1">Ask (reason)</button></div>
        <div id="fac-ask-out" style="margin-top:10px;max-height:34vh;overflow:auto;font-size:12.5px"></div>
      </div>
    </div>`;
  const pick = field("fac-pick");
  pick.onchange = () => {
    ui.selFac = pick.value;
    paintFactory();
  };
  byId("fac-back").onclick = () => goTab("city");
  const fq = byId("fac-queue");
  const pills = (): void => {
    // redrawn by live mode as statuses change
    const q = state.tasks.filter((t) => t.wfId === sel);
    fq.innerHTML = q.length
      ? "Tasks in this building: " + q.map((t) => `<span class="pill">${esc(t.ticket)} · ${esc(STATUS_LABEL[t.status] || t.status)}</span>`).join("")
      : "No tasks here yet. Add one in Main Hall → Tasks.";
  };
  pills();
  const panel = byId("fac-ask"),
    askOut = byId("fac-ask-out"),
    askQ = field("fac-ask-q");
  let askAgent: string | null = null;
  async function ask(q: string, since: string | null): Promise<void> {
    if (!askAgent) return;
    askOut.textContent = "…";
    try {
      const u: Record<string, string> = { agent: askAgent, q: q || "" };
      if (since) u.since = since;
      const r = await getJSON<Recall>("/api/ask?" + query(u));
      if (!r.results || !r.results.length) {
        askOut.innerHTML = `<div class="empty" style="padding:4px">(${esc(askAgent)} has no memory yet — it fills as the agent works)</div>`;
        return;
      }
      askOut.innerHTML =
        `<div class="hint" style="margin:0 0 6px">${esc(r.mode)}</div>` +
        r.results
          .map(
            (x) =>
              `<div style="padding:6px 0;border-top:1px solid var(--line)"><span class="pill">${esc(x.kind || "note")}</span><span class="hint">${esc((x.at || "").replace("T", " "))}</span><br>${esc(x.text)}</div>`,
          )
          .join("");
    } catch {
      askOut.innerHTML = `<div class="empty" style="padding:4px">need the local server (ai-fact serve) to ask</div>`;
    }
  }
  function openAsk(whoId: string): void {
    if (whoId === "human") {
      toast("that's a human step — that's you");
      return;
    }
    if (!agentOf(whoId)) {
      toast("this step has no agent — pick one in the workflow");
      return;
    }
    askAgent = whoName(whoId);
    byId("fac-ask-who").textContent = askAgent;
    askQ.value = "";
    panel.style.display = "block";
    askOut.innerHTML = `<div class="hint">loading its input/output…</div>`;
    void ask("", null);
  }
  const api = factory3d(byId("fac-stage"), w, openAsk);
  ui.factoryApi = api;
  const status = byId("fac-status"),
    scrub = byId<HTMLInputElement>("fac-scrub"),
    play = byId("fac-play"),
    liveBox = byId<HTMLInputElement>("fac-live");
  const hud = { name: byId("hud-name"), step: byId("hud-step"), meta: byId("hud-meta") };
  const nag = wfAgentIds(w).length,
    nh = steps.filter((s) => s.who === "human").length,
    nmiss = steps.filter((s) => s.who !== "human" && !agentOf(s.who)).length,
    flp = w.loop || {};
  hud.name.textContent = "🏭 " + (w.name || "workflow");
  hud.meta.textContent = `${nag} agent${nag !== 1 ? "s" : ""}${nh ? ` · ${nh} human gate${nh !== 1 ? "s" : ""}` : ""}${nmiss ? ` · ${nmiss} step${nmiss !== 1 ? "s" : ""} with no agent` : ""}${flp.from && flp.to ? ` · loops ${flp.from}–${flp.to}` : ""}`;
  function show(i: number): void {
    const s = steps[i];
    status.textContent = `step ${i + 1}/${steps.length} — ${whoName(s?.who)}: ${s?.do || ""}`.slice(0, 140);
    scrub.value = String(i + 1);
    hud.step.textContent = `▸ step ${i + 1}/${steps.length} · ${whoName(s?.who)}`;
  }
  hud.step.textContent = `▸ step 1/${steps.length} · ${whoName(steps[0]?.who)}`;
  let playT: number | null = null,
    liveT: number | null = null,
    live = false;
  function stopPlay(): void {
    if (playT) {
      clearInterval(playT);
      playT = null;
    }
    api.meet(false);
    play.textContent = "▶ Play";
  }
  scrub.oninput = () => {
    stopPlay();
    const i = +scrub.value - 1;
    api.setStep(i);
    show(i);
  };
  play.onclick = () => {
    if (playT) {
      stopPlay();
      return;
    }
    if (live) {
      liveBox.checked = false;
      live = false;
      if (liveT) {
        clearInterval(liveT);
        liveT = null;
      }
    }
    play.textContent = "⏸ Pause";
    let i = 0;
    api.setStep(0);
    show(0);
    // 4 beats of team meeting once the agents are done, before any last human steps
    const lastAg = steps.map((s) => s.who !== "human").lastIndexOf(true),
      MB = lastAg < 0 ? 0 : 4;
    playT = window.setInterval(() => {
      i = (i + 1) % Math.max(1, steps.length + MB);
      const k = i <= lastAg ? i : i <= lastAg + MB ? -1 : i - MB;
      if (k < 0) {
        api.meet(true);
        status.textContent = "Team meeting: each agent says what this run taught it. Their playbook changes wait for your OK in Playbooks.";
        hud.step.textContent = "▸ team meeting in the square";
        return;
      }
      api.meet(false);
      api.setStep(k);
      show(k);
    }, 1300);
  };
  byId("fac-reset").onclick = () => api.resetView();
  async function pollLive(): Promise<void> {
    syncTasks(pills);
    try {
      const p = await getJSON<Record<string, ProgressRow>>("/api/progress"),
        pre = slug(w.name) + "::"; // every ticket in this building
      const mine = Object.keys(p)
        .filter((k) => k.indexOf(pre) === 0)
        .map((k) => p[k]);
      const on = mine.filter((r) => /^(running|waiting)$/.test(r.status || "")),
        met = mine.filter((r) => r.status === "meeting"),
        mt = met[0];
      const idOf = (nm: string | undefined): string | undefined => wfAgentIds(w).find((id) => whoName(id) === nm);
      // the last words, over who said them. ponytail: one meeting shown at a time
      api.meet(!!mt, mt && idOf(mt.said ? mt.by : mt.who), mt && (mt.said || "…"));
      if (!on.length && !mt) {
        status.textContent = "● live — nothing running in this building";
        hud.step.textContent = "▸ nothing running";
        return;
      }
      const idx = on
        .filter((r) => r.status === "running" && Number(r.step) <= steps.length)
        .map((r) => (typeof r.step === "number" ? r.step : 1) - 1);
      api.setSteps(idx.length ? idx : [0]);
      hud.step.textContent = mt ? "▸ team meeting in the square" : `▸ ${on.length} ticket${on.length > 1 ? "s" : ""} on the line`;
      status.textContent =
        "● live — " +
        [
          ...on.map(
            (r) =>
              `${r.key || "no ticket"}: ${Number(r.step) > steps.length ? "team meeting" : "step " + r.step} ${r.status === "waiting" ? "waiting for" : "·"} ${r.who || ""}`,
          ),
          ...met.map(
            (r) =>
              `${r.key || "no ticket"}: team meeting · ${r.who === "note-taker" ? "the note-taker is writing the playbook changes" : r.who + " is talking"}${r.said ? ` · ${r.by} said: ${r.said.slice(0, 80)}` : ""}`,
          ),
        ].join("  ·  ");
    } catch {
      // the next poll tries again
    }
  }
  liveBox.onchange = () => {
    live = liveBox.checked;
    if (live) {
      stopPlay();
      void pollLive();
      liveT = window.setInterval(() => void pollLive(), 2000);
    } else {
      if (liveT) {
        clearInterval(liveT);
        liveT = null;
      }
      api.meet(false);
    }
  };
  byId("fac-ask-x").onclick = () => (panel.style.display = "none");
  byId("fac-ask-go").onclick = () => void ask(askQ.value, null);
  panel.querySelectorAll<HTMLElement>("[data-since]").forEach((b) => (b.onclick = () => void ask("", b.dataset.since as string)));
  byId("fac-ask-reason").onclick = async () => {
    if (!askAgent) return;
    const q = askQ.value;
    if (!q) {
      askOut.innerHTML = `<div class="empty" style="padding:4px">type a question first</div>`;
      return;
    }
    askOut.textContent = "thinking… (running the agent, ~10-30s)";
    try {
      const r = await post<ReasonReply>("/api/reason", { agent: askAgent, q });
      const from =
        r.mode === "session" ? "answered from its Claude Code session (a copy, so its work goes on)"
        : r.mode === "memory" ? `answered from its memory (reasoned from ${r.used || 0} memories)`
        : ""; // an error reply has no mode: nothing answered
      const hint = from ? `<div class="hint" style="margin-top:6px">${from}</div>` : "";
      askOut.innerHTML = `<div style="white-space:pre-wrap">${esc(r.answer || r.error || "(no answer)")}</div>${hint}`;
    } catch {
      askOut.innerHTML = `<div class="empty" style="padding:4px">need the local server (ai-fact serve) to reason</div>`;
    }
  };
  const baseDispose = api.dispose;
  api.dispose = () => {
    stopPlay();
    if (liveT) clearInterval(liveT);
    baseDispose();
  };
}
