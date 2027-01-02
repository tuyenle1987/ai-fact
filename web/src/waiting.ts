// Which tasks wait for the person, and at which step: the city and a building put a "?" over whoever waits.
import { getJSON } from "./api";
import { slug, ticketKey } from "./helpers";
import { state } from "./state";
import { syncTasks } from "./tasks";
import type { ProgressRow, Task } from "./types";
import { wfSteps } from "./workflow";

const TICK_MS = 1000; // how often it compares the waiting tasks with the statuses on the page (▶ Continue sets one)
const SYNC_TICKS = 15; // every 15 ticks it asks the server for them; a building's live mode also asks every 2 s

/** A task that waits for the person, and when the server's progress says so, the step it stopped at: its index in
 * the line and who stands there (an agent's id, or "human"). */
export interface Waiting {
  task: Task;
  step?: number;
  who?: string;
}

/** One stop of a task: the same task waiting again after it went on is a new stop. */
const stop = (t: Task): string => `${t.id} ${t.started || 0} ${t.at || ""}`;

function where(t: Task, prog: Record<string, ProgressRow>): Waiting {
  const w = state.workflows.find((x) => x.id === t.wfId),
    r = w ? prog[slug(w.name) + "::" + ticketKey(t.ticket)] : undefined,
    n = Number(r?.step);
  if (!w || r?.status !== "needs-you" || !n) return { task: t };
  return { task: t, step: n - 1, who: wfSteps(w).filter((s) => s.do)[n - 1]?.who }; // numbered as the building numbers its steps
}

/** Calls draw with the waiting tasks among pick(), now and on each change, checked every TICK_MS until el leaves the
 * page. also() runs on each change too. Returns that change handler. */
export function watchWaiting(el: HTMLElement, pick: () => Task[], draw: (w: Waiting[]) => void, also?: () => void): () => void {
  let run = 0,
    shown = "", // the stops last drawn
    ticks = 0;
  const waitingNow = (): Task[] => pick().filter((t) => t.status === "needs-you");
  async function show(): Promise<void> {
    const me = ++run,
      waiting = waitingNow();
    shown = waiting.map(stop).join("\n");
    const none: Record<string, ProgressRow> = {},
      prog = waiting.length ? await getJSON<Record<string, ProgressRow>>("/api/progress").catch(() => none) : none;
    if (me !== run || !el.isConnected) return; // a newer draw, or this screen is gone
    draw(waiting.map((t) => where(t, prog)));
  }
  const changed = (): void => {
    also?.();
    void show();
  };
  void show();
  syncTasks(changed); // the statuses may be stale: otherwise only Tasks and a building's live mode sync them
  const timer = window.setInterval(() => {
    if (!el.isConnected) {
      clearInterval(timer);
      return;
    }
    if (++ticks % SYNC_TICKS === 0) {
      syncTasks(changed);
      changed(); // a task continued from a terminal can stop at a later step with no status change here
    } else if (waitingNow().map(stop).join("\n") !== shown) changed();
  }, TICK_MS);
  return changed;
}
