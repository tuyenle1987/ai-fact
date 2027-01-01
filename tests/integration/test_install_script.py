"""install.sh, run by bash from a copy in a tmp folder, with a tmp HOME, a clean environment and every outside tool
it calls faked: a fresh Mac, or a fresh Linux box when uname says Linux. tar and sha256sum are the system's own behind
a fake that logs the call. PATH is the fakes, then /usr/bin and /bin less those names. Each fake logs its call, its
folder and the node first on PATH; curl hands out uv's installer and a Node download; claude and brew must never run."""

import hashlib
import io
import os
import re
import shutil
import socket
import socketserver
import subprocess
import tarfile
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from tests.integration.api_client import ADDRESSES, NO_IPV6, family, free_port

INSTALL = Path(__file__).resolve().parents[2] / "install.sh"
LOG = 'printf "%s\\t%s\\t%s\\n" "${0##*/} $*" "$PWD" "$(command -v node)" >> "$FAKE_LOG"'
BASE = "https://nodejs.org/dist/latest-v24.x"
NPM = '[ "$1" != "${FAKE_NPM_FAIL:-}" ]'
# the real ones, logged: the calls show the download is checked before anything unpacks it. The Mac's shasum -a 256
# runs sha256sum too: every Linux box has it and not always perl's shasum, and a recent Mac has it in /sbin
SYSTEM = {name: shutil.which(name, path="/usr/bin:/bin:/sbin") for name in ("tar", "sha256sum")}
FAKES = {
    "uname": """case "$1" in
  -s) echo "${FAKE_UNAME:-Darwin}" ;;
  -m) echo "${FAKE_ARCH:-arm64}" ;;
  *) exit 64 ;;
esac""",
    "curl": f"""out=""
url=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out=$2 && shift ;;
    http*) url=$1 ;;
  esac
  shift
done
[ -z "${{FAKE_CURL_FAIL:-}}" ] || exit 22
case "$url" in
  https://astral.sh/uv/install.sh) cat "$FAKES/uv.installer" ;;
  {BASE}/SHASUMS256.txt) [ -n "${{FAKE_SUMS:-}}" ] && cat "$FAKE_SUMS" || exit 22 ;;
  {BASE}/node-v24.*-darwin-*.tar.gz | {BASE}/node-v24.*-linux-*.tar.gz)
    [ -n "${{FAKE_NODE_TGZ:-}}" ] && cp "$FAKE_NODE_TGZ" "$out" || exit 22 ;;
  *) exit 22 ;;
esac""",
    # update-shell as uv does it: an error when the shell file has the line but this PATH does not
    "uv": """bin="$HOME/.local/bin"
case "$1 $2" in
  "tool install") mkdir -p "$bin" && ln -sf "$FAKES/ai-fact" "$bin/" ;;
  "tool dir") echo "$bin" ;;
  "tool update-shell")
    case ":$PATH:" in *":$bin:"*) exit 0 ;; esac
    if grep -qsF "$bin" "$HOME/.zshenv"; then echo "error: already up-to-date" >&2; exit 2; fi
    echo "export PATH=\\"$bin:\\$PATH\\"" >> "$HOME/.zshenv" ;;
  *) exit 64 ;;
esac""",
    "node-v24.0.0": "echo v24.0.0",
    "node-v22.0.0": "echo v22.0.0",
    "node-v20.0.0": "echo v20.0.0",
    "npm": NPM,
    "ai-fact": """case "$1" in
  setup) true ;;
  serve) echo "$$" > "$FAKE_PID" ;;
  *) exit 64 ;;
esac""",
    "open": "true",
    "xdg-open": "true",
    "claude": "echo blocked >&2; exit 1",
    "brew": "echo blocked >&2; exit 1",
    **{name: f'exec "{real}" "$@"' for name, real in SYSTEM.items()},
    "shasum": f'[ "$1 $2" = "-a 256" ] || exit 64\nshift 2\nexec "{SYSTEM["sha256sum"]}" "$@"',
}
FAKED = ("uname", "curl", "uv", "node", "npm", "ai-fact", "open", "xdg-open", "claude", "brew", "shasum", *SYSTEM)
UV_INSTALLER = 'printf "install uv\\t%s\\n" "$PWD" >> "$FAKE_LOG"\nmkdir -p "$HOME/.local/bin" && ln -s "$FAKES/uv" "$HOME/.local/bin/"\n'
NODE_TOP = "node-v24.24.0-darwin-arm64"  # Node's tarballs hold one folder: --strip-components 1 drops it
UV = ["curl -LsSf https://astral.sh/uv/install.sh", "install uv"]
TAIL = [  # from the page's build on
    "npm ci",
    "npm run build",
    "uv tool install --python 3.12 .",
    "uv tool dir --bin",
    "uv tool update-shell",
    "ai-fact setup",
    "ai-fact serve --open",
]


