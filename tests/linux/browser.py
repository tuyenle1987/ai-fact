"""fresh-install.sh's browser checks, run as ubuntu in the desktop's session with the stdlib only: `page` once
install.sh's serve --open has opened the page, `tabs` after the re-run, and `run`, step f: the whole first run in that
page, as web/fresh/first-run.spec.ts drives it on a Mac. They use Marionette, Firefox's own remote protocol, which
MOZ_MARIONETTE=1 in that session turns on; each check prints PASS or FAIL."""

import base64
import contextlib
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
import zlib

URL = "http://localhost:8787"
API = "http://127.0.0.1:8787"  # the server itself, as the Mac spec asks it with page.request: it listens there only
LINE = "Claude Code is not installed. I'm installing it now with Claude's official installer."  # on a fresh box
WAIT = 300  # seconds, for Firefox and the page: under emulation they take a while
HOME = os.path.expanduser("~")
# step f: the Mac check's names and text (web/fresh/first-run.spec.ts)
AGENT, FACTORY, SLUG, KEY = "smoke tester", "Fresh install check", "fresh-install-check", "DEMO-1"
REPLY = "FRESH-RUN-OK"  # its TOKEN: the line the factory's step asks the agent to reply with
PERSONA = "You check that a fresh ai-fact install works. Do exactly what your step says, in one short reply."
STEP = (
    f"This is a test, and {KEY} is not a real ticket: do not look it up, and run no command. Reply with exactly this"
    f" line: {REPLY}. If you are asked about a team meeting later, reply with exactly: nothing new"
)
ALL_SET = "All set. Ask me anything, or start the setup guide."
BAD_TOKEN = (
    "the Claude token may be wrong or expired: make a new one with claude setup-token and save it in"
    " ~/.config/ai-fact/test-claude-token (README.md)"
)
MIN = 60  # seconds
TAB = "\ue004"  # WebDriver's Tab key: it leaves a field, which then saves on change
made: dict[str, str] = {}  # the ids of the agent and the factory step f makes
caught_from = "step d"  # where the page's error capture began, as step f's start finds it
# what WebGL holds right after the page's own loop draws a frame: a callback queued now runs after the one that loop
# queued for the same frame, before the browser clears the canvas
WEBGL = """
const c = document.querySelector("#city-stage canvas");
const gl = c && (c.getContext("webgl2") || c.getContext("webgl"));
if (!gl) return {canvas: !!c};
const info = gl.getExtension("WEBGL_debug_renderer_info");
const renderer = gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER);
return new Promise((done) => requestAnimationFrame(() => {
  const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight, px = new Uint8Array(w * h * 4), seen = new Set();
  gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
  let drawn = 0;
  for (let i = 0; i < px.length; i += 4) if (px[i + 3]) drawn++, seen.add((px[i] << 16) | (px[i + 1] << 8) | px[i + 2]);
  done({canvas: true, w, h, drawn, colours: seen.size, version: gl.getParameter(gl.VERSION), renderer});
}));
"""
SETTLE = """
return new Promise((done) => {
  let n = 0;
  const tick = () => (++n < 60 ? requestAnimationFrame(tick) : done(n));
  requestAnimationFrame(tick);
});
"""
# an option picked as Playwright's selectOption picks it: by value or label, then input and change
PICK = """
const [sel, want] = arguments, s = document.querySelector(sel);
const o = s && [...s.options].find((o) => o.value === want || o.label === want);
if (!o) return false;
s.value = o.value;
for (const kind of ["input", "change"]) s.dispatchEvent(new Event(kind, {bubbles: true}));
return true;
"""
TEXT = "const e = document.querySelector(arguments[0]); return e ? e.textContent : '';"
LINES = """
const e = document.querySelector(arguments[0]);
return e ? [...e.children].map((c) => c.textContent.trim()) : [];
"""
ANSWERS = """
return [...document.querySelectorAll("#chat-msgs > div")]
  .map((m) => [m.children[0].textContent, m.children[1].textContent])
  .filter(([who]) => who === "advisor" || who === "error");
"""
# the page's errors from step d on, as the Mac check's listeners catch them: page_errors.js, which web/e2e checks in
# Chrome. Each run returns them; only the first installs anything
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "page_errors.js"), encoding="utf-8") as f:
    ERRORS = f.read()
