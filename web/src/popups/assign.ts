// A free agent dropped on a building: pick the step it runs there, or add a step for it. An agent works in a
// building when it runs one of its steps, so this is how it gets assigned.
import { byId, esc, toast } from "../helpers";
import { save, state } from "../state";
import { ui } from "../ui";
import { agentName, ensureSteps, whoName } from "../workflow";
import { card, closeForm, showForm } from "./frame";

export function openAssign(agentId: string, wfId: string): void {
  const w = state.workflows.find((x) => x.id === wfId);
  if (!w) return;
  const steps = ensureSteps(w);
  const c = card();
  c.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px">Assign ${esc(agentName(agentId))} to ${esc(w.name || "Untitled")}</b><button class="btn sm" id="cf-cancel">✕</button></div>
    <p class="hint" style="margin:0 0 10px">Pick the step it runs here. It takes the step over from whoever has it now.</p>
    <div id="as-steps">${
      steps
        .map(
          (s, i) =>
            `<button class="btn sm as-step" data-i="${i}" style="display:block;width:100%;text-align:left;margin:0 0 6px">${i + 1}. ${esc(s.do || "(no description)")} · ${esc(whoName(s.who))}</button>`,
        )
        .join("") || `<div class="empty" style="padding:4px">No steps yet.</div>`
    }</div>
    <label>Or add a step it runs here</label>
    <div class="inline" style="gap:6px"><input id="as-do" placeholder="what happens here" style="flex:1"><button class="btn pri sm" id="as-add">Add</button></div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  const done = (): void => {
    save();
    closeForm();
    ui.paint(); // it now stands at this building instead of walking about
  };
  c.querySelectorAll<HTMLElement>(".as-step").forEach(
    (b) =>
      (b.onclick = () => {
        steps[Number(b.dataset.i)].who = agentId;
        done();
      }),
  );
  byId("as-add").onclick = () => {
    const d = byId<HTMLInputElement>("as-do").value.trim();
    if (!d) {
      toast("say what it does here first");
      return;
    }
    steps.push({ who: agentId, do: d });
    done();
  };
}