def download(home: Path, arch: str = "arm64", linux: Path | None = None) -> list[str]:
    """The calls of Node's download, from picking the CPU to the downloaded node's checks: its checksum, then tar.
    linux: the folder a Linux box keeps Node in, which gets Node's linux build, checked with sha256sum."""
    node = linux or home / "Library" / "Caches" / "ai-fact" / "node"
    build, check = ("linux", "sha256sum") if linux else ("darwin", "shasum -a 256")
    tgz = f"{node}.tar.gz"
    return [
        "uname -m",
        f"curl -fsSL {BASE}/SHASUMS256.txt",
        f"curl -fsSL -o {tgz} {BASE}/node-v24.24.0-{build}-{arch}.tar.gz",
        f"{check} {tgz}",
        f"tar -xzf {tgz} -C {node}.new --strip-components 1",
        "node -v",
        "node -v",
    ]


@dataclass
class Run:
    rc: int
    out: str
    err: str
    pid: int


@dataclass
class Mac:
    home: Path
    clone: Path  # the folder install.sh runs from: a copy of it and an empty web/
    bin: Path  # first on PATH: the fakes this test links in
    system: Path  # then the system's own tools
    fakes: Path  # every fake, the uv installer, Node's tarball and its checksums
    log: Path
    pid_file: Path  # the pid `ai-fact serve` ran as
    port: int
    env: dict[str, str] = field(default_factory=dict)  # in each run's environment: a Linux box's uname and checksums

    def add(self, *names: str) -> None:
        for name in names:
            (self.bin / name).symlink_to(self.fakes / name)

    def node(self, version: str) -> None:
        (self.bin / "node").symlink_to(self.fakes / f"node-{version}")

    @property
    def node_dir(self) -> Path:
        return self.home / "Library" / "Caches" / "ai-fact" / "node"

    def run(self, *args: str, cwd: Path | None = None, **env: str) -> Run:
        base = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:{self.system}",
            "PORT": str(self.port),  # never the live app's 8787
            "FAKE_LOG": str(self.log),
            "FAKES": str(self.fakes),
            "FAKE_PID": str(self.pid_file),
            "FAKE_SUMS": str(self.fakes / "SHASUMS256.txt"),
            "FAKE_NODE_TGZ": str(self.fakes / "node.tar.gz"),
        }
        p = subprocess.Popen(
            list(args or ("bash", str(self.clone / "install.sh"))),
            cwd=cwd or self.clone,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**base, **self.env, **env},
            text=True,
        )
        out, err = p.communicate(timeout=60)
        return Run(p.returncode, out, err, p.pid)

    def calls(self) -> list[str]:
        return [line.split("\t")[0] for line in self.lines()]

    def field(self, call: str, n: int) -> str:
        """Field n (1: the folder it ran in, 2: the node first on PATH) of the first such call."""
        return next(line.split("\t")[n] for line in self.lines() if line.split("\t")[0] == call)

    def lines(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []


def sums(tgz: bytes, arches: tuple[str, ...] = ("arm64", "x64"), sha: str | None = None, build: str = "darwin") -> str:
    """SHASUMS256.txt as nodejs.org lays it out, with this tarball's checksum for each of these CPUs' builds for the Mac
    (darwin) or Linux, and another checksum for the other system's."""
    sha = sha or hashlib.sha256(tgz).hexdigest()
    other, decoy = "f" * 64, "linux" if build == "darwin" else "darwin"
    lines = [f"{other}  node-v24.24.0-{build}-arm64.tar.xz", f"{other}  node-v24.24.0-headers.tar.gz"]
    lines += [f"{sha}  node-v24.24.0-{build}-{a}.tar.gz" for a in arches]
    return "\n".join([*lines, f"{other}  node-v24.24.0-{decoy}-x64.tar.gz", f"{other}  node-v24.24.0.pkg"]) + "\n"


def node_tarball() -> bytes:
    """Node's layout: bin/node and bin/npm under one top folder, here fakes that log like the others."""
    files = {"bin/node": f"#!/bin/bash\n{LOG}\necho v24.24.0\n", "bin/npm": f"#!/bin/bash\n{LOG}\n{NPM}\n"}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in {**files, "README.md": "Node.js\n"}.items():
            info = tarfile.TarInfo(f"{NODE_TOP}/{name}")
            info.size, info.mode = len(text.encode()), 0o755
            tar.addfile(info, io.BytesIO(text.encode()))
    return buf.getvalue()


@pytest.fixture(scope="session")
def fakes(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Written once and linked into each test: macOS checks a new executable the first time it runs."""
    missing = [name for name, real in SYSTEM.items() if not real]
    if missing:
        pytest.fail(f"install.sh runs the system's {' and '.join(missing)}: none in /usr/bin, /bin or /sbin")
    d = tmp_path_factory.mktemp("install-fakes")
    for name, body in FAKES.items():
        (d / name).write_text(f"#!/bin/bash\n{LOG}\n{body}\n")
        (d / name).chmod(0o755)
    (d / "uv.installer").write_text(UV_INSTALLER)
    tgz = node_tarball()
    (d / "node.tar.gz").write_bytes(tgz)
    (d / "SHASUMS256.txt").write_text(sums(tgz))
    (d / "SHASUMS256.linux.txt").write_text(sums(tgz, build="linux"))
    return d


@pytest.fixture(scope="session")
def system(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """/usr/bin and /bin as links, less the tools the tests fake, so a real node or uv there never stands in."""
    d = tmp_path_factory.mktemp("system-bin")
    for folder in ("/usr/bin", "/bin"):
        for entry in sorted(os.listdir(folder)):
            if entry not in FAKED and not os.path.lexists(d / entry):
                (d / entry).symlink_to(Path(folder) / entry)
    return d


@pytest.fixture
def mac(tmp_path: Path, fakes: Path, system: Path) -> Mac:
    root = tmp_path / "mac"  # the sandbox fixture has tmp_path's home and bin
    box = Mac(
        home=root / "home",
        clone=root / "ai-fact",
        bin=root / "bin",
        system=system,
        fakes=fakes,
        log=root / "calls.log",
        pid_file=root / "serve.pid",
        port=free_port(),
    )
    box.home.mkdir(parents=True)
    box.bin.mkdir()
    (box.clone / "web").mkdir(parents=True)
    shutil.copy2(INSTALL, box.clone / "install.sh")
    box.add("uname", "curl", "open", "claude", "brew")  # always: the real ones must never run
    box.add(*SYSTEM, "shasum")
    return box


@pytest.fixture
def linux(mac: Mac) -> Mac:
    """The same box as a fresh Linux one: uname says Linux on an aarch64 CPU, and nodejs.org's checksums are for the
    builds of Linux, whose Node goes to ~/.cache."""
    mac.env = {"FAKE_UNAME": "Linux", "FAKE_ARCH": "aarch64", "FAKE_SUMS": str(mac.fakes / "SHASUMS256.linux.txt")}
    return mac


def cached(box: Mac, cache: Path | None = None) -> Path:
    """Where a Linux box keeps Node: in XDG_CACHE_HOME when it is set, else ~/.cache."""
    return (cache or box.home / ".cache") / "ai-fact" / "node"


def everything(box: Mac) -> None:
    box.add("uv", "npm")
    box.node("v24.0.0")


def blockers(box: Mac) -> list[str]:
    """Calls that must never happen: Claude Code, its installer, its sign-in, or Homebrew."""
    return [c for c in box.calls() if c.startswith(("claude", "brew")) or "claude.ai" in c]


def test_anything_but_macos_or_linux_is_refused_before_anything_runs(mac: Mac) -> None:
    everything(mac)
    r = mac.run(FAKE_UNAME="FreeBSD")
    assert (r.rc, r.err) == (1, "ai-fact's install script supports macOS and Linux only for now.\n")
    assert mac.calls() == ["uname -s"]
    assert list(mac.home.iterdir()) == []


def test_a_fresh_mac_gets_uv_and_node_24_then_becomes_ai_fact_serve_open(mac: Mac) -> None:
    r = mac.run()
    assert r.rc == 0, r.err
    assert mac.calls() == ["uname -s", *UV, *download(mac.home), *TAIL]
    assert blockers(mac) == []
    assert int(mac.pid_file.read_text()) == r.pid, "install.sh's own process became the server: exec"
    assert r.out.endswith(
        f"    ai-fact runs at http://localhost:{mac.port} and opens in your browser.\n"
        "    Keep this window open while you use it: Ctrl+C here stops it.\n"
        "    The advisor in the page finishes the setup: it installs Claude Code and asks you to sign in.\n"
    )
    assert f"    Using Node v24.24.0 from {mac.node_dir}\n" in r.out
    assert sorted(p.name for p in mac.node_dir.parent.iterdir()) == ["node"], "no tarball or half-made folder left"
    assert sorted(p.name for p in mac.node_dir.iterdir()) == ["README.md", "bin"]
    assert mac.field("npm ci", 2) == str(mac.node_dir / "bin" / "node"), "the build uses the downloaded node"
    assert f"{mac.home}/.local/bin" in (mac.home / ".zshenv").read_text(), "new terminals find ai-fact"


def test_with_uv_and_node_22_it_downloads_nothing(mac: Mac) -> None:
    mac.add("uv", "npm")
    mac.node("v22.0.0")  # 22 itself is new enough
    r = mac.run()
    assert r.rc == 0, r.err
    assert mac.calls() == ["uname -s", "node -v", *TAIL]
    assert mac.field("npm ci", 2) == str(mac.bin / "node")
    assert not mac.node_dir.parent.exists()


def test_a_node_older_than_22_gets_node_24_for_the_build(mac: Mac) -> None:
    mac.add("uv", "npm")
    mac.node("v20.0.0")
    r = mac.run()
    assert r.rc == 0, r.err
    assert mac.calls() == ["uname -s", "node -v", *download(mac.home), *TAIL]
    assert mac.field("npm ci", 2) == mac.field("npm run build", 2) == str(mac.node_dir / "bin" / "node")


def test_an_intel_mac_gets_nodes_x64_build(mac: Mac) -> None:
    mac.add("uv", "npm")
    r = mac.run(FAKE_ARCH="x86_64")
    assert r.rc == 0, r.err
    assert mac.calls() == ["uname -s", *download(mac.home, "x64"), *TAIL]


def test_a_cpu_node_has_no_mac_build_for_stops_it(mac: Mac) -> None:
    mac.add("uv", "npm")
    r = mac.run(FAKE_ARCH="ppc")
    assert r.rc == 1
    assert "error: no Node download for this Mac's CPU (ppc)" in r.err
    assert not [c for c in mac.calls() if c.startswith(("curl", "npm"))]


@pytest.mark.parametrize(
    ("listed", "said"),
    [
        (("x64",), "SHASUMS256.txt has no checksum for Node's darwin-arm64 .tar.gz: nothing was downloaded"),
        ((), "SHASUMS256.txt has no checksum for Node's darwin-arm64 .tar.gz: nothing was downloaded"),
    ],
    ids=["another-cpu-only", "no-mac-builds"],
)
def test_no_checksum_for_this_mac_stops_it_before_the_download(
    mac: Mac, tmp_path: Path, listed: tuple[str, ...], said: str
) -> None:
    mac.add("uv", "npm")
    f = tmp_path / "sums.txt"
    f.write_text(sums((mac.fakes / "node.tar.gz").read_bytes(), listed))
    r = mac.run(FAKE_SUMS=str(f))
    assert r.rc == 1
    assert said in r.err
    assert mac.calls() == ["uname -s", *download(mac.home)[:2]], "only the checksums were downloaded"
    assert not mac.node_dir.exists()


def test_a_tarball_that_does_not_match_its_checksum_is_deleted_and_nothing_is_extracted(
    mac: Mac, tmp_path: Path
) -> None:
    mac.add("uv", "npm")
    f = tmp_path / "sums.txt"
    f.write_text(sums(b"", sha="0" * 64))
    r = mac.run(FAKE_SUMS=str(f))
    assert r.rc == 1
    assert "node-v24.24.0-darwin-arm64.tar.gz does not match its checksum in SHASUMS256.txt" in r.err
    assert mac.calls() == ["uname -s", *download(mac.home)[:4]], "checked, then stopped: tar never ran"
    assert list(mac.node_dir.parent.iterdir()) == [], "the tarball is deleted"


@pytest.mark.parametrize("what", ["sums", "tarball", "extract"])
def test_a_download_or_extract_that_fails_stops_it_and_leaves_nothing(mac: Mac, tmp_path: Path, what: str) -> None:
    mac.add("uv", "npm")
    env = {"FAKE_SUMS": ""} if what == "sums" else {"FAKE_NODE_TGZ": ""}
    if what == "extract":  # its checksum matches, but it is no tarball
        bad = tmp_path / "bad.tar.gz"
        bad.write_bytes(b"not a tarball")
        (tmp_path / "sums.txt").write_text(sums(bad.read_bytes()))
        env = {"FAKE_NODE_TGZ": str(bad), "FAKE_SUMS": str(tmp_path / "sums.txt")}
    r = mac.run(**env)
    assert r.rc == 1
    said = {
        "sums": f"could not download {BASE}/SHASUMS256.txt",
        "tarball": f"could not download {BASE}/node-v24.24.0-darwin-arm64.tar.gz",
        "extract": "could not extract node-v24.24.0-darwin-arm64.tar.gz",
    }
    assert f"error: {said[what]}" in r.err
    assert not mac.node_dir.parent.exists() or list(mac.node_dir.parent.iterdir()) == []
    ran = {"sums": 2, "tarball": 3, "extract": 5}  # each stops at its own step of the download
    assert mac.calls() == ["uname -s", *download(mac.home)[: ran[what]]]


def test_a_rerun_reuses_the_downloaded_node_and_builds_with_it(mac: Mac) -> None:
    assert mac.run().rc == 0
    first, built = len(mac.calls()), (mac.node_dir / "bin" / "node").stat().st_mtime_ns
    r = mac.run()
    assert r.rc == 0, r.err
    assert mac.calls()[first:] == ["uname -s", "node -v", "node -v", *TAIL], "no download: uv and node are there"
    assert mac.lines()[first + 3].split("\t")[2] == str(mac.node_dir / "bin" / "node"), "npm ci ran on it"
    assert (mac.node_dir / "bin" / "node").stat().st_mtime_ns == built, "the same copy, not a new one"
    assert "Carrying on" in r.out, "this PATH still lacks ~/.local/bin, so update-shell failed, as uv's does"


def test_a_downloaded_node_older_than_22_is_replaced(mac: Mac) -> None:
    mac.add("uv", "npm")
    (mac.node_dir / "bin").mkdir(parents=True)
    (mac.node_dir / "bin" / "node").symlink_to(mac.fakes / "node-v20.0.0")
    (mac.node_dir / "old-file").write_text("")
    r = mac.run()
    assert r.rc == 0, r.err
    assert mac.calls() == ["uname -s", "node -v", *download(mac.home), *TAIL]
    assert not (mac.node_dir / "old-file").exists()


PING = (200, b'{"ok":true}')  # what ai-fact's GET /api/ping answers
OTHER = [(404, b'{"detail":"Not Found"}'), (200, b"<html>another app</html>")]


def busy(port: int) -> str:
    return f"error: port {port} is in use by another app: run PORT=<free port> ./install.sh\n"


class Ping(BaseHTTPRequestHandler):
    reply = PING
    seen: ClassVar[list[str]] = []  # each server's handler gets a list of its own

    def do_GET(self) -> None:
        self.seen.append(f"{self.command} {self.path} Host: {self.headers['Host']}")
        code, body = self.reply
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


class Listener(ThreadingHTTPServer):
    def __init__(self, host: str, port: int, handler: type[Ping]) -> None:
        self.address_family = family(host)
        super().__init__((host, port), handler)

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)  # not HTTPServer's, which looks up this host's name: no DNS here
        self.server_name, self.server_port = "localhost", self.server_address[1]


@pytest.fixture
def listening(mac: Mac) -> Iterator[Callable[..., list[type[Ping]]]]:
    """Starts servers on the install's port, one per (address, reply): an ai-fact started earlier, or another app.
    When one of the addresses has that port in use already, they all move to another port."""
    up: list[Listener] = []

    def start(*servers: tuple[str, tuple[int, bytes]]) -> list[type[Ping]]:
        for _ in range(5):
            handlers = [type("Handler", (Ping,), {"seen": [], "reply": reply}) for _, reply in servers]
            bound: list[Listener] = []
            try:
                for (host, _), handler in zip(servers, handlers, strict=True):
                    bound.append(Listener(host, mac.port, handler))
            except OSError:
                for srv in bound:
                    srv.server_close()
                mac.port = free_port()
                continue
            for srv in bound:
                threading.Thread(target=srv.serve_forever, daemon=True).start()
            up.extend(bound)
            return handlers
        pytest.fail(f"no port was free on all of {[host for host, _ in servers]}")

    yield start
    for srv in up:
        srv.shutdown()
        srv.server_close()


def test_with_ai_fact_already_running_it_opens_the_page_and_exits_without_a_second_server(
    mac: Mac, listening: Callable[..., list[type[Ping]]]
) -> None:
    [ai_fact] = listening(("127.0.0.1", PING))
    everything(mac)
    r = mac.run()
    assert r.rc == 0, r.err
    url = f"http://localhost:{mac.port}"
    assert mac.calls() == ["uname -s", "node -v", *TAIL[:-1], f"open {url}"]
    assert ai_fact.seen == [f"GET /api/ping Host: localhost:{mac.port}"]
    assert not mac.pid_file.exists()
    assert r.out.endswith(
        f"    ai-fact is already running at {url}: opening it.\n"
        "    To run this version, stop that one (Ctrl+C in its window) and start it again: ai-fact serve --open\n"
    )


@pytest.mark.parametrize("reply", OTHER, ids=["404", "html"])
@pytest.mark.parametrize("host", ADDRESSES)
def test_another_app_on_the_port_stops_it_with_no_server_and_no_browser(
    mac: Mac, listening: Callable[..., list[type[Ping]]], host: str, reply: tuple[int, bytes]
) -> None:
    listening((host, reply))
    everything(mac)
    r = mac.run()
    assert (r.rc, r.err) == (1, busy(mac.port))
    assert mac.calls() == ["uname -s", "node -v", *TAIL[:-1]], "no ai-fact serve, no open"
    assert not mac.pid_file.exists()


@NO_IPV6
def test_anything_on_ipv6_is_another_app_even_with_ai_fact_running_on_127_0_0_1(
    mac: Mac, listening: Callable[..., list[type[Ping]]]
) -> None:
    listening(("127.0.0.1", PING), ("::1", PING))  # the browser would open ::1's: ai-fact never listens there
    everything(mac)
    r = mac.run()
    assert (r.rc, r.err) == (1, busy(mac.port))
    assert mac.calls() == ["uname -s", "node -v", *TAIL[:-1]]


def test_a_listener_that_never_answers_is_given_3_seconds_then_counts_as_another_app(mac: Mac) -> None:
    everything(mac)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()  # connects, and never answers
        mac.port = s.getsockname()[1]
        r = mac.run()
    assert (r.rc, r.err) == (1, busy(mac.port))
    assert mac.calls() == ["uname -s", "node -v", *TAIL[:-1]]


def test_a_failing_uv_installer_stops_it(mac: Mac) -> None:
    r = mac.run(FAKE_CURL_FAIL="1")
    assert r.rc == 1
    assert "error: the uv installer failed" in r.err
    assert mac.calls() == ["uname -s", "curl -LsSf https://astral.sh/uv/install.sh"]


def test_a_failing_npm_ci_stops_it(mac: Mac) -> None:
    everything(mac)
    r = mac.run(FAKE_NPM_FAIL="ci")
    assert r.rc != 0
    assert mac.calls() == ["uname -s", "node -v", "npm ci"]


def test_a_home_with_a_space_in_it_works(mac: Mac, tmp_path: Path) -> None:
    mac.home = tmp_path / "my home"
    mac.home.mkdir()
    r = mac.run()
    assert r.rc == 0, r.err
    assert mac.calls() == ["uname -s", *UV, *download(mac.home), *TAIL]


def test_it_runs_from_another_folder(mac: Mac, tmp_path: Path) -> None:
    everything(mac)
    r = mac.run(cwd=tmp_path)
    assert r.rc == 0, r.err
    assert mac.field("npm ci", 1) == mac.field("npm run build", 1) == str(mac.clone / "web")
    assert mac.field("uv tool install --python 3.12 .", 1) == str(mac.clone)


def test_it_runs_as_dot_slash_install_sh(mac: Mac) -> None:
    everything(mac)
    r = mac.run("./install.sh")
    assert r.rc == 0, r.err
    assert mac.calls() == ["uname -s", "node -v", *TAIL]


def test_without_curl_it_says_how_to_get_it_and_stops_before_anything_runs(linux: Mac) -> None:
    (linux.bin / "curl").unlink()  # as on a fresh Ubuntu or Debian box
    r = linux.run()
    assert (r.rc, r.out) == (1, "==> Checking for curl\n")
    assert r.err == (
        "curl is not installed, and ai-fact's install script downloads uv and Node with it: nothing was installed.\n"
        "Install curl, then run ./install.sh again. For example, on Ubuntu or Debian (as root, leave out sudo):\n"
        "sudo apt-get update && sudo apt-get install -y curl\n"  # a fresh box has no package lists yet
    )
    assert linux.calls() == []
    assert list(linux.home.iterdir()) == []


def test_a_fresh_linux_box_gets_uv_and_nodes_linux_build_then_becomes_ai_fact_serve_open(linux: Mac) -> None:
    r = linux.run()
    assert r.rc == 0, r.err
    node = cached(linux)
    assert linux.calls() == ["uname -s", *UV, *download(linux.home, linux=node), *TAIL]
    assert blockers(linux) == []
    assert int(linux.pid_file.read_text()) == r.pid, "install.sh's own process became the server: exec"
    assert r.out.endswith(
        f"    ai-fact runs at http://localhost:{linux.port}: open it in your browser.\n"
        "    Keep this window open while you use it: Ctrl+C here stops it.\n"
        "    Install Claude Code by hand, as https://code.claude.com/docs/en/setup says,"
        " then sign in: claude auth login\n"
    )
    assert f"    Using Node v24.24.0 from {node}\n" in r.out
    assert sorted(p.name for p in node.parent.iterdir()) == ["node"], "no tarball or half-made folder left"
    assert linux.field("npm ci", 2) == str(node / "bin" / "node"), "the build uses the downloaded node"
    assert not (linux.home / "Library").exists()


@pytest.mark.parametrize(("cpu", "arch"), [("aarch64", "arm64"), ("arm64", "arm64"), ("x86_64", "x64")])
def test_each_name_of_a_linux_cpu_gets_nodes_linux_build_for_it(linux: Mac, cpu: str, arch: str) -> None:
    linux.add("uv", "npm")
    r = linux.run(FAKE_ARCH=cpu)
    assert r.rc == 0, r.err
    assert linux.calls() == ["uname -s", *download(linux.home, arch, cached(linux)), *TAIL]


def test_a_node_on_path_without_npm_gets_node_24_for_the_build(linux: Mac) -> None:
    linux.add("uv")
    linux.node("v24.0.0")  # new enough, but with no npm beside it, as Ubuntu's nodejs package installs it
    r = linux.run()
    assert r.rc == 0, r.err
    node = cached(linux)
    assert linux.calls() == ["uname -s", *download(linux.home, linux=node), *TAIL]
    assert linux.field("npm ci", 2) == linux.field("npm run build", 2) == str(node / "bin" / "node")


@pytest.mark.parametrize("xdg", [None, "", "xdg cache"], ids=["unset", "empty", "set"])
def test_linux_keeps_node_in_xdg_cache_home_else_in_dot_cache(linux: Mac, tmp_path: Path, xdg: str | None) -> None:
    linux.add("uv", "npm")
    cache = tmp_path / xdg if xdg else None  # an empty one counts as unset, as XDG says
    r = linux.run(**({} if xdg is None else {"XDG_CACHE_HOME": str(cache or "")}))
    assert r.rc == 0, r.err
    node = cached(linux, cache)
    assert linux.calls() == ["uname -s", *download(linux.home, linux=node), *TAIL]
    assert linux.field("npm ci", 2) == str(node / "bin" / "node")
    assert (linux.home / ".cache").exists() == (cache is None)


def test_on_linux_a_tarball_that_does_not_match_its_checksum_is_deleted_and_nothing_is_extracted(
    linux: Mac, tmp_path: Path
) -> None:
    linux.add("uv", "npm")
    f = tmp_path / "sums.txt"
    f.write_text(sums(b"", sha="0" * 64, build="linux"))
    r = linux.run(FAKE_SUMS=str(f))
    assert r.rc == 1
    assert "node-v24.24.0-linux-arm64.tar.gz does not match its checksum in SHASUMS256.txt" in r.err
    node = cached(linux)
    assert linux.calls() == ["uname -s", *download(linux.home, linux=node)[:4]], "checked, then stopped: tar never ran"
    assert list(node.parent.iterdir()) == [], "the tarball is deleted"


@pytest.mark.parametrize(("xdg_open", "said"), [(True, "opening it"), (False, "open it in your browser")])
def test_on_linux_with_ai_fact_already_running_xdg_open_opens_the_page_or_it_prints_the_url(
    linux: Mac, listening: Callable[..., list[type[Ping]]], xdg_open: bool, said: str
) -> None:
    [ai_fact] = listening(("127.0.0.1", PING))
    everything(linux)
    if xdg_open:
        linux.add("xdg-open")
    r = linux.run()
    assert r.rc == 0, r.err
    url = f"http://localhost:{linux.port}"
    assert linux.calls() == ["uname -s", "node -v", *TAIL[:-1], *([f"xdg-open {url}"] if xdg_open else [])]
    assert ai_fact.seen == [f"GET /api/ping Host: localhost:{linux.port}"]
    assert not linux.pid_file.exists()
    assert r.out.endswith(
        f"    ai-fact is already running at {url}: {said}.\n"
        "    To run this version, stop that one (Ctrl+C in its window) and start it again: ai-fact serve --open\n"
    )


def test_the_architecture_doc_names_what_this_test_fakes_and_what_it_runs_for_real() -> None:
    doc = " ".join((INSTALL.parent / "docs" / "ARCHITECTURE.md").read_text().split())
    about = doc[doc.index("`tests/integration/test_install_script.py` runs") :].split("`tests/fakes/")[0]
    named = set(re.findall(r"[\w-]+", about))
    assert set(FAKED) <= named, f"unnamed: {set(FAKED) - named}"
    assert {"sha256sum", "sbin"} <= named, "what a host needs for real: a Mac's sha256sum is in /sbin"
    assert "every tool it calls" not in about
