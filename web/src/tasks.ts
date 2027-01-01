// A task is one ticket run through one workflow: start it, and follow its status from the server's runs.
import { getJSON, post } from "./api";
import { curSel } from "./generators";
import { nowStr, slug, ticketKey } from "./helpers";
import { NO_SERVER } from "./sources";
import { app, save, state } from "./state";
import type { ProgressRow, Reply, RunRow, Task } from "./types";

// Start one task: install its workflow's run-spec, then run it on the ticket. Returns "" or the error.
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

export function syncTasks(onChange?: () => void): void {
  if (!app.server) return;
  Promise.all([
    getJSON<RunRow[]>("/api/runs").catch((): RunRow[] => []),
    getJSON<Record<string, ProgressRow>>("/api/progress").catch((): Record<string, ProgressRow> => ({})),
  ])
    .then(([runs, prog]) => {
      let changed = false;
      state.tasks.forEach((t) => {
        const key = ticketKey(t.ticket);
        if (!key) return;
        const w = state.workflows.find((x) => x.id === t.wfId);
        const sl = w ? slug(w.name) : null;
        // a re-run ignores the last run's result
        const rs = (runs || []).filter(
          (r) => r.key === key && (!sl || r.slug === sl) && (!t.started || Date.parse(r.at || "") >= t.started - 2000),
        );
        const last = rs[rs.length - 1];
        // this exact ticket, still on the line. ponytail: a crashed run reads as running; check /api/log if that bites
        const pr = (prog || {})[(sl || "") + "::" + key],
          running = !!pr && /^(running|waiting|meeting)$/.test(pr.status || "");
        let ns = t.status;
        if (last && last.status === "done") ns = "done";
        else if (last && last.status === "failed") ns = "failed";
        else if (last && last.status === "needs-you") ns = "needs-you";
        else if (running) ns = "running";
        if (ns !== t.status && t.status !== "needs-you") {
          t.status = ns;
          t.at = nowStr();
          changed = true;
        }
      });
      if (changed) {
        save();
        if (onChange) onChange();
      }
    })
    .catch(() => {});
}
