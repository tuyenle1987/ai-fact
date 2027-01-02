// The city screen: every workflow is a building, its agents stand at it, free agents walk about, the Main Hall opens
// every pop-up, and the advisor next to it sets up Claude Code. The advisor and every agent talk in the chat box.
import { city3d } from "../city";
import { byId } from "../helpers";
import { hudReview, manaHTML } from "../hud";
import { openAgents, openForm } from "../popups/agents";
import { openAssign } from "../popups/assign";
import { openAdvisor, openChat } from "../popups/chat";
import { openConnectors } from "../popups/connectors";
import { openExport } from "../popups/export";
import { NARROW, closeForm } from "../popups/frame";
import { openHelp } from "../popups/help";
import { openKnowledge } from "../popups/knowledge";
import { openPlaybooks } from "../popups/playbooks";
import { openTask, openTasks } from "../popups/tasks";
import { openWatchers } from "../popups/watchers";
import { openWorkflows } from "../popups/workflows";
import { state } from "../state";
import { goTab, ui } from "../ui";
import { watchWaiting } from "../waiting";
import { agentName } from "../workflow";

const TABS: [go: string, label: string, open: () => unknown][] = [
  ["workflows", "Workflows", openWorkflows],
  ["agents", "Agents", openAgents],
  ["skills", "Playbooks", openPlaybooks],
  ["playbooks", "Watchers", openWatchers],
  ["connectors", "Connectors", openConnectors],
  ["knowledge", "Knowledge", openKnowledge],
  ["tasks", "Tasks", () => openTasks()],
  ["export", "Export & run", () => openExport()],
  ["help", "How it runs", openHelp],
];

export function paintCity(): void {
  const m = byId("main");
  if (ui.cityApi) {
    ui.cityApi.dispose();
    ui.cityApi = null;
  }
  m.innerHTML = `<h2>Factory</h2>
    <p class="lede">Your factory floor. Each building is a workflow. Agents stand at the buildings where they run a step; free agents walk about. Click a building to enter it, or the Main Hall to build.</p>
    <div id="city-stage" style="position:relative;height:66vh;border:1px solid var(--line);border-radius:10px;background:linear-gradient(180deg,#8ec9ff 0%,#cfeaff 55%,var(--panel) 100%);overflow:hidden">
      <div id="city-hud" style="position:absolute;top:12px;left:12px;z-index:4;background:#000a;color:#fff;border-radius:10px;padding:9px 13px;font-size:12.5px;line-height:1.6;pointer-events:none">
        <div style="font-weight:700;font-size:13px">🏭 Factory</div>
        <div>${state.workflows.length} buildings · ${state.agents.length} agents · ${state.playbooks.length} watchers</div>
        <div style="opacity:.8">${state.tasks.length} task(s)</div>
        <div id="hud-review" style="font-weight:700"></div>
        <div class="mana-bars">${manaHTML()}</div>
      </div>
      <button class="btn pri" id="city-menu-btn" style="position:absolute;top:12px;right:12px;z-index:6">🏛 Main Hall</button>
      <div style="position:absolute;bottom:10px;left:12px;z-index:4;color:#fff;font-size:12px;pointer-events:none;text-shadow:0 1px 3px #000c">drag to orbit · scroll to zoom · click a building to enter · drag a walking agent onto a building to assign it · click an agent or the advisor to chat</div>
      <div id="city-menu" style="display:none;position:absolute;inset:0;z-index:10;background:#0007;align-items:center;justify-content:center">
        <div style="background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:20px;width:min(430px,92%);box-shadow:0 14px 48px #0006">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px">🏛 Main Hall</b><button class="btn sm" id="city-menu-x">✕</button></div>
          <p class="hint" style="margin:0 0 12px">Build your town.</p>
          <div class="actions" style="margin:0 0 14px">
            <button class="btn pri" id="mh-newwf">+ Workflow (factory)</button>
            <button class="btn pri" id="mh-newag">+ Agent (character)</button>
          </div>
          <label>Open</label>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px">
            ${TABS.map((x) => `<button class="btn sm mh-go" data-go="${x[0]}">${x[1]}</button>`).join("")}
          </div>
        </div>
      </div>
      <div id="city-form" style="display:none;position:absolute;inset:0;z-index:12;background:#0008;align-items:center;justify-content:center">
        <div id="city-form-card" style="background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:20px;width:${NARROW};box-shadow:0 14px 48px #0006;max-height:86vh;overflow:auto"></div>
      </div>
    </div>`;
  const menu = byId("city-menu");
  const openMenu = (): void => {
    menu.style.display = "flex";
  };
  byId("city-menu-btn").onclick = openMenu;
  hudReview();
  byId("city-menu-x").onclick = () => {
    menu.style.display = "none";
  };
  menu.onclick = (e) => {
    if (e.target === menu) menu.style.display = "none";
  };
  const form = byId("city-form");
  form.onclick = (e) => {
    if (e.target === form) closeForm();
  };
  byId("mh-newwf").onclick = () => openForm("workflow");
  byId("mh-newag").onclick = () => openForm("agent");
  menu.querySelectorAll<HTMLElement>(".mh-go").forEach(
    (b) =>
      (b.onclick = () => {
        TABS.find(([go]) => go === b.dataset.go)?.[2]();
      }),
  );
  const city = (ui.cityApi = city3d(
    byId("city-stage"),
    (id) => {
      ui.selFac = id;
      goTab("factory");
    },
    openMenu,
    openAdvisor,
    (id) => openChat(agentName(id)),
    openAssign,
  ));
  // a "?" over whoever waits for you, at the building its task waits in: a click on it, or on that figure, opens it
  watchWaiting(byId("city-stage"), () => state.tasks, (ws) =>
    city.asking(ws.map(({ task, who }) => ({ wf: task.wfId, agent: who, open: () => openTask(task) }))),
  );
}
