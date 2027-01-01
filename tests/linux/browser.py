"""fresh-install.sh's browser checks, run as ubuntu in the desktop's session with the stdlib only: `page` once
install.sh's serve --open has opened the page, `tabs` after the re-run. They read the page through Marionette, Firefox's
own remote protocol, which MOZ_MARIONETTE=1 in that session turns on; each check prints PASS or FAIL."""

import base64
import contextlib
import json
import os
import socket
import struct
import subprocess
import sys
import time
import webbrowser
import zlib

URL = "http://localhost:8787"
LINE = "I can install Claude Code only on macOS for now."  # the advisor's answer on a box that is not macOS
WAIT = 300  # seconds, for Firefox and the page: under emulation they take a while
HOME = os.path.expanduser("~")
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


def shot(path):
    """The screen, from the XWD image of it that Xvfb keeps in path, as a PNG, which goes out between marks as base64
    for the host to save."""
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
    say(len(seen) > 100, f"d. the screen, {w}x{h}, in {len(seen)} colours: its PNG comes to this machine as screen.png")
    print("@@shot screen.png\n" + base64.encodebytes(png).decode() + "@@end", flush=True)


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
            "e. its xdg-open reached the Firefox already running: tabs at " + ", ".join(urls),
        )
    finally:
        m.close()


if sys.argv[1] == "page":
    parts = [
        (opened, (), "d. a browser opened it"),
        (rendered, (), "d. the page in it"),
        (shot, sys.argv[2:], "d. the screen"),
    ]
else:
    parts = [(tabs, (), "e. the re-run's tab")]
for part, args, what in parts:
    try:
        part(*args)
    except Exception as e:  # any error is this check's FAIL
        say(False, f"{what}: {e!r}")
sys.exit(1 if bad else 0)
