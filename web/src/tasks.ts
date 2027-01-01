// A task is one ticket run through one workflow: start it, and follow its status from the server's runs.
import { getJSON, post, query } from "./api";
import { curSel } from "./generators";
import { nowStr, slug, ticketKey, uid } from "./helpers";
import { NO_SERVER, STATUS_LABEL } from "./sources";
import { app, save, state } from "./state";
import type { ProgressRow, Reply, RunRow, Task, Workflow } from "./types";

// Install every workflow a task in w can move on to, each once (so a cycle ends): the run only moves a task
// to one that is installed. One that fails to install leaves the task able to run, just not to move there.
// A slug holds one run-spec, so one whose name makes a slug taken in this pass is skipped: it would replace
// w's own steps, or an earlier one's (the run never moves a task to it).
async function installNext(w: Workflow): Promise<void> {
  const seen = new Set([w.id]),
    taken = new Set([slug(w.name)]),
    todo = [...(w.next || [])];
  for (let id = todo.shift(); id !== undefined; id = todo.shift()) {
    if (seen.has(id)) continue;
    seen.add(id);
    const nw = state.workflows.find((x) => x.id === id),
      c = nw && curSel("wf:" + id);
    if (!nw || !c || taken.has(c.slug)) continue;
    taken.add(c.slug);
    try {
      await post<Reply>("/api/install", c);
    } catch {
      // no server answer for this one: the task still runs
    }
    todo.push(...(nw.next || []));
  }
}

// Start one task: install its workflow's run-spec and the ones it can move to, then run it on the ticket.
// Returns "" or the error.
export async function startTask(t: Task): Promise<string> {
  const w = state.workflows.find((x) => x.id === t.wfId),
    key = ticketKey(t.ticket);
  if (!w) return "its workflow is gone";
  if (!key) return "the ticket needs a key like PROJ-1234";
  const c = curSel("wf:" + w.id);
  if (!c) return "its workflow is gone";
  try {
    const ins = await post<Reply>("/api/install", c);
    if (!ins.ok) return ins.error || "install failed";
    await installNext(w);
    const r = await post<Reply>("/api/run", { slug: c.slug, key });
    if (!r.ok) return r.error || "run failed";
  } catch {
    return NO_SERVER;
  }
  t.status = "running";
  t.started = Date.now();
  t.at = nowStr();
  save();
  return "";
}

/** A task's status as the task list and its building show it: a moved task names the workflow it went to. */
export function statusText(t: Task): string {
  return t.status === "moved" && t.movedTo ? "moved → " + t.movedTo : STATUS_LABEL[t.status] || t.status;
}

// The task t moved on: note where, and follow the ticket there with one new task, unless a task for the ticket
// in that workflow started at or after the move (one added and run by hand, say).
function moveOn(t: Task, key: string, line: RunRow, added: Task[]): void {
  const nw = state.workflows.find((x) => x.id === line.toId),
    at = Date.parse(line.at || "") || Date.now();
  t.movedTo = nw?.name || line.to || "another workflow";
  t.note = "moved to " + t.movedTo;
  const there = [...state.tasks, ...added].some((x) => x.wfId === nw?.id && ticketKey(x.ticket) === key && (x.started || 0) >= at);
  if (nw && !there) added.push({ id: uid(), ticket: t.ticket, wfId: nw.id, status: "running", note: "", at: nowStr(), started: at });
}

export function syncTasks(onChange?: () => void): void {
  if (!app.server) return;
  // every line from the oldest open task's start on (less the 2s the filter below allows), besides the last 200, so a
  // line 200 others followed before this sync still reaches its task
  const open = state.tasks.flatMap((t) => (/^(running|needs-you)$/.test(t.status) && t.started ? [t.started] : []));
  const since = open.length ? "?" + query({ since: String(Math.min(...open) - 2000) }) : "";
  Promise.all([
    getJSON<RunRow[]>("/api/runs" + since).catch((): RunRow[] => []),
    getJSON<Record<string, ProgressRow>>("/api/progress").catch((): Record<string, ProgressRow> => ({})),
  ])
    .then(([runs, prog]) => {
      let changed = false;
      const added: Task[] = [];
      state.tasks.forEach((t) => {
        const key = ticketKey(t.ticket);
        if (!key) return;
        const w = state.workflows.find((x) => x.id === t.wfId);
        const sl = w ? slug(w.name) : null;
        // a re-run ignores the last run's result
        const all = (runs || []).filter(
          (r) => r.key === key && (!sl || r.slug === sl) && (!t.started || Date.parse(r.at || "") >= t.started - 2000),
        );
        // needs-you holds until a run line after its first stop (the person continued it from a terminal, as its
        // log says to; a later stop may be the ticket's next task here); one set by hand has no stop line, and
        // holds until they change it
        const waits = t.status === "needs-you",
          stop = all.findIndex((r) => r.status === "needs-you"),
          rs = waits ? (stop < 0 ? [] : all.slice(stop + 1)) : all;
        // a task's run ends at its first moved line: a later line here is the ticket's next task in this workflow
        const last = rs.find((r) => r.status === "moved") || rs[rs.length - 1];
        // this exact ticket, still on the line. ponytail: a crashed run reads as running; check /api/log if that bites
        const pr = (prog || {})[(sl || "") + "::" + key],
          running = !waits && !!pr && /^(running|waiting|meeting)$/.test(pr.status || "");
        let ns = t.status;
        if (last && last.status === "done") ns = "done";
        else if (last && last.status === "failed") ns = "failed";
        else if (last && last.status === "needs-you") ns = "needs-you";
        else if (last && last.status === "moved") ns = "moved";
        else if (running) ns = "running";
        if (ns !== t.status) {
          t.status = ns;
          t.at = nowStr();
          if (ns === "moved" && last) moveOn(t, key, last, added);
          changed = true;
        }
      });
      state.tasks.unshift(...added);
      if (changed) {
        save();
        if (onChange) onChange();
      }
    })
    .catch(() => {});
}
