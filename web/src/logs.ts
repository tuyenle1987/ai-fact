// The two live logs: the one in the corner (a discovery or pruning run) and the one inside a pop-up (a run).
import { getJSON, query } from "./api";
import { byId } from "./helpers";
import { NO_SERVER } from "./sources";
import { stored } from "./state";
import type { LogReply } from "./types";
import { stopLiveLog, ui } from "./ui";

/* ---------- the log in the corner: one discovery / pruning run ---------- */
// Stays until the run ends, through closing the popup and reloading the page: the server says if the
// run is alive. localStorage only remembers a finished run whose log you haven't closed yet.
export const DOCK_KEY = "ai-fact-dock";
export const OLD_DOCK_KEY = "pbp-dock";
const DOCK_NAME: Record<string, string> = { "playbook-miner": "Discovery", "playbook-pruner": "Pruning" };

const logOf = (params: Record<string, string>): Promise<LogReply> => getJSON<LogReply>("/api/log?" + query(params));

export function dockWatch(sl: string): void {
  try {
    localStorage.setItem(DOCK_KEY, sl);
  } catch {
    // storage blocked: the corner log still shows until a reload
  }
  const dock = byId("run-dock"),
    pre = byId("rd-log"),
    st = byId("rd-st"),
    x = byId("rd-x"),
    name = DOCK_NAME[sl] || sl;
  dock.style.display = "block";
  x.style.display = "none";
  st.textContent = `▶ ${name}: loading the log`;
  x.onclick = (e) => {
    e.stopPropagation();
    clearInterval(ui.dockTimer);
    try {
      localStorage.removeItem(DOCK_KEY);
    } catch {
      // storage blocked: nothing was remembered
    }
    dock.style.display = "none";
  };
  byId("rd-bar").onclick = () => {
    pre.style.display = pre.style.display === "none" ? "" : "none";
  };
  clearInterval(ui.dockTimer);
  const tick = async (): Promise<void> => {
    let r: LogReply;
    try {
      r = await logOf({ slug: sl });
    } catch {
      st.textContent = `… ${name}: the local server isn't answering, still trying`;
      return;
    }
    const t = r.log || "",
      bottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 40;
    if (pre.textContent !== t) {
      pre.textContent = t;
      if (bottom) pre.scrollTop = pre.scrollHeight;
    }
    if (r.running) {
      st.textContent = `▶ ${name} running · the log updates every 2s`;
      return;
    }
    clearInterval(ui.dockTimer);
    const end = (t.match(/^=== end: (\S+) ===$/m) || [])[1];
    st.textContent = end === "done" ? `✓ ${name} done` : `✕ ${name} ${end || "stopped before it finished"}`;
    x.style.display = "";
    if (ui.pbRefresh) ui.pbRefresh();
  };
  ui.dockTimer = window.setInterval(() => void tick(), 2000);
  void tick();
}

// after a reload: the run that's still going, else the finished one not closed yet
export async function dockResume(): Promise<void> {
  let sl = stored(DOCK_KEY, OLD_DOCK_KEY);
  for (const s of Object.keys(DOCK_NAME)) {
    try {
      if ((await logOf({ slug: s })).running) {
        sl = s;
        break;
      }
    } catch {
      // not answering: ask about the next one
    }
  }
  if (sl) dockWatch(sl);
}

/* ---------- live run log ---------- */
// Tails a run's log (/api/log) into el every 2s until the runner prints "=== end: <status> ===".
// since = when Run was clicked, so the previous run's log isn't shown. ponytail: one timer, one live log at a time.
export function liveLog(el: HTMLElement, sl: string, key: string, since: number, onEnd?: (status: string) => void): void {
  stopLiveLog();
  el.innerHTML = '<div class="hint ll-st">▶ starting…</div><pre class="runlog"></pre>';
  const pre = el.querySelector("pre") as HTMLPreElement,
    st = el.querySelector(".ll-st") as HTMLElement,
    t0 = Date.now();
  const tick = async (): Promise<void> => {
    if (!document.body.contains(pre)) return stopLiveLog();
    try {
      const t = (await logOf({ slug: sl, key: key || "" })).log || "";
      const m = t.match(/^=== run \S+ \S+ (\S+)/);
      if (since && (!m || new Date(m[1]).getTime() < since - 2000)) {
        // the new run hasn't printed yet
        if (Date.now() - t0 > 60000) {
          st.textContent = `✕ didn't start — see ~/.ai-fact/logs/${sl}.log`;
          stopLiveLog();
        }
        return;
      }
      pre.textContent = t;
      pre.scrollTop = pre.scrollHeight;
      const end = t.match(/^=== end: (\S+) ===$/m);
      st.textContent = end ? (end[1] === "done" ? "✓ " : "✕ ") + end[1] + " — " + sl : "▶ running — " + sl + " (log updates every 2s)";
      if (end) {
        stopLiveLog();
        if (onEnd) onEnd(end[1]);
      }
    } catch {
      st.textContent = "✕ " + NO_SERVER;
      stopLiveLog();
    }
  };
  ui.logTimer = window.setInterval(() => void tick(), 2000);
  void tick();
}
