# Agent board: design

Approved in chat on 2026-12-31. The plan is `docs/plans/2026-12-31-agent-board.md`.

## Why

- Agents on one task see only the first 400 characters of each earlier reply. Each step is told to end
  with a one-line summary, so a long reply loses exactly the part meant for the next agent (for example,
  a reviewer's must-fix list on its way to the dev).
- What a person does at a human step (merging the PR) never reaches the next agent.
- The team meeting hears only the last 300 characters of each step.
- Nothing measures how long a factory takes, so nobody can see whether it gets faster or slower.

## Goals

1. One board per task (one factory, one ticket). Agents post with one command, the orchestrator posts
   each step's reply, and the person posts from the factory view.
2. Every agent step's prompt carries the board. It replaces the 400-character handoff.
3. Numbers per task, measured by code and saved in the database: total time, time to PR, time waiting
   on a person, review rounds, and time per step.
4. The team meeting reads the board and the numbers, next to the factory's typical numbers. It still
   proposes playbook changes that wait for a person. It also picks facts worth keeping (a table's
   size, a slow query), which go into the shared knowledge store without approval.
5. The task pop-up in the factory view shows the board, the numbers and a box to post.

## Non-goals

- Searching old boards across tickets. The facts in the knowledge store carry what is worth reusing.
- Live chat between agents. Steps still run one at a time.
- Claude Code agent teams or the AgentHub board. Agent teams do not start teammates in `-p` mode, and
  AgentHub is built for agents racing each other in separate copies of the code.
- Letting agents open PRs. No agent tool can today (the GitHub connector is read-only and the agents
  run restricted). Time to PR fills in whenever a PR link shows up on the board.
- Cost or tokens per task.

## Anti-goals

- A number an agent guessed. Every number comes from times the code wrote down.
- An agent posting as another agent, or onto another task's board.
- The board or the numbers breaking a run. A failure there is printed and the run goes on.
- Board text rendered as HTML in the page. Agent replies quote tickets and PRs.

## Approaches

- **A file per task, next to its run log.** Picked. Smallest change, same life as the log, and a person
  can open it.
- A table in the memory database. Adds search by meaning across old boards. More code, and not a file.
- Claude Code agent teams or the AgentHub board. Do not fit, for the reasons under Non-goals.

## Decisions

**Board file.** `<data dir>/logs/<slug>__<KEY>.board.jsonl`, or `<slug>.board.jsonl` with no ticket:
the run log's name with `.board.jsonl`. One JSON object per line: `at` (ISO time), `who`, `step`
(number or null), `kind`, `text`. Kinds: `step` (the orchestrator posts the step's reply), `post` (an
agent's own post), `person` (from the factory view), `meeting` (the meeting's outcome). Kept forever,
like the log. A later run on the same ticket keeps adding to it.

**Posting.** `ai-fact board post <slug> <KEY or -> <step> <text...>`. The poster's name comes from the
run spec's step. Each agent step gets one extra allow rule, for its own task and step number only:
`Bash(ai-fact board post <slug> <KEY> <n> *)`. Names in the rule are cleaned like the log name, so a
ticket key cannot widen it.

**Limits.** A post is at most 4,000 characters. A step's reply keeps its end, where the summary is;
other posts keep their start. A prompt carries the newest 60,000 characters of the board, cut at a
post, with a first line saying how many earlier posts were cut.

**Prompts.** A step's prompt shows the board where "Context handed to you so far" was, one post per
line as `[who] text` (step replies), `[who posted] text`, `[person] text` and `[meeting] text`. It also
gives the agent its exact post command. The meeting keeps the step record it has today and adds the
board's own posts (everything except step replies) and the numbers.

**Numbers.** Measured from `runs/progress.jsonl`, which the orchestrator already writes (each step's
start, needs-you and done lines), and from the board. A task's life starts after the last finished
run (`who` = done, `status` = done) of the same factory and ticket.
- `total_s`: from the life's first line to its last.
- `waiting_s`: every gap after a needs-you line, added up (a person's turn, however long).
- `step_<n>_s`: every gap after a `running` line of step n, added up over loop rounds.
- `time_to_pr_s`: from the life's start to the first board post in the life holding a GitHub PR link
  (`https://github.com/<owner>/<repo>/pull/<n>`). Missing, not 0, when there is none.
- `review_rounds`: the loop rounds the orchestrator counted.

They are saved when a task finishes (status done), in the same database as agent memory, table
`task_stats` (`slug`, `key`, `started`, `name`, `value`, `at`), one row per number, once per life.
The meeting also gets each number's median over the factory's last 20 finished tasks.

**Facts.** The note-taker's answer gains `facts`: up to 5 of `{text, space, topic}`. Each is saved
into the knowledge store as an `index` entry of the shared scope, with `source` = meeting and `ref` =
`<slug> <KEY>`, without approval. A fact already stored word for word is skipped. The meeting then
posts its outcome on the board: the numbers, the facts saved, and how many playbook changes wait.

**API.** `GET /api/board?slug=&key=` gives `{slug, key, posts, numbers, typical}`, with numbers
measured up to now. `POST /api/board {slug, key, text}` adds a person's post. It gets the same-origin
check every POST gets. Names are cleaned like every other endpoint. An empty post or one over 4,000
characters is a 400.

**Page.** In the task pop-up (Tasks, then a task), under the live log: a Board section with each post
(time, who, step) as plain text, the task's numbers on one line, a text box and a Post button. It
refreshes with the log while the task runs. Built in TypeScript as part of the page split.

## Left to the builder

- The exact wording of the prompt lines, as long as the agent gets its exact post command.
- How board.py and taskstats.py organize their helpers.
