// The one chat box, for the advisor and for every agent. The advisor checks this computer, installs Claude Code, has
// the person sign in, then chats about the setup; an agent shows its latest work, then answers from its Claude Code
// session or its memory. Whoever it is open to, every line is plain text.
import { del, getJSON, post, query } from "../api";
import { byId, esc, maybeId, toast } from "../helpers";
import { app, state } from "../state";
import type { AdvisorInstall, AdvisorReply, AdvisorStatus, AgentChat, ChatSoFar, ReasonReply, Recall, Reply } from "../types";

export const ADVISOR = "advisor"; // who the box is open to for the advisor; any other who is an agent's name
export const SEEN_KEY = "ai-fact-advisor"; // "all-set" once the advisor reached All set in this browser
export const GUIDE_Q = "Guide me through setting up ai-fact, one step at a time.";
export const INSTALL_CMD = "curl -fsSL https://claude.ai/install.sh | bash";
export const LOGIN_CMD = "claude auth login";
export const SETUP_URL = "https://code.claude.com/docs/en/setup";
export const POLL_MS = 2000;
const NO_SERVER = "needs the local server (ai-fact serve)";
const NO_ANSWER = "no answer came back: ask again";
const CONFIRM_MS = 3000; // how long Clear waits for its second click

interface Answer {
  who: string;
  text: string;
  hint?: string;
}

let run = 0; // bumped on each open and close, so a flow or a reply meant for an earlier conversation stops there
let armed = 0; // the timer a first click on Clear sets, to put it back; 0 while Clear waits for no second click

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

const formOpen = (): boolean => maybeId("city-form")?.style.display === "flex";
export const chatOpen = (): boolean => maybeId("chat")?.style.display === "flex";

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
  if (maybeId("city-form-card") && !formOpen() && !chatOpen()) openAdvisor(); // the person may have opened something
}

export function openAdvisor(): void {
  openChat(ADVISOR);
}

/** The box: made on first use, fixed in a corner, so it stays put across both screens. */
function chatBox(): HTMLElement {
  const had = maybeId("chat");
  if (had) return had;
  document.body.insertAdjacentHTML(
    "beforeend",
    `<div id="chat" style="display:none;flex-direction:column;position:fixed;right:16px;bottom:16px;z-index:40;width:min(380px,calc(100% - 32px));max-height:min(72vh,640px);background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px;box-shadow:0 10px 32px #0005">
      <div style="display:flex;gap:6px;align-items:center;margin-bottom:8px"><select id="chat-who" aria-label="who to ask" style="flex:1;width:auto"></select><button class="btn sm" id="chat-x" aria-label="close">✕</button></div>
      <div id="chat-scroll" style="flex:1;overflow:auto;font-size:13px;line-height:1.6"><div id="chat-top"></div><div id="chat-msgs"></div></div>
      <div id="chat-wait" class="hint" style="display:none">thinking… (~10-30s)</div>
      <textarea id="chat-q" rows="2" style="margin-top:8px"></textarea>
      <div class="actions" style="margin:6px 0 0"><button class="btn pri sm" id="chat-send">Send</button><button class="btn sm" id="adv-guide" style="display:none">Start the setup guide</button><button class="btn sm" id="chat-clear" style="margin-left:auto">Clear</button></div>
    </div>`,
  );
  byId("chat-x").onclick = closeChat;
  const pick = byId<HTMLSelectElement>("chat-who");
  pick.onchange = () => openChat(pick.value);
  return byId("chat");
}

export function closeChat(): void {
  run++;
  const c = maybeId("chat");
  if (c) c.style.display = "none";
}

/** Opens the box to who, the advisor or an agent's name, drawn afresh from the server on each open: an agent's latest
 * work at the top and its chat so far below it, where what is asked now goes; the advisor's steps, then its chat. */
