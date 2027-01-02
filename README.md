# ai-fact

A small local UI for turning [Claude Code](https://claude.com/claude-code) into a
team of scheduled watchers and ticket-tackling agents — without hand-writing
skill files, launchd plists, or run commands.

Three primitives:

- **Playbook** — a read-only job that hooks into sources (Slack, Jira, a DB, New
  Relic, a repo, a URL), says what to index, and runs on a timer (hourly / daily /
  weekly). It becomes a Claude Code skill + a schedule.
- **Agent** — a persona + a model + the playbooks it carries as skills.
- **Workflow** — ordered steps, each run by an agent *or* a human, triggered by a
  task (a Jira ticket). Different agents hand off on the ticket. A step range can
  **loop** until a condition (e.g. reviewer → dev → reviewer until it's clean).

Everything is generated in the browser. The server only writes the files Claude
Code reads and runs `claude -p`. One source of truth, thin backend.

## Setup

On macOS or Linux, from a clone or an unzipped download:

```sh
./install.sh
```

It installs only what is missing, each from its own source:

- **uv**, through [its official installer](https://docs.astral.sh/uv/getting-started/installation/).
  uv adds a PATH line to your shell's startup file, so a new terminal finds `uv` and `ai-fact`.
- **Node 24** from nodejs.org, only when your Node is missing, older than 22 or without npm. It
  is checked against nodejs.org's SHA-256 checksums before it is unpacked, kept in
  `~/Library/Caches/ai-fact/node` on macOS and `~/.cache/ai-fact/node` on Linux (in
  `$XDG_CACHE_HOME` when that is set), and used only to build the page.

Then it builds the page, installs the `ai-fact` command with uv, runs `ai-fact setup`, and starts
ai-fact, which opens in your browser (on Linux, when no browser opens, go to the address it prints).
There the advisor next to the Main Hall finishes the setup: it installs Claude Code with Claude's
official installer and asks you to sign in to your Claude account (see [Advisor](#advisor)). Keep
the window open while ai-fact runs: Ctrl+C in it stops ai-fact. Next time, start it with
`ai-fact serve --open`.

It is safe to re-run. A re-run downloads only what is still missing and builds the page and the
command again from the folder; if ai-fact is already running, it opens the page instead of
starting a second one, and a restart of that one runs the new version.

It uses port 8787. If another app already has that port, it starts no server, opens no page and
says so: run it again on a free port, `PORT=<free port> ./install.sh`, and later start ai-fact
with `ai-fact serve --open --port <that port>`.

On other systems, by hand, with [Claude Code installed](https://code.claude.com/docs/en/setup)
and signed in (`claude auth login`):

```sh
(cd web && npm ci && npm run build)   # from a clone: builds the page into the package
uv tool install .         # puts the `ai-fact` command on your PATH
ai-fact setup             # checks for claude, makes the data dir, seeds config.json
ai-fact serve --open      # starts the server on http://localhost:8787 and opens it
```

Requirements: **Python 3.12+**, [uv](https://docs.astral.sh/uv/) (or pip), **Node 22+**
to build the page, and the **Claude Code CLI** (`claude`) for actually running
playbooks/workflows.

Your data lives in `~/.ai-fact` (or `$AI_FACT_HOME`): `config.json`, `runs/`, `logs/`
(run logs, reports, each task's board, `<slug>__<KEY>.board.jsonl`, each agent's chat,
`chats/<agent>.jsonl`, and `playbook-reads.jsonl`, one line per library playbook a workflow step
read), `playbooks/`, `index.db`, `runs.jsonl`. The code folder holds only
code, so it can live anywhere. Install from the UI writes the absolute path of the installed
`ai-fact` command into the launchd job, and your `AI_FACT_HOME` when the server runs with one.

Developing: `make setup` (`uv sync` and `npm ci`), then `uv run ai-fact ...`. For the page,
run `npm run dev` in `web/` (it rebuilds on every save) next to `uv run ai-fact serve`.
`make check` runs CI's gates: ruff, mypy and pytest with coverage for the Python package;
ESLint, the TypeScript check, Vitest, the build and the Playwright e2e for the page
(see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)). `make check-linux` runs the same checks in a
Linux container, and needs Docker.

### Checking a fresh install

Two checks run a fresh install and then its whole first run with a real Claude: the advisor
installs Claude Code, a Claude token (or, on the Mac, your one sign-in) signs it in, the setup guide
answers one turn, and the check saves the settings, makes an agent and a factory, and runs one task
to done. Each makes a few small Claude calls on your account.

- `make check-install-linux` runs `install.sh` on a fresh Ubuntu box in a container, and the first
  run in the page it opens in a real Firefox there. It needs Docker, the network and a Claude
  token: without one, its last step fails and says where the token goes.
- `make check-install-mac` runs install.sh on this Mac the way a new user would, then the first run
  in Google Chrome. It needs the network, Chrome and `make setup`, and takes about 10 minutes. With
  a Claude token no one needs to be there; without one, you sign in once, in the page Claude opens
  in your browser. It stops at once on a Mac with Claude Code in `/opt/homebrew/bin` or
  `/usr/local/bin`, since a new user's ai-fact would use that one and install nothing.

Each check fails on an error the page logs. A city poll (`/api/runs`, `/api/progress`) that got no
answer is not one: the page catches it and asks again 15 seconds later. A poll answered with a
status of 400 or more still fails the check.

The Claude token stands in for your sign-in click: Claude Code reads it from
`CLAUDE_CODE_OAUTH_TOKEN`, so the advisor finds it signed in and goes on to All set. Make it once:

1. In your own terminal, run `claude setup-token`, sign in, and copy the token it prints.
2. Save it where only you can read it: run
   `(umask 077 && mkdir -p ~/.config/ai-fact && cat >~/.config/ai-fact/test-claude-token)`, paste
   the token, press Enter, then Ctrl+D. For a file that is there already, also run
   `chmod 600 ~/.config/ai-fact/test-claude-token`.

`AI_FACT_TEST_TOKEN_FILE` names another file. The checks read the file themselves and hand the
token to the new install's environment: it is never printed, never on a command line and never in
a file that outlives the run. A wrong or expired token still counts as signed in, because Claude
refuses it only at the first real call, the setup guide's answer: there the check fails and says
to make a new one.

## Advisor

The advisor is the person standing next to the Main Hall in the city (🧭 Advisor). With the page
served by `ai-fact serve`, it opens by itself while Claude Code is missing or not signed in, and
on each visit until it has once reached All set in this browser. Click it to open it any time.
It talks in the chat box in the corner, the same box you ask an agent in.

It says what it is doing, one line per step, and does the step itself:

1. It checks whether Claude Code is installed and signed in.
2. When Claude Code is missing, it installs it with Claude's official installer
   (`curl -fsSL https://claude.ai/install.sh | bash`), on macOS and Linux; elsewhere it says to
   install it as [its setup page](https://code.claude.com/docs/en/setup) says.
3. The one step it needs you for: signing in to your Claude account. It opens Claude's sign-in
   page in your browser (`claude auth login`) and waits, up to 10 minutes, until you are signed in.
4. Then it says All set and chats.

When a step fails, it shows what went wrong, a Try again button, and the same step as a
Terminal command to copy.

The chat is a Claude Code session of its own with no tools: it cannot run a command, read a file
or click, so it tells you where to click or what to run. It knows the setup steps (the settings,
connectors, a first watcher, a first workflow task), and each question goes with a short summary of
your current setup: Claude Code's version and sign-in, counts, and names, but never a connector's
target or note, a setting's value, a login, a path or a file's contents. Start the setup guide
walks you through it one step at a time. The session id is kept in `runs/advisor-session.json`
and the chat in `logs/advisor.jsonl`, in the data dir. Clear, in the box (click it twice), deletes
both and the advisor's memory (below), so your next question begins a new session and nothing you
cleared comes back in a later prompt. If `index.db` cannot delete that memory, Clear says why and
deletes nothing. Close the box while it answers and open it again: it shows your question with
thinking…, then the answer, or the error the turn ended with (Claude Code too old, say).

Like an agent, it keeps a memory in `index.db`. Each question it answers is saved there with the
first 300 characters of the answer, before the answer shows. A new question goes with up to 8 of
those that match it, recalled as an agent's memory is (see [Agent memory](#agent-memory)). So it
remembers earlier chats even when its session is lost. When its memory cannot be read or saved, it
still answers.

On every turn it also reads this README and the architecture notes (`docs/ARCHITECTURE.md`), so
it can answer how anything in ai-fact works. It runs with Claude Code's system-prompt snapshot off:
with it on, a resumed chat is sent the docs as its first turn saw them (until the chat is compacted),
not as they are now. Claude Code 2.1.267 added that setting, with the record it turns off, so on an
older Claude Code the advisor runs without it.

## How it runs

| You build… | It generates… | Lives at |
|---|---|---|
| Playbook | `SKILL.md` + launchd plist | `~/.claude/skills/<name>/`, `~/Library/LaunchAgents/` |
| Agent | an agent file | `~/.claude/agents/<name>.md` |
| Workflow | `SKILL.md` (steps + loop + tracking rules) | `~/.claude/skills/<name>/` |

Two modes, same page:

- **Served locally** (`ai-fact serve`) — **Install** writes the files and loads the
  schedule; **Run now** runs it via `claude -p`; config saves to `~/.ai-fact/config.json`.
- **Opened as a static page / artifact** — falls back to the browser's
  localStorage and **Copy** buttons. Nothing to install.

A scheduled playbook runs headless: launchd calls `ai-fact run <name>` → the runner
→ `claude -p` restricted to that playbook's read-only tools. A workflow runs the
same way on one ticket (`ai-fact run <workflow> PROJ-1234`). Typed in a terminal, a run
prints there, and the ticket's log says it is running, so the page and a moving task do
not start that ticket a second time meanwhile.

## Tracking a task

The **ticket is the record.** The agent comments as it works, names the next
agent on a hand-off, and **stops at a gate** — billing or payments, a P1 incident,
a design change, any prod write, or anything it's unsure of — with a "needs you"
comment. It never closes the ticket unless you set a move-to. Main Hall → Tasks
mirrors status (queued → running → needs you → done) from `runs.jsonl`.

When a task waits for you, a "?" floats over whoever waits. In its building, it is
over the figure at the step where the task stopped: the agent that stopped it, or you
at your own step. In the city, it is over that agent in front of the building, or over
the building when the task waits at your step. Click the "?" or the figure to open the
task, where ▶ Continue is. The page checks for a new stop every 15 seconds.

## Agent memory

Each agent keeps its own memory in SQLite (`index.db`) and recalls it later. It
remembers **everything that flows through it** — tagged by `kind`:

- `input` / `output` — the full prompt and result of every run
- `qa` — every question you ask it in the chat box, with the answer
- `note` — one-liners an agent logs for itself mid-run

`ai-fact memory recall <agent> "<question>"` recalls it from the command line, and
`--since-days 1` is "what did you do yesterday", exact and model-free. Click an agent, in
the Factory or in its building, and the chat box opens to it with its latest work at the top.
Pick anyone else, the advisor included, from the list at the top of the box.

A question you send there asks the agent itself, the way Claude Code's `/btw` does:
a copy of its Claude Code session, as it stands when you ask, answers with no tools. The
copy is never saved, and a step the agent is running is not interrupted or waited for. An
agent with no session yet, or whose copy fails or times out, answers from its memory
instead, also with no tools and nothing saved as a session; the chat says which one answered.

Each agent keeps its own chat, in `logs/chats/<agent>.jsonl` in the data dir, and shows it again
when you click it. Each question goes with up to its last 10 messages, so a follow-up like "and the
second one?" is understood. Clear (click it twice) deletes that chat and nothing else: the agent's
memory and its Claude Code session stay.

Recall is **recency + keyword** out of the box (zero deps). For semantic ("what did we
learn about X") recall, turn on a local embedder once:

```sh
uv tool install '.[vector]'   # adds model2vec, fully local, nothing leaves the machine
```

`AI_FACT_MODEL` picks another model2vec model; installing `fastembed` instead also works
(it is better than the tiny default).

## System index

Separate from per-agent memory, there's a **system-wide index** (`__system__` scope in
the same `index.db`) of everything the playbooks pull from their sources. Playbooks add
to it as they run (`ai-fact knowledge add '<summary>' --source <src> --ref <url>`), and the
runner also mirrors each playbook's report in. Any agent — or you, via Main Hall → **Knowledge**
or `ai-fact knowledge search "<query>"` — searches the whole thing at once (semantic when the
embedder is on). This is how an agent reuses what the playbooks have indexed.

## Playbook discovery

Discovery (Main Hall → Playbooks → **▶ Discover now**, or every day once the schedule is on) reads
your Claude Code session logs and keeps each moment the agent got stuck: you pushed back, or it had
to ask. It asks Claude to group those moments by cause. A cause becomes a draft playbook, a glossary
word or a one-line rule only once its moments fall on **2 different days**, in this machine's time
zone. A cause seen on one day, however many times, waits for a later run.

A **rule** is one plain line on what to do instead, with the moment it came from. It goes to one
of two places:

- **One playbook this app made**, when the lesson is about one kind of job. Apply adds the line to
  that playbook's "Learned from runs" section. Apply refuses if the playbook changed after the rule
  was offered, is gone, or no longer carries this app's marker. Applying another rule offered with
  it does not count as a change.
- **Every task**, when the lesson can go wrong on any kind of work. Apply writes the line into
  `~/.claude/CLAUDE.md`, which Claude Code reads on every task.

A rule's line and example are offered with no invisible characters (zero-width spaces, direction
marks, tags), so the text you approve is the text written. A rule is not offered when it names a
playbook this app did not make or one that is not installed, when the same line (ignoring case and
spacing) is already waiting, or when that playbook has the line already. Its moments wait for a
later run, unless a skill already covers their cause: then they count as covered by it, as they
would with no rule. A rule with the same line as a rule in use (ignoring case and spacing too) is
not offered either: its moments count as that rule's mistake seen again (below).

In `~/.claude/CLAUDE.md` this app writes only between its two marker lines,
`<!-- ai-fact lessons: start -->` and `<!-- ai-fact lessons: end -->`: the heading
`## Lessons from your sessions (ai-fact)` and one `- ` line per rule in use. The first Apply adds
the block at the end of the file after one blank line (and first a newline, if the file does not
end with one), or makes the file if there is none. No other byte outside the markers changes. If a
marker is missing, doubled or out of order, Apply and Remove refuse and change nothing: fix the
markers by hand. A `CLAUDE.md` you made read-only (or a link to a read-only file) is refused with
a sentence saying so, and so is a link that loops back to itself: nothing is written and no backup
is made. Once these checks pass, the old file is copied to `backups/` in the data dir, with the
time in its name. The new text goes to a temp file beside it, which takes the old file's place only
once it is whole: a write that fails part way (a full disk, say) removes the temp file, leaves the
old file as it was, and says why in one sentence. A symlinked `CLAUDE.md` stays a link: the file it
points to is written, and keeps its mode. **Remove**, under Rules in use, takes a rule out. When
the last one goes, the block goes
too. So does the blank line added before it, if nothing above the block changed since the first
Apply, so a file you did not edit is as it was before the first Apply, byte for byte. Lines you
added below the block stay. If you edited above the block or moved it, that blank line stays, and
none of your lines is touched. A file this app made is deleted when nothing else is in it.

After a fix, discovery counts how often the mistake comes back. Moments that repeat the mistake an
applied rule was for (discovery names the rule, or writes its line again) count for that rule and
start no new group. Moments on 2 days that a playbook installed from discovery already covers count
for that playbook. Only moments after the rule was applied, or the playbook installed, count, and
each counts once: a run stopped part way (by Ctrl+C, say) and run again does not count the same
moments twice. Rules in use shows "seen again N× since, last
<date>" or "not seen again since", and the library shows "seen again N× since installed" or
"not seen again since installed" for a playbook from discovery. A playbook installed by an older
version of ai-fact shows no count, as nothing was counted for it.

## Playbook library

Main Hall → Playbooks opens on the **library**: every playbook in `~/.claude/skills`, whoever
wrote it. Type in the filter box and, a quarter second after the last key, the library shows the
50 that fit your words best, a word in a playbook's name counting above one in its description.
A playbook is listed when it has 2 of your words, or one word of its own name. One word typed
alone is enough.
Common words such as "the", "for" and "this" are left out, so words that are all common find
nothing. A word of 3 or more letters also finds the longer words it starts: "deplo" finds
"deploy". A 2-letter word such as PR or CI finds only itself. With the local embedder on (the
`[vector]` extra, as for memory), the library also finds playbooks by meaning and merges the two
lists. Over 50 playbooks, the list's header says how many it shows of how many: type to find the
rest. Click a playbook to read its `SKILL.md` under it. The box still filters the other lists too.

`ai-fact playbooks search <words>` prints the 10 that fit best, one per line (folder, name, the
start of its description), or one line saying no playbook fits.

A playbook's folder may be a link, as Claude Code allows. A `SKILL.md` that is itself a link out
of its folder is left out. One that cannot be read is left out too, and reading it says so in one
line.

The index is `library.db` in the data dir, apart from `index.db`, and only a cache of the skills
folder: delete it and it is built again. With the embedder on, it also keeps a vector of each
playbook's name and description, made again for every playbook when another kind of embedder
(model2vec, fastembed, sentence-transformers), or another model2vec model, takes over. It sees
a new, changed or removed
playbook within a minute, and at once when this app installs or archives one.

## Safety

- The server binds **127.0.0.1 only** and is single-user. It answers only a request
  addressed to `localhost:<port>` or `127.0.0.1:<port>`, so a page on another name that
  resolves to 127.0.0.1 is refused. It also refuses a POST whose Origin is not its own
  page's, and any request a browser marks as sent from another origin.
- Install paths are refused unless they are the slug's own files under `~/.claude/skills`,
  `~/.claude/agents` or `~/Library/LaunchAgents`.
- Subprocesses use argv lists (no shell string); ticket keys are sanitized.
- Runs are `claude --restricted --permission-mode dontAsk` with an explicit
  allow-list, so an autonomous run can't post to Slack or write prod.
- The connectors (`ai-fact connector github|mysql|postgres|temporal`) run a command only when
  their check shows it is a read, and refuse anything they are unsure of. MySQL and Postgres take
  one read statement, and the session is set read-only before it runs, a backstop for a table
  write the check missed. gh, git and temporal take only listed read commands. git also refuses
  the options (from its help) that run a helper program, write a file or print one from outside
  the repo, and gh and temporal refuse what would send their token or API key to another server.
  git runs with a repo's own commands turned off, or refuses a repo whose config names a command
  or whose files could point a read outside it (see
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#the-connectors)). That check is not airtight: a repo
  built to beat it can still make a read run a command or print a file from outside it, so point
  git only at repos you trust. A database connector cannot stop a function call such as
  `LOAD_FILE()`: give it a login that can only read.

## How a workflow actually runs

`ai-fact run <workflow> <ticket>` → the orchestrator, which runs **each step as its own
`claude -p` session** (that step's agent, persona + tools), hands the task's board down
to the next, loops the review→fix range up to the cap, and **stops at a human step or a
gate** (any step reply starting `NEEDS YOU:`). Playbooks stay single-session in
the runner.

An agent's persona goes with every turn of its session, so a persona you edit on the page
reaches its next step. When `claude --version` gives no version, a resumed turn may still read
the persona it began with.

A review loop ends when a step in it ends its reply with a line that says only LOOKS GOOD.
Case, Markdown marks and one . or ! at the end don't matter. The rest of that round is
skipped, and the task goes on at the step after the loop. LOOKS GOOD anywhere else, such as
in a quote or in "not LOOKS GOOD", does not end it. Each step in the loop is told this rule.
With no such line by the loop's last step, the task goes back to the loop's first step, up
to the cap.

The task's place is saved after every step. A task that is stopped or killed part way
through its steps starts again at the step it was on, with its loop count, and one stopped
in its meeting holds the meeting again. Once the meeting is over the place is cleared, so
a task stopped while it decides where to go next starts over at step 1. A gate saves its
own step, so continuing the task runs that step again once you have acted.

Each step's prompt also names up to 5 playbooks from the library that may fit the step, best
first, one line each (name, folder, the start of its description), never the workflow's own. A
playbook goes on the list when it shares 2 of the step's words, common words aside, or one word
of its own name. That can still list one that does not fit: on the test set, 5 of the 8 steps
that no playbook fits get a list. A step gets no list when no playbook passes that and, with the
embedder on, none is near it in meaning. A step with no text gets no list. While the library
holds a playbook other than the
workflow's own, the prompt also tells the agent to search it in its own words once it has read
the ticket, with `ai-fact playbooks search <words>`, and to read one that fits with
`ai-fact playbooks read <workflow> <KEY> <step> <slug>`. A step's agent has Bash and no Skill
tool, so these two commands are how it finds and reads a playbook. Its read command names its
own task and step, so a ticket key cannot widen it. Each such read adds a line to
`logs/playbook-reads.jsonl`.
`ai-fact playbooks read <slug>`, as you run it, records nothing. A library that fails never
stops a step.

In the Factory, a building's agents stand at it: an agent works in a building when it runs
one of its steps. Agents that run no step walk about. Drag a walking agent onto a building
to assign it there: pick the step it takes over, or add a step for it.

When a task that finishes in one building can move to another, an assembly line joins the two,
and a scooter rides it back and forth. It carries a parcel on the trip toward the building the
task moves to and rides back empty, or carries it both ways when tasks can move both ways.

Once a run's agents have done their last step, they **meet in the square** (you see
it in the workflow's building). If the workflow ends with a human step, like Merge
the PR, they meet just before it, so every workflow gets its meeting. Each says what
the run taught it, hearing the ones before it, then each answers everyone once. A
note-taker checks that against what the steps did and turns it into playbook changes:
rules added to one playbook, or a new playbook. Nothing is written until you approve a
change in Main Hall → Playbooks, and approving only adds lines. The meeting isn't kept
in the agents' sessions: only rules you approve reach them, on every later run of that
workflow.

**When a task finishes.** In a workflow's editor, "When a task finishes here, it can
move to:" lists the other workflows. Tick none and a finished task is done, as before.
Tick some and, after the team meeting, one more Claude call reads the task's board and
decides: the task is done, or it moves to one of the ticked workflows with all its output.
The next building's board then gets a note saying where the task came from and why,
followed by a copy of every post (each marked with the workflow it came from), and the
task runs there next on the same ticket. Main Hall → Tasks shows it as `moved → <name>`
and adds the new task. A ticket moves at most 10 times a day; after that it is done. It
does not move to a workflow where its task waits for you (at a person's step or a gate,
or stopped part way): the board says so, and you continue that task there first. Two
workflows whose names make the same slug (two named "workflow", say) share one install:
starting a task never lets one it can reach replace its own workflow's, a task moves to one
of the two only while that one is installed, and a task waiting for you in one does not go
on with the other's steps (run it from the page to continue it). Give them different names.

## A task's board

Each task (one workflow on one ticket) has a **board** its agents and you share,
`logs/<slug>__<KEY>.board.jsonl`. The orchestrator posts each step's reply; an agent can
post a finding or a must-fix list with `ai-fact board post <slug> <KEY> <step> "<text>"`,
only to its own task and as its own step; you post through `POST /api/board`, say "merged
as #12" after a human step. `-` as the key means no ticket: a key with no letter or digit
is read that way by the board command, the orchestrator and the server. A post you write
holds up to 4,000 characters; the board keeps every other post whole. A NUL, or text that
is not valid UTF-8, is kept as U+FFFD, so no post can break a later prompt or the page. If
the board cannot be read or written, the next step still gets the replies of the steps
before it.

Every step, the team meeting and the decision at a task's end read the same board text, of
at most 60,000 bytes, since `claude` gets a prompt as one argument and Linux caps one
argument at 128 KiB. A board that fits is shown whole. Past that, one Claude call with no
tools sums up the oldest posts. The summary is saved next to the board
(`<slug>__<KEY>.board.summary.json`) and used again until it and the newer posts no longer
fit. It never stands in for your posts, the meeting's and the decision's notes, a handoff
note, or the last line of a step's reply: those follow it as written, then the newest posts
in full. A link, ticket key, PR number or file path the summary leaves out is added at its
end. A summary too long for the room the rest of the prompt leaves is cut in its middle,
with a line saying so, and saved that way. If the rest fills the limit on its own, no
summary is made, since it could not be shown. If the call fails, the prompt gets the newest
posts that fit, as before, and the next step tries again. `ai-fact board show <slug> <KEY>`
prints the whole board.

The task's **numbers** are measured by code, never guessed by an agent: total time, time
to PR (the first PR link on the board), time waiting on you, review rounds, and time per
step. `GET /api/board` gives the times so far. When the task finishes they are saved in
`index.db`, and the team meeting reads them next to the factory's typical numbers (the
median of its last 20 finished tasks). The meeting also saves up to 5 **facts** worth
keeping (a table's size, a slow query) into the system index without waiting for approval,
and posts its outcome on the board.

## Not built yet

- **The board in the page.** `GET` and `POST /api/board` are there, but the task pop-up
  does not show the board yet.
- **Live Jira → task sync.** Tasks sync from `runs.jsonl` + `progress.jsonl`;
  it doesn't poll Jira itself.
- **Linux scheduling.** Scheduling writes a macOS launchd plist. On Linux, use
  the generated run command from Main Hall → Export & run in a cron entry.

## Layout

```
web/                          the UI, Vite + TypeScript (all generation lives here)
src/ai_fact/cli.py            the `ai-fact` command
src/ai_fact/paths.py          where every file lives (the data dir, ~/.claude, launchd)
src/ai_fact/claude.py         every `claude` command the app runs
src/ai_fact/api/              the local server (FastAPI): serve UI, persist config, install, run
src/ai_fact/services/         what each API request does, as plain functions
src/ai_fact/runner.py         runs one playbook/workflow via claude -p, logs to runs.jsonl
src/ai_fact/examples/seed.json  starter config: 6 playbooks, 5 agents, 5 workflows
src/ai_fact/static/           the built page (from web/, gitignored, shipped in the wheel)
tests/                        pytest: unit/, integration/, and the fake claude
.github/workflows/ci.yml      CI: the Makefile's gates, plus pytest on the lowest allowed versions
```

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