CAPTURING = "return Array.isArray(window.pageErrors);"  # whether the page still holds step d's capture
# step d's test of it, in that very Firefox: a request the server answers 404, as it does any path it has no route
# for, and a console.error must both be recorded. Then both go, so step f counts only the page's own. web/e2e runs it
PROBE_PATH, PROBE_MARK = "/api/page-error-check", "page-error-check: the check's own console.error"
PROBE = """
const [path, mark] = arguments, seen = window.pageErrors;
const want = [`fetch GET ${path} answered 404`, `console.error: ${mark}`];
return window.fetch(path).catch(() => {}).then(() => {
  window.console.error(mark);
  const got = want.map((w) => seen.includes(w));
  for (const w of want) if (seen.includes(w)) seen.splice(seen.indexOf(w), 1);
  return {got, timed: "responseStatus" in window.PerformanceResourceTiming.prototype};
});
"""
bad = False


def say(ok, line):
    global bad
    bad = bad or not ok
    print(("PASS " if ok else "FAIL ") + line.replace(HOME, "~"), flush=True)


class Marionette:
    """A session on 127.0.0.1:2828. Each message is its length in bytes, a colon and its JSON: [0, id, command,
    params] out, [1, id, error, result] back."""

    def __init__(self):
        deadline = time.monotonic() + WAIT
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", 2828), timeout=WAIT)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(2)
        self.buf, self.id = b"", 0
        self.read()  # its hello
        self.call("WebDriver:NewSession", {"capabilities": {}})
        self.call("WebDriver:SetTimeouts", {"script": WAIT * 1000})

    def recv(self):
        data = self.sock.recv(1 << 20)
        if not data:
            raise ConnectionError("Marionette closed the connection")
        self.buf += data

    def read(self):
        while b":" not in self.buf:
            self.recv()
        size, _, self.buf = self.buf.partition(b":")
        while len(self.buf) < int(size):
            self.recv()
        msg, self.buf = self.buf[: int(size)], self.buf[int(size) :]
        return json.loads(msg)

    def call(self, command, params=None):
        self.id += 1
        msg = json.dumps([0, self.id, command, params or {}]).encode()
        self.sock.sendall(str(len(msg)).encode() + b":" + msg)
        while True:
            kind, id_, error, result = self.read()
            if kind == 1 and id_ == self.id:
                break
        if error:
            raise RuntimeError(f"{command}: {error.get('error')}: {error.get('message')}")
        return result["value"] if isinstance(result, dict) and "value" in result else result

    def close(self):
        self.call("WebDriver:DeleteSession")  # the browser stays open
        self.sock.close()


def procs():
    """Each process's pid: its parent's pid and its argv."""
    out = {}
    for d in os.listdir("/proc"):
        try:
            with open(f"/proc/{d}/cmdline", "rb") as f:
                argv = [a.decode(errors="replace") for a in f.read().split(b"\0")[:-1]]
            with open(f"/proc/{d}/stat") as f:
                out[int(d)] = int(f.read().rpartition(")")[2].split()[1]), argv
        except (OSError, ValueError, IndexError):
            continue
    return out


def opened():
    """The browser given this server's URL, the processes that started it up to ai-fact serve --open, and the one
    Python's webbrowser, which serve --open calls, picks on this desktop."""
    deadline = time.monotonic() + WAIT
    while True:
        ps = procs()
        found = [p for p, (_, a) in ps.items() if a and os.path.basename(a[0]) == "firefox" and URL in a]
        if found or time.monotonic() > deadline:
            break
        time.sleep(2)
    if len(found) != 1:
        say(False, f"d. a browser given {URL}: {len(found)} such processes, not one")
        return
    chain, p = [], found[0]
    while p in ps and not (chain and "/ai-fact serve --open" in chain[-1]):
        chain.append(f"{' '.join(ps[p][1])} (pid {p})")
        p = ps[p][0]
    default = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True).stdout
    pick = webbrowser.get().name
    say(
        "/ai-fact serve --open" in chain[-1] and pick == "firefox",
        f"d. a browser opened it: {', started by '.join(chain)}; Python's webbrowser runs {pick}, as xdg-settings"
        f" names {default.strip() or 'no browser'} the default",
    )