export function openChat(who: string): void {
  const c = chatBox(),
    me = ++run,
    pick = byId<HTMLSelectElement>("chat-who");
  pick.innerHTML =
    `<option value="${ADVISOR}">🧭 Advisor</option>` +
    state.agents.map((a) => `<option value="${esc(a.name)}">${esc(a.name)}</option>`).join("");
  pick.value = who;
  byId("chat-top").innerHTML = "";
  byId("chat-msgs").innerHTML = "";
  byId("chat-wait").style.display = "none";
  byId("adv-guide").style.display = "none";
  c.style.display = "flex";
  const live = (): boolean => me === run && chatOpen();
  if (who !== ADVISOR) {
    void latest(who, live);
    void agentChat(who, live);
    return;
  }
  composer(live, "You can ask once the setup is done", null);
  if (!app.server) {
    byId("chat-top").innerHTML = `<div class="empty" style="padding:4px">${NO_SERVER}</div>`;
    return;
  }
  void flow(live);
}

/** Where an agent's answer came from; an error reply has no mode, so nothing answered. */
function from(r: ReasonReply): string {
  if (r.mode === "session") return "answered from its Claude Code session (a copy, so its work goes on)";
  if (r.mode === "memory") return `answered from its memory (reasoned from ${r.used || 0} memories)`;
  return "";
}

/** The agent's latest work, at the top: what it remembers most recently. */
async function latest(who: string, live: () => boolean): Promise<void> {
  const top = byId("chat-top");
  top.innerHTML = `<div class="hint">loading its latest work…</div>`;
  let html: string;
  try {
    const r = await getJSON<Recall>("/api/ask?" + query({ agent: who, q: "" }));
    html = r.results?.length
      ? `<div class="hint" style="margin:0 0 4px">its latest work · ${esc(r.mode || "")}</div>` +
        r.results
          .map(
            (x) =>
              `<div style="padding:6px 0;border-top:1px solid var(--line)"><span class="pill">${esc(x.kind || "note")}</span><span class="hint">${esc((x.at || "").replace("T", " "))}</span><br>${esc(x.text)}</div>`,
          )
          .join("")
      : `<div class="empty" style="padding:4px">(${esc(who)} has no memory yet — it fills as the agent works)</div>`;
  } catch {
    html = `<div class="empty" style="padding:4px">${NO_SERVER}</div>`;
  }
  if (live()) top.innerHTML = html;
}

/** The agent's chat so far, oldest first, then its question field: off until then, so a new message goes below it,
 * and while a question asked earlier is still being answered (answered()). */
async function agentChat(who: string, live: () => boolean): Promise<void> {
  const url = "/api/chat?" + query({ agent: who });
  composer(live, `Ask ${who} about its work`, null);
  const saved = await getJSON<AgentChat>(url).catch(() => null); // no server: latest() says so
  if (!live()) return;
  saved?.history.forEach((m) => message(m.who, m.text));
  if (saved?.asking && !(await answered(live, saved.asking, () => getJSON<AgentChat>(url)))) return;
  composer(
    live,
    `Ask ${who} about its work`,
    (q) =>
      post<ReasonReply>("/api/reason", { agent: who, q }).then((r) => ({
        who: r.answer ? who : "error",
        text: r.answer || r.error || "(no answer)",
        hint: from(r),
      })),
    url,
  );
}

function say(text: string): void {
  byId("chat-top").insertAdjacentHTML("beforeend", `<div style="white-space:pre-wrap">${esc(text)}</div>`);
}

function message(who: string, text: string, hint = ""): void {
  byId("chat-msgs").insertAdjacentHTML(
    "beforeend",
    `<div style="padding:6px 0;border-top:1px solid var(--line)"><span class="pill">${esc(who)}</span><div style="white-space:pre-wrap;margin-top:3px">${esc(text)}</div>${hint ? `<div class="hint">${esc(hint)}</div>` : ""}</div>`,
  );
  const s = byId("chat-scroll");
  s.scrollTop = s.scrollHeight;
}

