// The page: two screens, the city and one factory; everything else is a pop-up over the city.
import "./styles.css";
import { getJSON } from "./api";
import { hudReview, pollMana } from "./hud";
import { dockResume } from "./logs";
import { advisorOnLoad } from "./popups/advisor";
import { paintCity } from "./screens/city";
import { paintFactory } from "./screens/factory";
import { SEED, app, norm, replaceState, state } from "./state";
import type { Limits, State } from "./types";
import { ui } from "./ui";

function paint(): void {
  if (ui.factoryApi && ui.tab !== "factory") {
    ui.factoryApi.dispose();
    ui.factoryApi = null;
  }
  if (ui.cityApi && ui.tab !== "city") {
    ui.cityApi.dispose();
    ui.cityApi = null;
  }
  document.body.classList.toggle("city-full", ui.tab === "city");
  document.body.classList.toggle("factory-full", ui.tab === "factory");
  if (ui.tab === "factory") paintFactory();
  else paintCity();
}
ui.paint = paint;

async function boot(): Promise<void> {
  try {
    const r = await fetch("/api/ping");
    if (!r.ok) throw new Error("no server");
    await r.json();
    app.server = true;
    try {
      const srv = await getJSON<State | null>("/api/state");
      if (srv && Array.isArray(srv.playbooks)) replaceState(norm(srv));
    } catch {
      // keep this browser's copy
    }
    try {
      const lim = await getJSON<Limits>("/api/limits");
      if (lim && lim.maxAgents) {
        app.agentCap = lim.maxAgents;
        app.lim = lim;
      }
    } catch {
      // keep the default cap
    }
  } catch {
    // a static page: no server, so size the cap from the browser and start from the examples
    app.agentCap = Math.max(2, (navigator.hardwareConcurrency || 4) * 2);
    if (!state.playbooks.length) replaceState(norm(JSON.parse(JSON.stringify(SEED)) as State));
  }
  state.agents.forEach((a) => {
    a.playbookIds = state.playbooks.map((p) => p.id);
  }); // every agent is generic (all playbooks)
  paint();
  if (app.server) void dockResume(); // a discovery still going (or finished, not closed) shows again after a reload
  void advisorOnLoad(); // opens by itself until Claude Code is installed and signed in, and it has said All set
  if (app.server) {
    void pollMana();
    setInterval(() => {
      void pollMana();
      hudReview();
    }, 60000); // the server re-checks usage at most every 5 min
  }
}

void boot();