def capture(m):
    """The page's errors from here on, and the proof that this Firefox records them, before step f counts on it."""
    try:
        m.call("WebDriver:ExecuteScript", {"script": ERRORS, "args": []})
        r = m.call("WebDriver:ExecuteScript", {"script": PROBE, "args": [PROBE_PATH, PROBE_MARK]})
    except RuntimeError as e:  # a script Firefox refused: this check's FAIL, and step d's others still run
        say(False, f"d. the page's errors are caught from here on: {e!r}")
        return
    did = ["recorded" if ok else "NOT recorded" for ok in r["got"]]
    say(
        r["got"] == [True, True],
        f"d. the page's errors are caught from here on: a test request the server answers 404 {did[0]}, a test"
        f" console.error {did[1]} (both then dropped, for step f); the requests before this, by their status in"
        f" resource timing: {'read' if r['timed'] else 'unread, as this Firefox has no responseStatus'}",
    )


def rendered():
    """The page in that browser: its text as Firefox shows it, and what WebGL drew."""
    m = Marionette()
    try:
        deadline = time.monotonic() + WAIT
        while True:
            url, title, text = m.call("WebDriver:GetCurrentURL"), m.call("WebDriver:GetTitle"), ""
            with contextlib.suppress(RuntimeError):  # not there yet
                el = m.call("WebDriver:FindElement", {"using": "css selector", "value": "#chat-top"})
                text = m.call("WebDriver:GetElementText", {"id": next(iter(el.values()))})
            if LINE in text or time.monotonic() > deadline:
                break
            time.sleep(2)
        say(
            url == URL + "/" and title == "ai-fact" and LINE in text,
            f'd. the page rendered in it: "{title}" at {url}, and the advisor\'s box reads: '
            + (" | ".join(text.splitlines()) or "nothing"),
        )
        capture(m)  # this check's first look at the page: its errors count from here
        gl = m.call("WebDriver:ExecuteScript", {"script": WEBGL, "args": []})
        if not gl.get("renderer"):
            say(False, "d. WebGL: " + ("a canvas with no WebGL context" if gl.get("canvas") else "no canvas"))
        else:
            w, h, drawn, colours = gl["w"], gl["h"], gl["drawn"], gl["colours"]
            say(
                drawn * 4 >= w * h and colours > 100,
                f"d. WebGL drew the map: #city-stage's canvas, {w}x{h}, {gl['version']} on {gl['renderer']}:"
                f" {round(100 * drawn / (w * h))}% of its pixels drawn, in {colours} colours",
            )
        # just after the page loads, the screen can still show an earlier frame (the advisor's first line only):
        # 60 frames on, it shows what the page holds
        m.call("WebDriver:ExecuteScript", {"script": SETTLE, "args": []})
    finally:
        m.close()


def shot(path, name="screen.png", what="d. the screen"):
    """The screen, from the XWD image of it that Xvfb keeps in path, as a PNG, which goes out between marks as base64
    for the host to save as name."""
    with open(path, "rb") as f:
        raw = f.read()
    size, _, fmt, _, w, h, _, order, _, _, _, bpp, line, _, *masks, _, _, ncolors = struct.unpack(">20I", raw[:80])
    if fmt != 2 or bpp != 32 or masks != [0xFF0000, 0xFF00, 0xFF]:
        raise ValueError(f"an XWD image this check does not read: format {fmt}, {bpp} bits a pixel, masks {masks}")
    data, rows, seen = raw[size + 12 * ncolors :], [], set()
    x, r, g, b = (3, 2, 1, 0) if order == 0 else (0, 1, 2, 3)  # each pixel's bytes, least significant first or last
    for y in range(h):
        px = bytearray(data[y * line : y * line + 4 * w])
        px[x::4] = bytes(w)
        seen.update(memoryview(px).cast("I"))
        rgb = bytearray(3 * w)
        rgb[0::3], rgb[1::3], rgb[2::3] = px[r::4], px[g::4], px[b::4]
        rows.append(b"\0" + rgb)  # each row unfiltered

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b"")
    say(len(seen) > 100, f"{what}, {w}x{h}, in {len(seen)} colours: its PNG comes to this machine as {name}")
    print(f"@@shot {name}\n" + base64.encodebytes(png).decode() + "@@end", flush=True)


def origin(url):
    """Another site's page by its origin only: a sign-in page the advisor opened holds a link that signs in once."""
    p = urllib.parse.urlsplit(url)
    return url if url.startswith(URL + "/") or p.scheme not in ("http", "https") else f"{p.scheme}://{p.netloc}"


