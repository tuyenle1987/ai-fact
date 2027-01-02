#!/bin/bash
# install.sh on a fresh Linux box: the copy's files, as an unzipped download holds them, streamed into a stock
# container (docker run --rm: nothing mounted, no port published), where each step prints PASS or FAIL; then, on the
# desktop it adds there, the page install.sh opens in Firefox and the whole first run in it, with a Claude token. It
# needs Docker and the network. AI_FACT_LINUX_IMAGE and AI_FACT_LINUX_PLATFORM pick another image and platform.
set -euo pipefail

if [ "${1:-}" != --inside ]; then
  image=${AI_FACT_LINUX_IMAGE:-ubuntu:24.04}
  platform=${AI_FACT_LINUX_PLATFORM:-}
  # a tag pulled for another platform replaces this machine's own image of that tag, for everyone on this Docker
  if [ -n "$platform" ] && [[ $image != *@sha256:* ]]; then
    echo "FAIL to run on $platform, pin the image by digest (name@sha256:...), not the tag $image" >&2
    exit 1
  fi
  cd "$(dirname "$0")/../.."
  # step f's Claude token, trimmed: it goes into the box as the first line of the stream, so no argv holds it
  token_file=${AI_FACT_TEST_TOKEN_FILE:-$HOME/.config/ai-fact/test-claude-token}
  token=
  [ ! -r "$token_file" ] || token=$(<"$token_file")
  token=${token#"${token%%[![:space:]]*}"}
  token=${token%"${token##*[![:space:]]}"}
  if [[ $token == *[[:space:]]* ]]; then
    echo "FAIL $token_file holds more than the token: save only the token claude setup-token prints" >&2
    exit 1
  fi
  said="no Claude token: none in $token_file"
  [ -z "$token" ] || said="the Claude token in $token_file"
  tmp=${TMPDIR:-/tmp}
  shots=$(mktemp -d "${tmp%/}/ai-fact-install-check.XXXXXX")
  keep() { # the check's lines, less each screenshot it sends as base64 between its marks, which lands in $shots
    local line name= re='^@@shot ([a-z]+\.png)$'
    while IFS= read -r line; do
      if [ -z "$name" ] && [[ $line =~ $re ]]; then
        name=${BASH_REMATCH[1]}
      elif [ -z "$name" ]; then
        printf '%s\n' "$line"
      elif [ "$line" != @@end ]; then
        printf '%s\n' "$line" >>"$shots/$name.b64"
      else
        base64 -d <"$shots/$name.b64" >"$shots/$name" || echo "FAIL to decode $name"
        rm -f "$shots/$name.b64"
        name=
      fi
    done
  }
  echo "Streaming the copy's files into a fresh $image${platform:+ for $platform}, with $said"
  box=ai-fact-install-check-$$
  # Ctrl+C: docker passes it to the box's init, which passes it to the check's process group (TINI_KILL_PROCESS_GROUP),
  # and the check ends; if this script ends first, as on a third Ctrl+C, the box goes with it
  trap 'docker kill "$box" >/dev/null 2>&1 || true' EXIT
  {
    printf '%s\n' "$token" # a builtin: its line is in no process's argv
    git ls-files -z --cached --others --exclude-standard |
      while IFS= read -r -d '' f; do [ ! -e "$f" ] || printf '%s\0' "$f"; done | # one deleted since is in no download
      COPYFILE_DISABLE=1 tar --no-xattrs --null -T - -cf -
  } | docker run --rm -i --init -e TINI_KILL_PROCESS_GROUP=1 --name "$box" ${platform:+--platform "$platform"} \
    "$image" bash -c '
      IFS= read -r token && mkdir ~ubuntu/ai-fact && tar -xf - -C ~ubuntu/ai-fact --no-same-owner &&
      chown -R ubuntu: ~ubuntu/ai-fact &&
      AI_FACT_CHECK_TOKEN=$token exec bash ~ubuntu/ai-fact/tests/linux/fresh-install.sh --inside' |
    keep && rc=0 || rc=$?
  if [ -n "$(ls "$shots")" ]; then
    echo "The screenshots, on this machine: $shots ($(cd "$shots" && echo *))"
  else
    rmdir "$shots"
  fi
  exit "$rc"
fi

# Inside, as root. The user ubuntu runs install.sh in a login shell, as a new terminal would.
# Ctrl+C on the host reaches this script's process group (TINI_KILL_PROCESS_GROUP): the check ends when the step it
# waits on does. Without the trap, bash would go on to the next step when that step exits rather than dies, as
# runuser, which runs browser.py, does: it exits 130
trap 'exit 130' INT
token=${AI_FACT_CHECK_TOKEN-} # the Claude token the stream began with, or none
unset AI_FACT_CHECK_TOKEN     # out of every step's environment: step c hands it to the server's session alone
home=~ubuntu
copy=$home/ai-fact
work=/run/ai-fact-check # the check's own files, which no step may count as installed
mkdir "$work"
failed=0
pass() { echo "PASS $*"; }
fail() {
  echo "FAIL $*"
  failed=1
}
as_user() { su - ubuntu -c "$1" </dev/null; }
user() { runuser -u ubuntu -- "$@" </dev/null; }
short() { echo "~${1#"$home"}"; }
get() ( # the reply to GET $1 on port 8787, headers and all, asked with bash's own /dev/tcp, not curl
  exec 3<>/dev/tcp/127.0.0.1/8787 || exit 1
  printf 'GET %s HTTP/1.0\r\nHost: localhost:8787\r\nConnection: close\r\n\r\n' "$1" >&3
  timeout 10 cat <&3
) 2>/dev/null
pinged() { [[ $(get /api/ping) == "HTTP/1."?" 200 "*$'\r\n\r\n{"ok":true}' ]]; }
servers() { # the pid of each ai-fact serve running
  local p
  for p in /proc/[0-9]*; do
    [[ $(tr '\0' ' ' 2>/dev/null <"$p/cmdline") != *"/ai-fact serve "* ]] || echo "${p#/proc/}"
  done
}

echo "    a. install.sh as ubuntu on the bare box"
# an amd64 image on an Apple silicon Mac runs under Rosetta, which makes ~/.cache/rosetta for a user's first
# program: make it before the mark, and count what Rosetta adds there as no install
as_user true
touch "$work/start"
out=$(as_user 'cd ~/ai-fact && ./install.sh' 2>&1) && rc=0 || rc=$?
new=$(find / -xdev -newer "$work/start" -not -path "$work" -not -path "$work/*" -not -path "$home/.cache/rosetta*" \
  2>/dev/null) || true
if [ "$rc" != 0 ] && [[ $out == *"curl is not installed"*"sudo apt-get install -y curl"* ]] && [ -z "$new" ]; then
  pass "a. it stops with the curl message, exit $rc, and installs nothing: no file changed"
  grep -v '^==>' <<<"$out" | sed 's/^/       /'
else
  fail "a. exit $rc, changed: ${new:-no file}"
  printf '%s\n' "$out"
  exit 1
fi

said=$(sed -n '/on Ubuntu or Debian/{n;p;}' <<<"$out") # the command the message gives, on the line after
cmd=${said//sudo /}                                     # as the message says for root, and this image has no sudo
if [ -n "$cmd" ] && DEBIAN_FRONTEND=noninteractive bash -c "$cmd" >"$work/apt.log" 2>&1 &&
  command -v curl >/dev/null; then
  pass "b. as root, what the message says, less sudo: $cmd"
else
  fail "b. as root: ${cmd:-the message gives no command}"
  tail -20 "$work/apt.log"
  exit 1
fi

echo "    c. a desktop, as root; then install.sh as ubuntu again, in its session, in the background: a few minutes"
# What a fresh Ubuntu desktop has and this box does not: Firefox, from Mozilla's APT repository, as Ubuntu's is a snap,
# which does not run in a container; an Xvfb screen; a session bus, through which a second firefox hands its page to
# the one running; fonts; and Mesa, which draws WebGL in software. None of it is uv, Python or Node.
mozilla=https://packages.mozilla.org/apt
desktop() {
  local key=/etc/apt/keyrings/packages.mozilla.org.asc
  install -d -m 0755 /etc/apt/keyrings && curl -fsSL "$mozilla/repo-signing-key.gpg" -o "$key" &&
    echo "deb [signed-by=$key] $mozilla mozilla main" >/etc/apt/sources.list.d/mozilla.list &&
    printf 'Package: *\nPin: origin packages.mozilla.org\nPin-Priority: 1000\n' >/etc/apt/preferences.d/mozilla &&
    apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends firefox xvfb xdg-utils \
    dbus-daemon fonts-dejavu-core fonts-noto-color-emoji libgl1-mesa-dri libegl1 libgl1
}
run=/run/user/$(id -u ubuntu) # XDG_RUNTIME_DIR, as a desktop login makes it
# the session a new terminal on that desktop has; MOZ_MARIONETTE=1 also makes Firefox, however it starts, listen on
# 127.0.0.1:2828 for Marionette, its remote protocol, which the check reads the page through
session="DISPLAY=:0 XDG_RUNTIME_DIR=$run DBUS_SESSION_BUS_ADDRESS=unix:path=$run/bus MOZ_MARIONETTE=1"
if desktop >"$work/desktop.log" 2>&1; then
  install -d -m 1777 /tmp/.X11-unix # the screen's socket folder, as a desktop makes it
  install -d -m 0700 -o ubuntu -g ubuntu "$run" "$work/screen"
  user Xvfb :0 -screen 0 1280x800x24 -nolisten tcp -fbdir "$work/screen" >"$work/xvfb.log" 2>&1 &
  user dbus-daemon --session --fork --address="unix:path=$run/bus" >"$work/dbus.log" 2>&1 || true
  for _ in $(seq 30); do [ ! -S /tmp/.X11-unix/X0 ] || break; sleep 1; done
fi
v=$(firefox --version 2>/dev/null) || v=
from=$(apt-cache policy firefox 2>/dev/null | sed -n '/^ \*\*\* /{n;s/^ *//;p;}') # where its version came from
default=$(user env $session xdg-settings get default-web-browser 2>/dev/null) || default=
tools=$(as_user 'command -v uv python3 node nodejs npm') || true
if [[ $v == "Mozilla Firefox "* && $from == *" $mozilla "* ]] && [ "$default" = firefox.desktop ] &&
  [ -S /tmp/.X11-unix/X0 ] && [ -S "$run/bus" ] && [ -z "$tools" ]; then
  pass "c. the desktop: $v from packages.mozilla.org, the default web browser ($default), on an Xvfb screen, :0," \
    "with a session bus; and still no uv, Python or Node"
else
  fail "c. the desktop: ${v:-no Firefox}, from ${from:-nowhere}; the default browser: ${default:-none}; already here:" \
    "${tools:-nothing}"
  tail -20 "$work/desktop.log"
  cat "$work/xvfb.log" "$work/dbus.log" 2>/dev/null
  exit 1
fi
t0=$SECONDS
# with a token, this session has it as Claude Code reads it, so the server and each claude it runs are signed in: su -
# clears the environment but for what it is told to keep
kept=
[ -z "$token" ] || kept=--whitelist-environment=CLAUDE_CODE_OAUTH_TOKEN
{
  CLAUDE_CODE_OAUTH_TOKEN=$token su - ubuntu ${kept:+"$kept"} -c "export $session; cd ~/ai-fact && exec ./install.sh" \
    </dev/null >"$work/install.log" 2>&1 && rc=0 || rc=$?
  echo "$rc" >"$work/rc"
} &
until pinged || [ -e "$work/rc" ] || [ $((SECONDS - t0)) -ge 1800 ]; do sleep 2; done
if pinged; then
  pass "c. ai-fact serves on port 8787, $((SECONDS - t0)) s after install.sh started"
else
  ended=$(cat "$work/rc" 2>/dev/null) && ended="exited $ended" || ended="still runs"
  fail "c. nothing answers on port 8787 after $((SECONDS - t0)) s, and install.sh $ended"
  tail -40 "$work/install.log"
  exit 1
fi
uv=$home/.local/bin/uv
ai=$(readlink -f "$home/.local/bin/ai-fact") || ai=$home/.local/bin/ai-fact # its uv tool environment's
py=${ai%/*}/python
node_dir=$home/.cache/ai-fact/node
node=$node_dir/bin/node
v=$(user "$uv" --version) || v=
if [[ $v == "uv "* ]] && grep -q '^    Not found: running its official installer' "$work/install.log"; then
  pass "c. uv, by its installer: $v, in $(short "$uv")"
else
  fail "c. uv: ${v:-none} in $(short "$uv")"
fi
v=$(user "$py" -c 'import sys; print(sys.version.split()[0])') || v=
real=$(readlink -f "$py")
if [[ $v == 3.12.* && $real == "$home"/.local/share/uv/python/* ]]; then
  pass "c. Python $v, through uv: $(short "$real")"
else
  fail "c. Python ${v:-none}, at $real"
fi
v=$(user "$node" -p 'process.version + " " + process.platform + "-" + process.arch') || v=
if [[ $v == "v24."*" linux-"* ]] &&
  grep -qF "Downloading Node 24 from nodejs.org into $node_dir" "$work/install.log"; then
  pass "c. Node $v, nodejs.org's build, downloaded into $(short "$node_dir")"
else
  fail "c. Node: ${v:-none} at $(short "$node")"
fi
page=$(user "$py" -c 'from ai_fact import paths; print(paths.index_html())') || page=
if [ -s "$copy/src/ai_fact/static/index.html" ] && [ -s "$page" ]; then
  pass "c. the page, built into the copy's src/ai_fact/static and installed with ai-fact"
else
  fail "c. the page: built ${page:-nowhere}"
fi
v=$(user "$py" -c 'import importlib.metadata as m; print(m.version("ai-fact"))') || v=
if [ -n "$v" ] && grep -q '^Seeded .*config.json' "$work/install.log" && [ -s "$home/.ai-fact/config.json" ]; then
  pass "c. ai-fact $v, in $(short "$home/.local/bin/ai-fact"), and its setup seeded ~/.ai-fact/config.json"
else
  fail "c. ai-fact ${v:-not installed}, or its setup"
fi
sed -n '/^==> Starting ai-fact/,$p' "$work/install.log" | sed 's/^/       /'

reply=$(get /api/ping) || reply=
if [[ $reply == "HTTP/1."?" 200 "* ]] && [ "${reply#*$'\r\n\r\n'}" = '{"ok":true}' ]; then
  pass 'd. GET /api/ping answers {"ok":true}'
else
  fail "d. GET /api/ping answers ${reply:-nothing}"
fi
runuser -u ubuntu -- "$py" -I - "$copy/src/ai_fact/examples/seed.json" <<'PY' || failed=1
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

BASE = "http://127.0.0.1:8787/"
bad = False


def get(path):
    try:
        with urllib.request.urlopen(urllib.parse.urljoin(BASE, path), timeout=30) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""


def say(ok, line):
    global bad
    bad = bad or not ok
    print(("PASS " if ok else "FAIL ") + line, flush=True)


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.inline = [], 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and a.get("src"):
            self.links.append(a["src"])
        elif tag == "script":
            self.inline += 1
        elif tag == "link" and "stylesheet" in (a.get("rel") or "").split() and a.get("href"):
            self.links.append(a["href"])


try:
    code, html = get("/")
    page = Page()
    page.feed(html)
    codes = [get(u)[0] for u in page.links]
    built = "<title>ai-fact</title>" in html and "isn't built yet" not in html and (page.links or page.inline)
    linked = f"each of the {len(codes)} it links answers {codes}" if codes else "it links none: they are inline"
    say(
        code == 200 and bool(built) and all(c == 200 for c in codes),
        f"d. GET / serves the built page, {len(html)} characters; of its scripts and stylesheets, {linked}",
    )
except Exception as e:  # any error is this check's FAIL
    say(False, f"d. GET /: {e!r}")

try:
    seed = json.load(open(sys.argv[1]))
    code, body = get("/api/state")
    state = json.loads(body)
    agents, workflows = seed["agents"], seed["workflows"]
    say(
        code == 200 and state["agents"] == agents and state["workflows"] == workflows,
        f"d. GET /api/state holds the seeded {len(agents)} agents and {len(workflows)} workflows: "
        + ", ".join(a["name"] for a in state["agents"]),
    )
except Exception as e:
    say(False, f"d. GET /api/state: {e!r}")

try:
    code, body = get("/api/advisor")
    adv = json.loads(body)
    # the page may have started the install already; browser.py reads the advisor saying Claude Code was missing
    say(
        code == 200 and adv["canInstall"] is True,
        f"d. GET /api/advisor says canInstall {json.dumps(adv['canInstall'])}: the advisor installs Claude Code on this"
        f" box (so far installing {json.dumps(adv['installing'])}, installed {json.dumps(adv['installed'])})",
    )
except Exception as e:
    say(False, f"d. GET /api/advisor: {e!r}")
sys.exit(1 if bad else 0)
PY
found=$(as_user 'command -v ai-fact') || found=
if [ "$found" = "$home/.local/bin/ai-fact" ] && as_user 'ai-fact --help' >/dev/null 2>&1; then
  pass "d. a new login shell of ubuntu finds ai-fact, in $(short "$found"), and runs it"
else
  fail "d. a new login shell of ubuntu finds ${found:-no ai-fact}"
fi
# the browser install.sh's serve --open started, the page in it and the screen (tests/linux/browser.py)
user env $session "$py" -I "$copy/tests/linux/browser.py" page "$work/screen/Xvfb_screen0" || failed=1

echo "    e. install.sh as ubuntu a third time, in the same session, while the server runs"
before=$(servers)
# into a file, as in step c: a firefox the re-run's xdg-open starts, which may never exit, outlives the timeout (su -c
# gives its shell a session of its own and kills only that shell), and $(...) would wait for it to close its pipe
timeout 1800 su - ubuntu -c "export $session; cd ~/ai-fact && ./install.sh" >"$work/rerun.log" 2>&1 </dev/null &&
  rc=0 || rc=$?
out=$(cat "$work/rerun.log")
after=$(servers)
if [ "$rc" = 0 ] && [[ $out == *$'\n    ai-fact is already running at http://localhost:8787: '* ]] &&
  [ -n "$before" ] && [ "$after" = "$before" ] && [ "$(wc -l <<<"$after")" = 1 ] && pinged; then
  pass "e. it takes the already-running path: exit 0, the URL printed, and still one server, pid $after"
  sed -n '/already running/,$p' <<<"$out" | sed 's/^/       /'
else
  fail "e. exit $rc; ai-fact serve pids before: ${before:-none}, after: ${after:-none}"
  tail -20 <<<"$out"
fi
user env $session "$py" -I "$copy/tests/linux/browser.py" tabs || failed=1

echo "    f. the whole first run in that Firefox, signed in by the Claude token"
if [ -n "$token" ]; then
  user env $session "$py" -I "$copy/tests/linux/browser.py" run "$work/screen/Xvfb_screen0" || failed=1
else
  fail "f. no Claude token: make one with claude setup-token and save it in ~/.config/ai-fact/test-claude-token, or" \
    "the file AI_FACT_TEST_TOKEN_FILE names (README.md, Checking a fresh install)"
fi

if [ "$failed" = 0 ]; then
  echo "PASS every step, in $((SECONDS / 60)) min $((SECONDS % 60)) s"
else
  echo "FAIL not every step passed, after $((SECONDS / 60)) min $((SECONDS % 60)) s"
fi
exit "$failed"