/** A question asked before this open that is still being answered: it shows as asked, with thinking…, and read() is
 * asked every POLL_MS (again after a failed read) until the answer is in. Then the chat is drawn from that read, and
 * a question that did not go in shows with the error its turn failed with, or NO_ANSWER when the read has none for
 * it. False once the box is closed or open to someone else. */
async function answered(live: () => boolean, asking: string, read: () => Promise<ChatSoFar>): Promise<boolean> {
  const wait = byId("chat-wait");
  message("you", asking);
  wait.style.display = "";
  for (;;) {
    await new Promise((ok) => window.setTimeout(ok, POLL_MS));
    if (!live()) return false;
    const c = await read().catch(() => null);
    if (!live()) return false;
    if (!c || c.asking) continue;
    wait.style.display = "none";
    byId("chat-msgs").innerHTML = "";
    c.history.forEach((m) => message(m.who, m.text));
    const q = c.history.at(-2); // the question, when its answer went in after it
    if (q?.who !== "you" || q.text !== asking) {
      message("you", asking);
      message("error", c.failed?.q === asking ? c.failed.error : NO_ANSWER);
    }
    return true;
  }
}

/** Puts Clear back as it was before a first click. */
function disarm(): void {
  window.clearTimeout(armed);
  armed = 0;
  byId("chat-clear").textContent = "Clear";
}

/** The question field, Send and Clear for one conversation; with no ask they stay off (the advisor's steps come
 * first). Enter sends, Shift+Enter is a new line. Clear, on while the chat shows a line and nothing is being answered,
 * asks for a second click within CONFIRM_MS, then deletes the chat at the URL clear and, if it went, calls cleared.
 * Returns what Send does, for a button that asks a set question. */
function composer(
  live: () => boolean,
  placeholder: string,
  ask: ((q: string) => Promise<Answer>) | null,
  clear = "",
  cleared = (): void => {},
): (text: string) => Promise<void> {
  const box = byId<HTMLTextAreaElement>("chat-q"),
    send = byId<HTMLButtonElement>("chat-send"),
    wipe = byId<HTMLButtonElement>("chat-clear"),
    wait = byId("chat-wait");
  const idle = (on: boolean): void => {
    disarm();
    send.disabled = !on;
    wipe.disabled = !on || !byId("chat-msgs").children.length;
  };
  box.placeholder = placeholder;
  box.disabled = !ask;
  idle(!!ask);
  async function go(text: string): Promise<void> {
    const q = text.trim();
    if (!ask || !q || send.disabled) return;
    message("you", q);
    byId("adv-guide").style.display = "none";
    idle(false);
    wait.style.display = "";
    const a = await ask(q).catch((): Answer => ({ who: "error", text: NO_SERVER }));
    if (!live()) return; // closed, or open to someone else now: that open set the box up afresh
    message(a.who, a.text, a.hint);
    idle(true);
    wait.style.display = "none";
  }
  wipe.onclick = () => {
    if (!armed) {
      wipe.textContent = "Clear? Click again";
      armed = window.setTimeout(disarm, CONFIRM_MS);
      return;
    }
    idle(false);
    void del<Reply>(clear)
      .catch((): Reply => ({ error: NO_SERVER }))
      .then((r) => {
        if (!live()) return; // as a reply: the box moved on
        if (r.ok) {
          byId("chat-msgs").innerHTML = "";
          cleared();
        } else message("error", r.error || "(no answer)");
        idle(true);
      });
  };
  send.onclick = () => {
    const text = box.value;
    box.value = "";
    void go(text);
  };
  box.onkeydown = (e) => {
    if (e.key !== "Enter" || e.shiftKey) return;
    e.preventDefault();
    send.click();
  };
  return go;
}

/** The status every POLL_MS, until done says so; null once the box is closed or open to someone else. */
async function until(live: () => boolean, done: (s: AdvisorStatus) => boolean): Promise<AdvisorStatus | null> {
  for (;;) {
    await new Promise((ok) => window.setTimeout(ok, POLL_MS));
    if (!live()) return null;
    const s = await getJSON<AdvisorStatus>("/api/advisor");
    if (!live()) return null;
    if (done(s)) return s;
  }
}