def tabs():
    """After the re-run: its xdg-open handed the page to the Firefox already running, which opens it in a new tab."""
    m = Marionette()
    try:
        deadline = time.monotonic() + WAIT
        while True:
            urls = []
            for handle in m.call("WebDriver:GetWindowHandles"):
                m.call("WebDriver:SwitchToWindow", {"handle": handle, "focus": False})
                urls.append(m.call("WebDriver:GetCurrentURL"))
            if urls.count(URL + "/") >= 2 or time.monotonic() > deadline:
                break
            time.sleep(2)
        say(
            urls.count(URL + "/") == 2,
            "e. its xdg-open reached the Firefox already running: tabs at " + ", ".join(map(origin, urls)),
        )
    finally:
        m.close()


# ---------- step f: the whole first run, as web/fresh/first-run.spec.ts drives it on a Mac ----------


def retry(do, wait=10):
    """do() again while Marionette refuses it (an element not shown yet, or covered), for up to `wait` seconds."""
    end = time.monotonic() + wait
    while True:
        try:
            return do()
        except RuntimeError:
            if time.monotonic() > end:
                raise
            time.sleep(0.5)


def until(get, ok, wait, every=1.0):
    """get() again until ok() holds for what it returns, for up to `wait` seconds, as Playwright's expect waits; what
    it returned last. A read that fails, with the page or the server mid-change, counts as not yet."""
    end, got = time.monotonic() + wait, None
    while True:
        with contextlib.suppress(RuntimeError, OSError, ValueError):
            got = get()
            if ok(got):
                return got
        if time.monotonic() > end:
            return got
        time.sleep(every)


def api(path):
    """The server's JSON answer to GET path."""
    with urllib.request.urlopen(API + path, timeout=30) as r:
        return json.loads(r.read())


class Tab:
    """The first tab holding the page, in front, so it draws and the screen shows it, driven as Playwright drives the
    page on a Mac: clicks, typing and keys through Marionette."""

    def __init__(self, m, screen):
        self.m, self.screen = m, screen
        for handle in m.call("WebDriver:GetWindowHandles"):
            m.call("WebDriver:SwitchToWindow", {"handle": handle, "focus": False})
            if m.call("WebDriver:GetCurrentURL") == URL + "/":
                break
        else:
            raise RuntimeError(f"no tab holds {URL}/")
        m.call("WebDriver:SwitchToWindow", {"handle": handle, "focus": True})
        m.call("WebDriver:SetTimeouts", {"implicit": 10_000})  # an element not there yet is waited for

    def js(self, script, *args):
        return self.m.call("WebDriver:ExecuteScript", {"script": script, "args": list(args)})

    def el(self, sel):
        return next(iter(self.m.call("WebDriver:FindElement", {"using": "css selector", "value": sel}).values()))

    def click(self, sel):
        retry(lambda: self.m.call("WebDriver:ElementClick", {"id": self.el(sel)}))

    def fill(self, sel, text, then=""):
        def typed():
            e = self.el(sel)
            self.m.call("WebDriver:ElementClear", {"id": e})
            self.m.call("WebDriver:ElementSendKeys", {"id": e, "text": text + then})

        retry(typed)

    def pick(self, sel, value):
        if not until(lambda: self.js(PICK, sel, value), bool, 10):
            raise RuntimeError(f"{sel} has no option {value}")

    def text(self, sel):
        return self.js(TEXT, sel)

    def lines(self, sel):
        return self.js(LINES, sel)

    def main_hall(self, go):
        self.click("#city-menu-btn")
        self.click(go)

    def shot(self, name, what):
        self.js(SETTLE)  # the screen can lag the page by a frame
        shot(self.screen, name, what)


def counted(hud, what):
    """The map's count of `what`, such as "6 agents", from its heads-up text."""
    m = re.search(rf"\d+ {what}\b", hud)
    return m.group(0) if m else f"no count of {what}"


def installed(tab):
    global caught_from
    caught_from = "step d" if tab.js(CAPTURING) else "step f"  # a page step d did not see has no capture yet
    tab.js(ERRORS)
    done = ("✓ Installed Claude Code ", "✗ The installer failed")  # the advisor began it as the page first opened
    top = until(lambda: tab.lines("#chat-top"), lambda t: any(x.startswith(done) for x in t), 16 * MIN) or []
    say(
        top[:1] == ["Checking this computer…"]
        and any(x.startswith(LINE) for x in top)
        and any(x.startswith(done[0]) for x in top),
        "f. 1. the advisor installed Claude Code with Claude's official installer: its box reads " + " | ".join(top),
    )


