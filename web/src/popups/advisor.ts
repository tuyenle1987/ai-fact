// The advisor, the person next to the Main Hall: checks the Mac, installs Claude Code, has the person sign in,
// then chats about the setup. One flow, whether it opened by itself or from a click; every line is plain text.
import { getJSON, post } from "../api";
import { byId, esc, maybeId, toast } from "../helpers";
import { app } from "../state";
import type { AdvisorInstall, AdvisorLine, AdvisorReply, AdvisorStatus } from "../types";
import { WIDE, card, closeForm, hideMenu, showForm } from "./frame";

export const SEEN_KEY = "ai-fact-advisor"; // "all-set" once the advisor reached All set in this browser
export const GUIDE_Q = "Guide me through setting up ai-fact, one step at a time.";
export const INSTALL_CMD = "curl -fsSL https://claude.ai/install.sh | bash";
export const LOGIN_CMD = "claude auth login";
export const SETUP_URL = "https://code.claude.com/docs/en/setup";
export const POLL_MS = 2000;
const NO_SERVER = "needs the local server (ai-fact serve)";

let run = 0; // bumped on each open, so the flow of a panel closed or drawn over stops at its next step

function seen(): boolean {
  try {
    return localStorage.getItem(SEEN_KEY) === "all-set";
  } catch {
    return false; // no storage: it counts as never seen
  }
}

function markSeen(): void {
  try {
    localStorage.setItem(SEEN_KEY, "all-set");
  } catch {
    // no storage: it opens by itself again next time
  }
}

const formOpen = (): boolean => byId("city-form").style.display === "flex";

/** On load: opens by itself while Claude Code is missing or signed out, or until it has reached All set here. */
export async function advisorOnLoad(): Promise<void> {
  if (!app.server || !maybeId("city-form-card")) return;
  if (seen()) {
    try {
      const s = await getJSON<AdvisorStatus>("/api/advisor");
      if (s.installed && s.loggedIn) return;
    } catch {
      return;
    }
  }
  if (maybeId("city-form-card") && !formOpen()) openAdvisor(); // the person may have opened something meanwhile
}

export function openAdvisor(): void {
  hideMenu();
  const me = ++run;
  const fcard = card();
  fcard.style.width = WIDE;
  fcard.dataset.task = "";
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px">🧭 Advisor</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <p class="hint" style="margin:0 0 10px">I get ai-fact ready: Claude Code, your sign-in, then the setup.</p>
      <div id="adv-steps" style="font-size:13px;line-height:1.6"></div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  const steps = byId("adv-steps");
  if (!app.server) {
    steps.innerHTML = `<div class="empty" style="padding:4px">${NO_SERVER}</div>`;
    return;
  }
  void flow(steps, () => me === run && steps.isConnected && formOpen());
}

function say(steps: HTMLElement, text: string): void {
  steps.insertAdjacentHTML("beforeend", `<div style="white-space:pre-wrap">${esc(text)}</div>`);
}

/** The status every POLL_MS, until done says so; null once the panel is closed or drawn over. */
async function until(live: () => boolean, done: (s: AdvisorStatus) => boolean): Promise<AdvisorStatus | null> {
  for (;;) {
    await new Promise((ok) => window.setTimeout(ok, POLL_MS));
    if (!live()) return null;
    const s = await getJSON<AdvisorStatus>("/api/advisor");
    if (!live()) return null;
    if (done(s)) return s;
  }
}

