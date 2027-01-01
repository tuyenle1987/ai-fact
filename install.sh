#!/bin/bash
# ai-fact's install for macOS and Linux, from a clone or an unzipped download. It fetches uv only when it is missing,
# and Node only when this machine's is missing, older than 22 or without npm; the page, the ai-fact command and its
# data folder are set up on every run, so a re-run is safe. Then it opens the page, starting ai-fact unless one is
# running, or stops when another app has the port; on macOS the advisor there installs Claude Code.
set -euo pipefail

echo "==> Checking for curl"
if ! command -v curl >/dev/null; then
  echo "curl is not installed, and ai-fact's install script downloads uv and Node with it: nothing was installed." >&2
  echo "Install curl, then run ./install.sh again. For example, on Ubuntu or Debian (as root, leave out sudo):" >&2
  echo "sudo apt-get update && sudo apt-get install -y curl" >&2
  exit 1
fi

echo "==> Checking this is macOS or Linux"
case "$(uname -s)" in # os: nodejs.org's name for this system's builds
  Darwin) os=darwin box=Mac cache="$HOME/Library/Caches" ;;
  Linux) os=linux box=machine cache="${XDG_CACHE_HOME:-$HOME/.cache}" ;;
  *)
    echo "ai-fact's install script supports macOS and Linux only for now." >&2
    exit 1
    ;;
esac

echo "==> Working in the script's folder"
cd "$(dirname "$0")"

die() {
  echo "error: $*" >&2
  exit 1
}
# uv's installer puts uv in ~/.local/bin, which this shell's PATH may not hold yet
have() { command -v "$1" || { [ -x "$HOME/.local/bin/$1" ] && echo "$HOME/.local/bin/$1"; }; }

echo "==> uv"
if ! have uv >/dev/null; then
  echo "    Not found: running its official installer"
  curl -LsSf https://astral.sh/uv/install.sh | sh || die "the uv installer failed"
fi
uv=$(have uv) || die "uv is not installed: see https://docs.astral.sh/uv/getting-started/installation/"