def signed_in(tab):
    top = until(lambda: tab.lines("#chat-top"), lambda t: ALL_SET in t, MIN) or []
    say(
        "✓ Signed in to Claude" in top and ALL_SET in top and not any(x.startswith("I need you") for x in top),
        "f. 2. with the Claude token, Claude Code is signed in, with no sign-in step: " + " | ".join(top[-2:]),
    )
    tab.shot("allset.png", "f. 2. the screen")


def guide(tab):
    tab.click("#adv-guide")
    said = until(lambda: tab.js(ANSWERS), bool, 4 * MIN, every=2) or []
    tab.shot("guide.png", "f. 3. the screen")
    if len(said) != 1:
        say(False, f"f. 3. the setup guide: {len(said)} answers in 4 minutes, not one")
        return
    who, text = said[0]
    one = " ".join(text.split())[:300]
    if who == "error":  # the first real Claude call
        say(False, f"f. 3. the setup guide's answer is an error ({one}): {BAD_TOKEN}")
        return
    say(
        who == "advisor" and re.search(r"Main Hall|Export|setting", text, re.I) is not None,
        f"f. 3. the setup guide answered one real turn: {one}",
    )
    tab.click("#chat-x")


def settings(tab):
    tab.main_hall('.mh-go[data-go="export"]')
    tab.fill("#exp-tracker", "https://example.com/browse/", TAB)
    tab.fill("#exp-tz", "UTC", TAB)
    want = ["https://example.com/browse/", "UTC"]
    s = until(lambda: api("/api/state"), lambda s: [s.get("trackerBase"), s.get("timeZone")] == want, 30) or {}
    got = [s.get("trackerBase"), s.get("timeZone")]
    say(got == want, f"f. 4. the settings, in Export & run, each saved on change: /api/state holds {got}")
    tab.click("#cf-cancel")


def agent(tab):
    tab.main_hall("#mh-newag")
    tab.fill("#cf-name", AGENT)
    tab.fill("#cf-persona", PERSONA)
    tab.pick("#cf-model", "haiku")
    tab.pick("#cf-effort", "low")
    tab.click("#cf-create")
    hud = counted(
        until(lambda: tab.text("#city-hud"), lambda t: counted(t, "agents") == "6 agents", 30) or "", "agents"
    )
    a = until(lambda: next((a for a in api("/api/state")["agents"] if a.get("name") == AGENT), None), bool, 30) or {}
    made["agent"] = a.get("id", "")
    say(
        hud == "6 agents" and (a.get("model"), a.get("effort")) == ("haiku", "low"),
        f"f. 5. a new agent: the map says {hud}, and /api/state holds {AGENT}: {a != {}}, on model {a.get('model')},"
        f" effort {a.get('effort')}",
    )
    if bad:
        return
    tab.main_hall('.mh-go[data-go="export"]')
    tab.pick("#exp-pick", f"ag:{made['agent']}")
    tab.click("#exp-install")
    toast = until(lambda: tab.text("#toast"), lambda t: "installed smoke-tester" in t, MIN) or ""
    say("installed smoke-tester" in toast, f"f. 5. Install to Claude Code, in Export & run: the toast says {toast}")
    tab.click("#cf-cancel")


def factory(tab):
    tab.main_hall("#mh-newwf")
    tab.fill("#cf-name", FACTORY)
    tab.fill("#cf-desc", "Checks a fresh install end to end")
    tab.fill("#cf-steps", STEP)
    tab.click("#cf-create")
    hud = counted(
        until(lambda: tab.text("#city-hud"), lambda t: counted(t, "buildings") == "6 buildings", 30) or "", "buildings"
    )
    w = until(lambda: next((w for w in api("/api/state")["workflows"] if w.get("name") == FACTORY), None), bool, 30)
    made["workflow"] = wf = (w or {}).get("id", "")
    tab.main_hall('.mh-go[data-go="workflows"]')
    tab.click(f'.wf-row[data-id="{wf}"]')
    tab.pick('select.w-who[data-i="0"]', made["agent"])  # a new factory's steps start on the first agent

    def steps():
        return next((w.get("steps") for w in api("/api/state")["workflows"] if w.get("id") == wf), None) or []

    got = until(steps, lambda s: s[:1] and s[0].get("who") == made["agent"], 30) or []
    steps_made = [(s.get("who") == made["agent"], s.get("do") == STEP) for s in got]
    say(
        hud == "6 buildings" and steps_made == [(True, True)],
        f"f. 6. a new factory: the map says {hud}, and /api/state holds {FACTORY}: {w is not None}, with steps [(run by"
        f" {AGENT}, the Mac check's text)]: {steps_made}",
    )
    tab.click("#cf-cancel")


