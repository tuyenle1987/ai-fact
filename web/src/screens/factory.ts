// The factory screen: one building's line. Play or scrub its steps, follow it live; a click on an agent opens the
// chat box to it.
import { getJSON } from "../api";
import { factory3d } from "../factory";
import { byId, esc, field, slug, toast } from "../helpers";
import { manaHTML } from "../hud";
import { openChat } from "../popups/chat";
import { openTask } from "../popups/tasks";
import { state } from "../state";
import { statusText, syncTasks } from "../tasks";
import type { ProgressRow } from "../types";
import { goTab, ui } from "../ui";
import { watchWaiting } from "../waiting";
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
      ? "Tasks in this building: " + q.map((t) => `<span class="pill">${esc(t.ticket)} · ${esc(statusText(t))}</span>`).join("")
      : "No tasks here yet. Add one in Main Hall → Tasks.";
  };
  pills();
  function openAsk(whoId: string): void {
    if (whoId === "human") {
      toast("that's a human step — that's you");
      return;
    }
    if (!agentOf(whoId)) {
      toast("this step has no agent — pick one in the workflow");
      return;
    }
    openChat(whoName(whoId));
  }
  const api = factory3d(byId("fac-stage"), w, openAsk);
  ui.factoryApi = api;
  // a "?" over whoever waits for you at a step of this building: a click on it, or on that figure, opens its task
  const refresh = watchWaiting(
    byId("fac-stage"),
    () => state.tasks.filter((t) => t.wfId === sel),
    (ws) =>
      api.asking(
        ws.flatMap(({ task, step }) =>
          step === undefined
            ? []
            : [
                {
                  step,
                  open: () => {
                    goTab("city"); // the task pop-up draws into Main Hall's card, which only the city screen has
                    openTask(task);
                  },
                },
              ],
        ),
      ),
    pills,
  );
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
    syncTasks(refresh);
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
  const baseDispose = api.dispose;
  api.dispose = () => {
    stopPlay();
    if (liveT) clearInterval(liveT);
    baseDispose();
  };
}