async function flow(steps: HTMLElement, live: () => boolean): Promise<void> {
  try {
    say(steps, "Checking your Mac…");
    let s: AdvisorStatus | null = await getJSON<AdvisorStatus>("/api/advisor");
    if (!live()) return;
    if (s.installed) say(steps, `✓ Claude Code ${s.version}`);
    else if (!s.macos) {
      say(steps, `I can install Claude Code only on macOS for now. Here, install it as ${SETUP_URL} says, then open me again.`);
      return;
    } else {
      let log = "";
      if (s.installing) {
        say(steps, "Claude Code is installing…");
        s = await until(live, (x) => !x.installing);
      } else {
        say(steps, "Claude Code is not installed. I'm installing it now with Claude's official installer. This takes about a minute.");
        const r = await post<Partial<AdvisorInstall> & AdvisorReply>("/api/advisor/install", {});
        log = r.log || r.error || "";
        // no status: another install was running (a 409), so wait for it
        s = r.status || (live() ? await until(live, (x) => !x.installing) : null);
      }
      if (!s || !live()) return;
      if (!s.installed) {
        failed(steps, "✗ The installer failed.", log, INSTALL_CMD);
        return;
      }
      say(steps, `✓ Installed Claude Code ${s.version}`);
    }
    if (s.loggedIn) say(steps, "✓ Signed in to Claude");
    else {
      let why = "";
      if (s.signingIn) say(steps, "I need you for one step: finish signing in to your Claude account, in the browser page I opened.");
      else {
        say(steps, "I need you for one step: sign in to your Claude account. I'm opening Claude's sign-in page in your browser.");
        why = (await post<AdvisorReply>("/api/advisor/login", {})).error || "";
      }
      s = await until(live, (x) => x.loggedIn || !x.signingIn);
      if (!s) return;
      if (!s.loggedIn) {
        failed(steps, "Sign-in did not finish.", why, LOGIN_CMD);
        return;
      }
      say(steps, "✓ Signed in");
    }
    markSeen();
    say(steps, "All set. Ask me anything, or start the setup guide.");
    chat(steps, s.history);
  } catch {
    if (live()) say(steps, NO_SERVER);
  }
}

/** What went wrong, its output, Try again, and the same step as a Terminal command to copy. */
function failed(steps: HTMLElement, head: string, log: string, cmd: string): void {
  steps.insertAdjacentHTML(
    "beforeend",
    `<div style="white-space:pre-wrap">${esc(head)}</div>${log ? `<pre class="runlog">${esc(log)}</pre>` : ""}
      <div class="actions" style="margin:8px 0"><button class="btn pri sm" id="adv-retry">Try again</button></div>
      <div class="hint">Or run this in Terminal:</div>
      <div class="inline" style="gap:6px;align-items:center"><pre id="adv-cmd" style="flex:1;margin:4px 0;padding:8px">${esc(cmd)}</pre><button class="btn sm" id="adv-copy">Copy</button></div>`,
  );
  byId("adv-retry").onclick = openAdvisor;
  byId("adv-copy").onclick = () => void navigator.clipboard.writeText(cmd).then(() => toast("copied"));
}

function message(msgs: HTMLElement, who: string, text: string): void {
  msgs.insertAdjacentHTML(
    "beforeend",
    `<div style="padding:6px 0;border-top:1px solid var(--line)"><span class="pill">${esc(who)}</span><div style="white-space:pre-wrap;margin-top:3px">${esc(text)}</div></div>`,
  );
}

function chat(steps: HTMLElement, history: AdvisorLine[]): void {
  steps.insertAdjacentHTML(
    "afterend",
    `<div id="adv-msgs" style="margin-top:8px;font-size:13px"></div>
      <div id="adv-wait" class="hint" style="display:none">thinking… (~10-30s)</div>
      <textarea id="adv-q" rows="2" placeholder="Ask about the setup" style="margin-top:8px"></textarea>
      <div class="actions" style="margin:6px 0 0"><button class="btn pri sm" id="adv-send">Send</button><button class="btn sm" id="adv-guide">Start the setup guide</button></div>`,
  );
  const msgs = byId("adv-msgs"),
    wait = byId("adv-wait"),
    box = byId<HTMLTextAreaElement>("adv-q"),
    send = byId<HTMLButtonElement>("adv-send"),
    guide = byId<HTMLButtonElement>("adv-guide");
  history.forEach((m) => message(msgs, m.who, m.text));
  guide.style.display = history.length ? "none" : "";
  async function ask(text: string): Promise<void> {
    const q = text.trim();
    if (!q || send.disabled) return;
    message(msgs, "you", q);
    guide.style.display = "none";
    send.disabled = true;
    wait.style.display = "";
    try {
      const r = await post<AdvisorReply>("/api/advisor/chat", { q });
      message(msgs, r.answer ? "advisor" : "error", r.answer || r.error || "(no answer)");
    } catch {
      message(msgs, "error", NO_SERVER);
    }
    send.disabled = false;
    wait.style.display = "none";
  }
  send.onclick = () => {
    const text = box.value;
    box.value = "";
    void ask(text);
  };
  guide.onclick = () => void ask(GUIDE_Q);
}
