#!/bin/bash
# install.sh on this Mac as a new user runs it (a throwaway HOME, none of this shell's PATH, real downloads), then
# the whole first run in Google Chrome with a real Claude (web/fresh/first-run.spec.ts), with one sign-in by the
# person, or none with a Claude token (README.md). Needs the network, Google Chrome and `make setup`; about 10 minutes,
# and a few small Claude calls. The screenshots and install.sh's output stay in web/test-results/fresh.
set -euo pipefail

[ "$(uname -s)" = Darwin ] || {
  echo "FAIL this check is for macOS: on Linux, run make check-install-linux" >&2
  exit 1
}
# after PATH, ai-fact looks for Claude Code in these, whatever HOME says (claude_bin in src/ai_fact/paths.py): with
# one there, the advisor would install nothing
for c in /opt/homebrew/bin/claude /usr/local/bin/claude; do
  [ ! -e "$c" ] || {
    echo "FAIL this check needs a Mac without $c: a new user's ai-fact would use it, and install no Claude Code" >&2
    exit 1
  }
done
cd "$(dirname "$0")/../.."
# a Claude token, trimmed, signs the new user's Claude Code in instead of the person: it goes down a pipe into the
# environment install.sh runs in, so no argv holds it
token_file=${AI_FACT_TEST_TOKEN_FILE:-$HOME/.config/ai-fact/test-claude-token}
token=
[ ! -r "$token_file" ] || token=$(<"$token_file")
token=${token#"${token%%[![:space:]]*}"}
token=${token%"${token##*[![:space:]]}"}
if [[ $token == *[[:space:]]* ]]; then
  echo "FAIL $token_file holds more than the token: save only the token claude setup-token prints" >&2
  exit 1
fi
signin=person
[ -z "$token" ] || signin=token
port=${AI_FACT_MAC_PORT:-8793} # not 8787: install.sh would open an ai-fact already running there instead
box=$(mktemp -d "${TMPDIR:-/tmp}/ai-fact-fresh-mac.XXXXXX")
home=$box/home
out=web/test-results/fresh
failed=0
pass() { echo "PASS $*"; }
fail() {
  echo "FAIL $*"
  failed=1
}
cleanup() {
  mkdir -p "$out" && cp "$box/install.log" "$out/" 2>/dev/null || true
  pkill -f "$box" || true # the server and the sign-in it started: both run from the box
  # the Claude installer runs in a session of its own, in the data folder
  kill $(lsof -t "$home/.ai-fact" 2>/dev/null) 2>/dev/null || true
  for _ in 1 2 3 4 5; do
    pgrep -f "$box" >/dev/null || break
    sleep 1
  done
  rm -rf "$box"
}
trap cleanup EXIT

# this Mac's own shell files and ~/.local/bin, which an install that missed the new HOME would change
mine() {
  for f in .zshrc .zprofile .bashrc .bash_profile .profile .local/bin; do
    stat -f '%N %m' "$HOME/$f" 2>/dev/null || echo "$HOME/$f absent"
  done
  ls -A "$HOME/.local/bin" 2>/dev/null || true
}
before=$(mine)

echo "Copying the files an unzipped download holds into a new HOME"
mkdir -p "$home/ai-fact" "$box/tmp" "$box/shims"
git ls-files -z --cached --others --exclude-standard |
  while IFS= read -r -d '' f; do [ ! -e "$f" ] || printf '%s\0' "$f"; done | # a file deleted since is in no download
  COPYFILE_DISABLE=1 tar --no-xattrs --null -T - -cf - | tar -xf - -C "$home/ai-fact"

# Stands in for macOS's open. The page the server opens is only noted: the check opens it in Chrome itself. Claude's
# sign-in page goes on to the real open, so it opens in the person's own browser, where they sign in; of it, and of
# any other site, only the origin is noted, since a sign-in link logs in once.
cat >"$box/shims/open" <<EOF
#!/bin/sh
for a in "\$@"; do
  case "\$a" in
    http://localhost:$port | http://localhost:$port/*) echo "\$a" >>"$box/opened.log" ;;
    https://claude.ai/* | https://*.claude.ai/* | https://claude.com/* | https://*.claude.com/* | https://*.anthropic.com/*)
      echo "\$a" | sed -E 's|^(https://[^/?#]+).*|\1|' >>"$box/opened.log"
      /usr/bin/open "\$a" ;;
    *) echo "\$a" | sed -E 's|^([a-z]+://[^/?#]+).*|\1|' >>"$box/opened.log" ;;
  esac
