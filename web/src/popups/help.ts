// How it runs: what each thing on the page becomes in Claude Code.
import { byId } from "../helpers";
import { MEETING_HELP, PARALLEL_HELP } from "../sources";
import { WIDE, card, closeForm, hideMenu, showForm } from "./frame";

export function openHelp(): void {
  hideMenu();
  const fcard = card();
  fcard.style.width = WIDE;
  fcard.dataset.task = "";
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px">How it runs</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <p class="hint" style="margin:0 0 10px">The page builds config. Claude Code locally is the runtime.</p>
      <div style="font-size:13px;line-height:1.55">
      <p><b>Watcher</b> → a scheduled read-only indexer. On a timer it pulls from its sources and files what it finds into the <b>knowledge layer</b> (it emits a <code>SKILL.md</code> + a launchd plist). This is <i>not</i> an Anthropic "playbook" — it's a cron that feeds memory.</p>
      <p><b>Playbook</b> → a <code>SKILL.md</code> (rules + templates + scripts) that teaches an agent to do one job, loaded <i>on demand</i>. It installs to <code>~/.claude/skills/</code>, so the agent's Claude Code session picks it up by itself (progressive disclosure). This is the Anthropic "playbook"/skill.</p>
      <p><b>Agent</b> → one generalist by default (a persona + a model) — a Claude Code session that loads the right <b>playbook</b> per task. Watchers feed its memory; the orchestrator sequences it.</p>
      <p><b>Workflow</b> → the <b>orchestrator</b>: it coordinates agents through ordered <i>steps</i> to accomplish a task (a ticket by JQL, or one you hand it). Most steps run on the one generalist loading playbooks; a <i>separate</i> agent only where fresh or adversarial context earns it — the review↔fix loop, human gates. A step range can loop. Not on a clock.</p>
      <p><b>Tracking a task</b> → the ticket is the record. The agent comments as it works, stops at a gate (billing / P1 / design / prod write / unsure) or a human step with a "needs you" comment, and never closes the ticket unless you set a move-to. Tasks (in the Main Hall) mirrors status: queued → running → needs you → done.</p>
      <p>${PARALLEL_HELP}</p>
      <p>${MEETING_HELP}</p>
      <p style="margin-bottom:0"><b>To install / run one:</b> copy the files from Export &amp; run, or tell Claude Code <span class="tag">"install the &lt;name&gt; watcher"</span> / <span class="tag">"run the &lt;name&gt; workflow on PROJ-1234"</span>.</p>
      </div>
      <p class="hint">Served by <code>ai-fact serve</code>: config saves to <code>~/.ai-fact/config.json</code>, and Install / Run work from Export &amp; run and Tasks (localhost only — nothing leaves your Mac). Opened as a static page: config stays in this browser and you copy the files. Tasks sync live from runs.</p>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
}