async function flow(live: () => boolean): Promise<void> {
  try {
    say("Checking this computer…");
    let s: AdvisorStatus | null = await getJSON<AdvisorStatus>("/api/advisor");
    if (!live()) return;
    if (s.installed) say(`✓ Claude Code ${s.version}`);
    else if (!s.canInstall) {
      say(`I can install Claude Code only on macOS and Linux. Here, install it as ${SETUP_URL} says, then open me again.`);
      return;
    } else {
      let log = "";
      if (s.installing) {
        say("Claude Code is installing…");
        s = await until(live, (x) => !x.installing);
      } else {
        say("Claude Code is not installed. I'm installing it now with Claude's official installer. This takes a few minutes.");
        const r = await post<Partial<AdvisorInstall> & AdvisorReply>("/api/advisor/install", {});
        log = r.log || r.error || "";
        // no status: another install was running (a 409), so wait for it
        s = r.status || (live() ? await until(live, (x) => !x.installing) : null);
      }
      if (!s || !live()) return;
      if (!s.installed) {
        failed("✗ The installer failed.", log, INSTALL_CMD);
        return;
      }
      say(`✓ Installed Claude Code ${s.version}`);
    }
    if (s.loggedIn) say("✓ Signed in to Claude");
    else {
      let why = "";
      if (s.signingIn) say("I need you for one step: finish signing in to your Claude account, in the browser page I opened.");
      else {
        say("I need you for one step: sign in to your Claude account. I'm opening Claude's sign-in page in your browser.");
        why = (await post<AdvisorReply>("/api/advisor/login", {})).error || "";
      }
      s = await until(live, (x) => x.loggedIn || !x.signingIn);
      if (!s) return;
      if (!s.loggedIn) {
        failed("Sign-in did not finish.", why, LOGIN_CMD);
        return;
      }
      say("✓ Signed in");
    }
    markSeen();
    say("All set. Ask me anything, or start the setup guide.");
    s.history.forEach((m) => message(m.who, m.text));
    if (s.asking && !(await answered(live, s.asking, () => getJSON<ChatSoFar>("/api/advisor/chat")))) return;
    const guide = byId("adv-guide");
    const go = composer(
      live,
      "Ask about the setup",
      (q) =>
        post<AdvisorReply>("/api/advisor/chat", { q }).then((r) => ({
          who: r.answer ? "advisor" : "error",
          text: r.answer || r.error || "(no answer)",
        })),
      "/api/advisor/chat",
      () => (guide.style.display = ""),
    );
    guide.style.display = byId("chat-msgs").children.length ? "none" : ""; // as the box shows it: answered() drew it again
    guide.onclick = () => void go(GUIDE_Q);
  } catch {
    if (live()) say(NO_SERVER);
  }
}

/** What went wrong, its output, Try again, and the same step as a Terminal command to copy. */
function failed(head: string, log: string, cmd: string): void {
  byId("chat-top").insertAdjacentHTML(
    "beforeend",
    `<div style="white-space:pre-wrap">${esc(head)}</div>${log ? `<pre class="runlog">${esc(log)}</pre>` : ""}
      <div class="actions" style="margin:8px 0"><button class="btn pri sm" id="adv-retry">Try again</button></div>
      <div class="hint">Or run this in Terminal:</div>
      <div class="inline" style="gap:6px;align-items:center"><pre id="adv-cmd" style="flex:1;margin:4px 0;padding:8px">${esc(cmd)}</pre><button class="btn sm" id="adv-copy">Copy</button></div>`,
  );
  byId("adv-retry").onclick = openAdvisor;
  byId("adv-copy").onclick = () => void navigator.clipboard.writeText(cmd).then(() => toast("copied"));
}