done
EOF
chmod +x "$box/shims/open"
# Stands in for macOS's keychain tool, which Claude Code finds on PATH. The new HOME has no keychain, so the real
# tool would pop up "Keychain Not Found" at the sign-in. This one says there is none, as the real one does, and
# Claude Code keeps the sign-in in a file in the new HOME, which goes with it. What it reads on stdin is dropped.
cat >"$box/shims/security" <<'EOF'
#!/bin/sh
[ "$1" != -i ] || cat >/dev/null
echo "security: this test's HOME has no keychain" >&2
exit 44
EOF
chmod +x "$box/shims/security"

echo "Running install.sh as a new user: nothing installed, and none of this shell's PATH or variables"
# BROWSER for the server's Python, whose webbrowser asks osascript, not open
vars=(HOME="$home" USER="$USER" LOGNAME="$USER" SHELL=/bin/zsh TERM=xterm-256color LANG=en_US.UTF-8 TMPDIR="$box/tmp/"
  PATH="$box/shims:/usr/bin:/bin:/usr/sbin:/sbin" BROWSER="$box/shims/open" PORT="$port")
if [ "$signin" = token ]; then # bash reads it from the pipe into the variable Claude Code reads, for install.sh
  printf '%s\n' "$token" | (cd "$home/ai-fact" && exec env -i "${vars[@]}" /bin/bash -c \
    'IFS= read -r CLAUDE_CODE_OAUTH_TOKEN && export CLAUDE_CODE_OAUTH_TOKEN && exec ./install.sh </dev/null') \
    >"$box/install.log" 2>&1 &
else
  (cd "$home/ai-fact" && exec env -i "${vars[@]}" ./install.sh) >"$box/install.log" 2>&1 &
fi
pid=$!
# uv, Python and Node come down, the page is built, and the server opens the page once it listens
for _ in $(seq 600); do
  grep -q . "$box/opened.log" 2>/dev/null && break
  kill -0 "$pid" 2>/dev/null || break
  sleep 2
done
if [ "$(head -1 "$box/opened.log" 2>/dev/null)" = "http://localhost:$port" ]; then
  pass "install.sh set everything up and opened http://localhost:$port after ${SECONDS}s"
else
  fail "install.sh opened no page. Its last lines:"
  tail -25 "$box/install.log"
  exit 1
fi
for f in .local/bin/uv Library/Caches/ai-fact/node/bin/node .local/bin/ai-fact; do
  if [ -x "$home/$f" ]; then pass "~/$f is in the new HOME"; else fail "no ~/$f in the new HOME"; fi
done

if [ "$signin" = token ]; then
  echo "The first run in Google Chrome with a new profile, signed in by the Claude token in $token_file"
else
  echo "The first run in Google Chrome with a new profile. When Claude's sign-in page opens in your browser, sign in"
fi
# the spec hears the mode, never the token
if (cd web && AI_FACT_FRESH_OPENED="$box/opened.log" AI_FACT_FRESH_SIGNIN=$signin npx playwright test \
  -c playwright.fresh.config.ts); then
  pass "the first run in Chrome: the advisor, the setup guide, the settings, an agent, a factory and a task done"
else
  fail "the first run in Chrome: see $out"
fi
for f in .local/bin/claude .claude/agents/smoke-tester.md .claude/skills/fresh-install-check/SKILL.md; do
  if [ -e "$home/$f" ]; then pass "~/$f is in the new HOME"; else fail "no ~/$f in the new HOME"; fi
done
if [ "$(mine)" = "$before" ]; then
  pass "this Mac's own shell files and ~/.local/bin are as they were"
else
  fail "this Mac's own shell files or ~/.local/bin changed:"
  diff <(echo "$before") <(mine) || true
fi

echo "Screenshots and install.sh's output: $out"
if [ "$failed" = 0 ]; then echo "All steps passed."; else
  echo "Some steps FAILED."
  exit 1
fi