def task(tab):
    tab.main_hall('.mh-go[data-go="tasks"]')
    tab.fill("#tk-key", KEY)
    tab.pick("#tk-wf", made["workflow"])
    tab.click("#tk-run")
    st = until(lambda: tab.text("#tk-log .ll-st"), lambda t: f"running — {SLUG}" in t, MIN) or ""
    say(f"running — {SLUG}" in st, f"f. 7. task {KEY} on it, from Tasks: {st}")
    if bad:
        return
    st = until(lambda: tab.text("#tk-log .ll-st"), lambda t: t.startswith(("✓", "✕")), 20 * MIN, every=5) or ""
    tab.shot("done.png", "f. 7. the screen")
    say(f"✓ done — {SLUG}" in st, f"f. 7. it ran to its end: {st}")


def records(tab):
    """A claude call that fails still ends the run done, with its error as the reply: the records say what it said."""
    r = api(f"/api/log?slug={SLUG}&key={KEY}")
    want = [f"=== step 1 [{AGENT}] ===", f"workflow {SLUG} on {KEY}: done", "=== end: done ==="]
    say(r.get("running") is False and all(x in (r.get("log") or "") for x in want), f"f. 8. its log, done: {want}")
    posts = [p for p in api(f"/api/board?slug={SLUG}&key={KEY}")["posts"] if (p["kind"], p["who"]) == ("step", AGENT)]
    said = [" ".join(p["text"].split())[:200] for p in posts]
    say(
        [REPLY in p["text"] for p in posts] == [True],
        f"f. 8. its board: one step post by {AGENT}, holding {REPLY}: {said}",
    )
    runs = [x for x in api("/api/runs") if (x.get("slug"), x.get("key")) == (SLUG, KEY)]
    last = runs[-1].get("status") if runs else None
    say(last == "done", f"f. 8. the run history's last status for {SLUG} on {KEY}: {last}")
    for f in (".local/bin/claude", ".claude/agents/smoke-tester.md", ".claude/skills/fresh-install-check/SKILL.md"):
        say(os.path.exists(os.path.join(HOME, f)), f"f. 8. ~/{f} is in ubuntu's HOME")
    errors = tab.js(ERRORS)
    say(errors == [], f"f. 8. the page logged no error from {caught_from} on: {errors or 'none'}")


STEPS = [
    (installed, "1. the install"),
    (signed_in, "2. the sign-in"),
    (guide, "3. the setup guide"),
    (settings, "4. the settings"),
    (agent, "5. the agent"),
    (factory, "6. the factory"),
    (task, "7. the task"),
    (records, "8. the records"),
]


def first_run(screen):
    """Each part needs the ones before it: the first FAIL ends step f."""
    m = Marionette()
    try:
        tab = Tab(m, screen)
        for part, what in STEPS:
            try:
                part(tab)
            except Exception as e:  # any error is this check's FAIL
                say(False, f"f. {what}: {e!r}")
            if bad:
                return
    finally:
        m.close()


if __name__ == "__main__":  # imported, as tests/integration/test_linux_browser.py does, it runs no check
    if sys.argv[1] == "page":
        parts = [
            (opened, (), "d. a browser opened it"),
            (rendered, (), "d. the page in it"),
            (shot, sys.argv[2:], "d. the screen"),
        ]
    elif sys.argv[1] == "tabs":
        parts = [(tabs, (), "e. the re-run's tab")]
    else:
        parts = [(first_run, sys.argv[2:], "f. the first run")]
    for part, args, what in parts:
        try:
            part(*args)
        except Exception as e:  # any error is this check's FAIL
            say(False, f"{what}: {e!r}")
    sys.exit(1 if bad else 0)