echo "==> Node 22 or later, to build the page"
node_ok() { # $1, or the node on PATH with an npm there too, runs and is 22 or later
  local v
  # Ubuntu's nodejs package has no npm, which the build needs: without it, the download brings its own
  [ -n "${1:-}" ] || command -v npm >/dev/null || return 1
  v=$("${1:-node}" -v 2>/dev/null) || return 1
  v=${v#v}
  [ "${v%%.*}" -ge 22 ] 2>/dev/null
}
node_dir="$cache/ai-fact/node"
build_path=$PATH
if ! node_ok; then
  if ! node_ok "$node_dir/bin/node"; then
    case "$(uname -m)" in
      arm64 | aarch64) arch=arm64 ;;
      x86_64) arch=x64 ;;
      *) die "no Node download for this $box's CPU ($(uname -m)): get Node 22 or later from https://nodejs.org" ;;
    esac
    base=https://nodejs.org/dist/latest-v24.x
    echo "    Downloading Node 24 from nodejs.org into $node_dir"
    sums=$(curl -fsSL "$base/SHASUMS256.txt") || die "could not download $base/SHASUMS256.txt"
    line=$(printf '%s\n' "$sums" | grep -m 1 -E "^[0-9a-f]{64}  node-v24\.[0-9]+\.[0-9]+-$os-$arch\.tar\.gz\$") ||
      die "$base/SHASUMS256.txt has no checksum for Node's $os-$arch .tar.gz: nothing was downloaded"
    name=${line##* }
    tgz="$node_dir.tar.gz"
    mkdir -p "${node_dir%/*}"
    rm -rf "$tgz" "$node_dir.new"
    curl -fsSL -o "$tgz" "$base/$name" || {
      rm -f "$tgz"
      die "could not download $base/$name"
    }
    # perl's shasum is on every Mac, not on every Linux box, where coreutils has sha256sum
    if [ "$os" = darwin ]; then
      got=$(shasum -a 256 "$tgz")
    else
      got=$(sha256sum "$tgz")
    fi
    if [ "${got%% *}" != "${line%% *}" ]; then
      rm -f "$tgz"
      die "$name does not match its checksum in SHASUMS256.txt: it was deleted and nothing was extracted"
    fi
    mkdir "$node_dir.new"
    tar -xzf "$tgz" -C "$node_dir.new" --strip-components 1 || {
      rm -rf "$tgz" "$node_dir.new"
      die "could not extract $name"
    }
    rm -rf "$tgz" "$node_dir"
    mv "$node_dir.new" "$node_dir"
    node_ok "$node_dir/bin/node" || die "the Node in $node_dir does not run: get Node 22 or later from https://nodejs.org"
  fi
  echo "    Using Node $("$node_dir/bin/node" -v) from $node_dir"
  build_path="$node_dir/bin:$PATH"
fi

echo "==> Building the page"
(PATH=$build_path && cd web && npm ci && npm run build)

echo "==> Installing the ai-fact command"
# uv (0.12) rebuilds a local folder on every install, so a re-run picks up the clone's new source
"$uv" tool install --python 3.12 .
bin=$("$uv" tool dir --bin)
# on a re-run before a new terminal, uv fails here: the shell files are already up to date
"$uv" tool update-shell || echo "    Carrying on: a new terminal needs $bin on PATH to find ai-fact"

echo "==> ai-fact setup"
"$bin/ai-fact" setup

echo "==> Starting ai-fact"
# Who answers GET /api/ping at $1 on port $2, asked with bash's own /dev/tcp, not curl: exit 0 for ai-fact, 1 when
# nothing listens there, more for another app. A subshell: a refused connect ends only it.
ask() (
  exec 2>/dev/null 3<>"/dev/tcp/$1/$2" || exit 1
  printf 'GET /api/ping HTTP/1.0\r\nHost: localhost:%s\r\nConnection: close\r\n\r\n' "$2" >&3 || exit 2
  reply= # bash 3.2's read sets nothing when it times out, and set -u would end this subshell as "nothing"
  IFS= read -r -t 3 -d '' reply <&3 || true # waits up to 3 seconds for the whole reply
  [[ $reply == "HTTP/1."?" 200 "* && $reply == *'{"ok":true}' ]] || exit 2
)
port=${PORT:-8787} # the port serve takes too
url="http://localhost:$port"
# ai-fact listens on 127.0.0.1 only, and localhost is ::1 first: the browser would open anything on ::1, or another
# app on 127.0.0.1
on4=0 && ask 127.0.0.1 "$port" || on4=$?
on6=0 && ask ::1 "$port" || on6=$?
if [ "$on4" -gt 1 ] || [ "$on6" != 1 ]; then
  die "port $port is in use by another app: run PORT=<free port> ./install.sh"
fi
opener=open # what opens the page: on Linux xdg-open, and a box without one gets the URL to open instead
[ "$os" = darwin ] || opener=$(command -v xdg-open || true)
if [ "$on4" = 0 ]; then
  if [ -n "$opener" ]; then
    echo "    ai-fact is already running at $url: opening it."
  else
    echo "    ai-fact is already running at $url: open it in your browser."
  fi
  echo "    To run this version, stop that one (Ctrl+C in its window) and start it again: ai-fact serve --open"
  [ -z "$opener" ] || "$opener" "$url" || echo "    Could not open a browser: go to $url"
  exit 0
fi
if [ "$os" = darwin ]; then
  echo "    ai-fact runs at $url and opens in your browser."
else # on a box without a browser, serve --open opens nothing
  echo "    ai-fact runs at $url: open it in your browser."
fi
echo "    Keep this window open while you use it: Ctrl+C here stops it."
if [ "$os" = darwin ]; then
  echo "    The advisor in the page finishes the setup: it installs Claude Code and asks you to sign in."
else # the advisor installs Claude Code on macOS only
  echo "    Install Claude Code by hand, as https://code.claude.com/docs/en/setup says, then sign in: claude auth login"
fi
exec "$bin/ai-fact" serve --open
