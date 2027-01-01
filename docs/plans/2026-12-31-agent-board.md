# Agent board Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give each task a board that its agents and the person share, measure each task's numbers, and let the team meeting turn both into playbook changes and saved facts.

**Architecture:** A JSON-lines file per task next to its run log (`board.py`), numbers measured from `progress.jsonl` plus the board (`taskstats.py`, table `task_stats` in the index database), wired into the orchestrator's steps and meeting, the note-taker, two API routes and the task pop-up.

**Tech Stack:** Python 3.12, Typer, FastAPI, SQLite (stdlib `sqlite3`), pytest; the page in TypeScript (Vite, Vitest, Playwright) after the page split.

**Spec:** `docs/specs/2026-12-31-agent-board-design.md`

## Global Constraints

- Builds on branch `restructure`. Never run `git stash`, `checkout`, `reset`, `switch` or `commit`; `git add` your files and the lead commits.
- No new dependencies. Stdlib `sqlite3`, `fcntl`, `statistics`, `re`, `json` only.
- Every test runs in the `sandbox` fixture (tmp HOME, tmp `AI_FACT_HOME`, fake claude). No network, no real claude.
- Type hints on every function. Comments at most 4 lines and say why. Gates: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest`.
- Board file: `paths.logs_dir() / "<slug>__<KEY>.board.jsonl"`, or `"<slug>.board.jsonl"` with no key. Same name cleaning as `paths.log_file`.
- Post cap `4000` characters (kind `step` keeps the end, other kinds keep the start). Prompt cap `60000` characters.
- Allow rule exactly `Bash(ai-fact board post <slug> <KEY or -> <n> *)`.
- PR link pattern `https://github\.com/[\w.-]+/[\w.-]+/pull/\d+`.
- Facts: at most `5` per meeting, each cut to `500` characters. Typical = median of the factory's last `20` finished tasks.
- A board or numbers failure never stops a run: catch, print one line, go on.

## Review Focus

1. A person posts while an agent posts: both lines arrive whole, none mixed. Test in Task 1.
2. A torn or hand-edited line in a board file: skipped; the run, the prompt and the API keep working. Tests in Tasks 1 and 6.
3. Odd names (`../x`, a key like `PROJ-1 *) Bash(rm`, no key): the file stays in the logs dir and the allow rule holds only cleaned names. Test in Task 1.
4. Board text holding HTML from a ticket: stored as sent, shown as plain text in the page. Test in Task 7.
5. A task resumed days after a human step, and a second task on the same ticket after a finished one: the wait is counted, and the second task's numbers start fresh. Tests in Task 3.

---

### Task 1: The board file and the `ai-fact board` command

**Files:**
- Modify: `src/ai_fact/paths.py` (add `board_file`; share the name cleaning with `log_file`)
- Create: `src/ai_fact/board.py`
- Modify: `src/ai_fact/cli.py` (add the `board` pass-through command, like `memory`)
- Test: `tests/unit/test_board.py`, `tests/unit/test_paths.py`, `tests/unit/test_cli.py`

**Interfaces:**
- Produces: `paths.board_file(slug: str, key: str = "") -> Path`
- Produces: `board.POST_MAX = 4000`, `board.PROMPT_MAX = 60000`
- Produces: `board.post(slug: str, key: str, who: str, text: str, *, step: int | None = None, kind: str = "post") -> dict[str, Any]` appends `{"at", "who", "step", "kind", "text"}` under an `fcntl.flock`; raises `ValueError("nothing to post")` on blank text.
- Produces: `board.read(slug: str, key: str = "") -> list[dict[str, Any]]`, oldest first, skipping any line that is not a JSON object with a string `text`.
- Produces: `board.render(posts: Sequence[Mapping[str, Any]], limit: int = PROMPT_MAX) -> str`
- Produces: `board.post_command(slug: str, key: str, step: int) -> str` and `board.allow_rule(slug: str, key: str, step: int) -> str`
- Produces: `board.main(argv: list[str]) -> None`

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_board.py`:

```python
def test_a_post_is_one_json_line_with_time_who_step_kind_and_text() -> None:
    board.post("w", "PROJ-8", "dev", "found it", step=2)
    (p,) = board.read("w", "PROJ-8")
    assert (p["who"], p["step"], p["kind"], p["text"]) == ("dev", 2, "post", "found it")
    assert paths.board_file("w", "PROJ-8") == paths.logs_dir() / "w__PROJ-8.board.jsonl"
    assert paths.board_file("w") == paths.logs_dir() / "w.board.jsonl"

def test_a_step_reply_over_the_cap_keeps_its_end_and_a_post_keeps_its_start() -> None:
    board.post("w", "PROJ-8", "dev", "a" * 5000 + " so: fixed it", step=1, kind="step")
    board.post("w", "PROJ-8", "dev", "b" * 5000 + " tail")
    step, own = board.read("w", "PROJ-8")
    assert step["text"].endswith(" so: fixed it") and len(step["text"]) == 4000
    assert own["text"].startswith("b") and len(own["text"]) == 4000

def test_two_writers_at_once_never_mix_lines() -> None:  # Review Focus 1
    # two threads, 200 posts each, of 3000 characters -> read() returns 400 whole posts
    ...

def test_a_torn_or_foreign_line_is_skipped() -> None:  # Review Focus 2
    # board file holds: a valid post, '{"text": ', '[1, 2]', '{"text": 5}', a valid post -> read() returns the 2 valid ones

def test_odd_names_stay_in_the_logs_dir_and_out_of_the_allow_rule() -> None:  # Review Focus 3
    assert paths.board_file("../x", "PROJ-1 *) Bash(rm").parent == paths.logs_dir()
    assert board.allow_rule("../x", "PROJ-1 *) Bash(rm", 3) == "Bash(ai-fact board post x PROJ-1Bashrm 3 *)"
    assert board.post_command("w", "", 1) == "ai-fact board post w - 1"

def test_render_shows_each_kind_and_keeps_the_newest_within_the_limit() -> None:
    # kinds step/post/person/meeting render as "[dev] a", "[dev posted] b", "[person] c", "[meeting] d", one per line
    # with posts of 100 a's, b's and c's and a limit that holds the note and two lines: the result starts
    # "(1 earlier posts cut; the whole board is in the factory view)" and keeps the newest posts that fit; render([]) == ""
    # (the limit counts every character shown, names, indents and the note too: texts alone let a prompt reach 70,981)
```

And in the same file, the command:

```python
def test_the_command_posts_as_the_run_specs_step_and_shows_the_board(sandbox, capsys) -> None:
    sandbox.spec("w", {"steps": [{"who": "a1", "name": "dev", "do": "fix"}]})
    board.main(["post", "w", "PROJ-8", "1", "found", "it"])
    assert capsys.readouterr().out == "posted to the board of w PROJ-8\n"
    assert board.read("w", "PROJ-8")[0] | {"at": ""} == {"at": "", "who": "dev", "step": 1, "kind": "post", "text": "found it"}
    board.main(["show", "w", "PROJ-8"])
    assert capsys.readouterr().out == "[dev posted] found it\n"

def test_the_command_refuses_a_bad_step_or_blank_text_with_exit_2() -> None:
    # ["post", "w", "PROJ-8", "one", "x"] -> exit 2, stderr "step must be a number"
    # ["post", "w", "PROJ-8", "1", " "] -> exit 2, stderr "nothing to post"
    # ["post", "w", "-", "9", "x"] with no such step -> posts as who "step 9", no key
```

In `tests/unit/test_cli.py`: `ai-fact board post w PROJ-8 1 -- x` reaches `board.main` with `["post", "w", "PROJ-8", "1", "--", "x"]` (same pass-through as `memory`).

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run pytest tests/unit/test_board.py tests/unit/test_cli.py -q`
Expected: FAIL, `ai_fact.board` does not exist.

- [ ] **Step 3: Implement** `paths.board_file` (reuse the `log_file` name cleaning in one helper), `board.py` per the Interfaces block (`show` prints `render(read(...), limit=10**9)` or `(the board is empty)`; no args prints the module docstring like `memory.main`), and the `board` command in `cli.py` with `cls=RawArgs, context_settings=PASS_THROUGH`.

- [ ] **Step 4: Run them to make sure they pass**

Run: `uv run pytest tests/unit/test_board.py tests/unit/test_cli.py tests/unit/test_paths.py -q`
Expected: PASS

- [ ] **Step 5: Stage**

```bash
git add src/ai_fact/paths.py src/ai_fact/board.py src/ai_fact/cli.py tests/unit/test_board.py tests/unit/test_cli.py tests/unit/test_paths.py
```

---

### Task 2: Steps hand over the board and may post to it

**Files:**
- Modify: `src/ai_fact/orchestrator.py` (`run_step`, the step loop in `main`)
- Test: `tests/integration/test_board_run.py` (new), `tests/unit/test_orchestrator.py` (its two "Context handed to you so far" asserts must still pass unchanged)

**Interfaces:**
- Consumes: Task 1's `board.post`, `board.read`, `board.render`, `board.post_command`
- Produces: `run_step(step: Step, key: str, context: str, rules: Sequence[str] = (), post: str = "") -> str`. When `post` is set, the step's tools get `f"Bash({post} *)"` and the prompt, after the `Your step:` line, gets: `To tell the next agents something (a finding, a must-fix list, a PR link), post it to the task's board: {post} "<text>"`.

- [ ] **Step 1: Write the failing tests** in `tests/integration/test_board_run.py`, using the in-process `ask` fake pattern of `tests/integration/test_team_meeting.py` (it records each `step` and `prompt`):
  - `test_the_next_step_sees_the_end_of_a_long_reply`: the dev answers `"x" * 500 + " so: fixed it"`; the reviewer's prompt contains `" so: fixed it"` (the old 400-character handoff cut it).
  - `test_each_steps_reply_is_on_the_board_with_its_step_number`: after a 2-step run on PROJ-8, `board.read("w", "PROJ-8")` holds kinds `["step", "step"]` with steps `[1, 2]`.
  - `test_an_agent_may_post_only_to_its_own_tasks_board_as_its_own_step`: step 1's tools end with exactly `"Bash(ai-fact board post w PROJ-8 1 *)"`, step 2's with `"... 2 *)"`, and no other `ai-fact board` rule appears.
  - `test_the_prompt_gives_the_exact_post_command`: step 2's prompt contains `ai-fact board post w PROJ-8 2 "<text>"`.
  - `test_a_person_post_before_a_rerun_reaches_the_next_agent`: a run stops at a human step; `board.post("w", "PROJ-8", "person", "merged as #12", kind="person")`; the re-run's next agent prompt contains `[person] merged as #12`.
  - `test_a_board_that_cannot_be_written_does_not_stop_the_run`: `board.post` raises `OSError`; the run still finishes with status done.

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run pytest tests/integration/test_board_run.py -q`
Expected: FAIL (the prompt still carries `[:400]`, no board file).

- [ ] **Step 3: Implement.** In `main`, for each agent step: `context = board.render(board.read(slug, key))`, `post = board.post_command(slug, key, n)`, call `run_step(step, key, context, rules, post=post)`, then post the reply with `kind="step"` inside `contextlib.suppress(Exception)` (print one line on failure). Delete the `[:400]` handoff. Keep the `outs` dict: the loop's LOOKS GOOD check reads it.

- [ ] **Step 4: Run the new and the old orchestrator tests**

Run: `uv run pytest tests/integration/test_board_run.py tests/unit/test_orchestrator.py tests/integration/test_team_meeting.py -q`
Expected: PASS

- [ ] **Step 5: Stage** `src/ai_fact/orchestrator.py tests/integration/test_board_run.py`

---

### Task 3: Measure a task's numbers

**Files:**
- Create: `src/ai_fact/taskstats.py`
- Test: `tests/unit/test_taskstats.py`

**Interfaces:**
- Consumes: Task 1's `board.read`
- Produces: `taskstats.PR_LINK: re.Pattern[str]`
- Produces: `taskstats.life(slug: str, key: str) -> list[dict[str, Any]]`: this task's `progress.jsonl` lines after its last finished run (`who` = "done" and `status` = "done"), excluding that line.
- Produces: `taskstats.measure(slug: str, key: str, rounds: int = 0, until: str | None = None) -> dict[str, float]` with keys `total_s`, `waiting_s`, `review_rounds`, `step_<n>_s` for each step with a `running` line, and `time_to_pr_s` only when a PR link was posted in the life. `until` closes the last open gap (the meeting passes now). `{}` when the life is empty.
- Produces: `taskstats.save(slug: str, key: str, numbers: Mapping[str, float], started: str) -> bool` (False when this `slug`, `key`, `started` was saved before).
- Produces: `taskstats.typical(slug: str, n: int = 20) -> dict[str, float]` (median per name over the last n saved lives).
- Produces: `taskstats.describe(numbers: Mapping[str, float], typical: Mapping[str, float] | None = None) -> str`

- [ ] **Step 1: Write the failing tests** with progress lines written by the test at fixed times (the `at` values are the test's own):
  - `test_total_time_runs_from_the_lifes_first_line_to_its_last`: lines at 10:00 and 12:05 → `total_s == 7500`.
  - `test_waiting_on_a_person_adds_every_gap_after_a_needs_you_line`: needs-you at 10:00, next line two days later at 10:00 → `waiting_s == 172800` (Review Focus 5).
  - `test_time_per_step_adds_every_round_of_a_loop`: step 4 runs twice, 10 and 20 minutes → `step_4_s == 1800`; `waiting` and `meeting` lines start no step time.
  - `test_time_to_pr_is_the_first_pr_link_on_the_board_and_missing_without_one`: a post holding `https://github.com/o/r/pull/12` 70 minutes after the start → `time_to_pr_s == 4200`; a board with only `https://github.com/o/r/issues/3` → no `time_to_pr_s` key.
  - `test_a_new_task_on_the_same_ticket_starts_fresh`: a finished life (done/done line), then new lines → `total_s` covers only the new lines, and a PR link from the old life does not count (Review Focus 5).
  - `test_save_keeps_one_set_per_life_and_typical_is_the_median_of_the_last_20`: 25 saves with `total_s` 1..25 → `typical("w")["total_s"] == 15.5`; saving the same `started` again returns False.
  - `test_describe_reads_plainly`: `describe({"total_s": 7500, "time_to_pr_s": 4200, "waiting_s": 30, "review_rounds": 2, "step_3_s": 600}, {"total_s": 3600})` contains the lines `- total time: 2h 05m (typical 1h 00m)`, `- time to PR: 1h 10m`, `- waiting on a person: 30s`, `- review rounds: 2`, `- step 3: 10m`. `describe({})` is `(not measured)`.

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run pytest tests/unit/test_taskstats.py -q`
Expected: FAIL, no module.

- [ ] **Step 3: Implement** `taskstats.py`. Table: `CREATE TABLE IF NOT EXISTS task_stats(id INTEGER PRIMARY KEY, slug TEXT, key TEXT, started TEXT, name TEXT, value REAL, at TEXT)` plus an index on `(slug, name, at)`, in `paths.db_file()`, with the `PRAGMA busy_timeout=3000` that `memory` uses. Durations: under 60 s `"<s>s"`, under an hour `"<m>m"`, else `"<h>h <mm>m"`. Mark the whole-file read with a `ponytail:` comment naming its ceiling (it reads all of `progress.jsonl`; index by task if the file grows past a few MB).

- [ ] **Step 4: Run them to make sure they pass**

Run: `uv run pytest tests/unit/test_taskstats.py -q`
Expected: PASS

- [ ] **Step 5: Stage** `src/ai_fact/taskstats.py tests/unit/test_taskstats.py`

---

### Task 4: A finished task saves its numbers; the meeting hears the board and the numbers

**Files:**
- Modify: `src/ai_fact/orchestrator.py` (`MEETING`, `meeting`, `hold_meeting`, the end of `main`)
- Test: `tests/integration/test_board_run.py`

**Interfaces:**
- Consumes: Task 3's `measure`, `save`, `typical`, `describe`, `life`; Task 1's `board.read`, `board.render`
- Produces: `meeting(steps, slug, key, hist, rounds: int = 0) -> None` and `hold_meeting(steps, slug, key, hist, rounds: int = 0) -> None`. Both callers in `main` pass `rounds`.

- [ ] **Step 1: Write the failing tests:**
  - `test_the_meeting_hears_the_boards_own_posts_and_the_numbers`: a person post `check the replica first` and a step reply with a PR link → the first meeting prompt contains `[person] check the replica first` and `- time to PR:`, and does not repeat the step reply under the board (step replies stay in the step record only).
  - `test_the_meeting_asks_for_facts_worth_keeping`: the first meeting prompt asks for up to 2 facts worth keeping, and where in the run each came from.
  - `test_a_finished_task_saves_its_numbers_once`: after a full run, `task_stats` holds one row per measured number for PROJ-8; running `taskstats.save` again with the same `started` adds nothing.
  - `test_a_task_stopped_at_a_human_step_saves_nothing_until_it_finishes`: no rows after the first run; rows after the re-run finishes, and `waiting_s` covers the gap.
  - The existing `test_each_steps_summary_reaches_the_agents_and_the_note_taker` still passes.

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run pytest tests/integration/test_board_run.py -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement.** `MEETING` gains `What the team posted on the board:\n{board}\n\nThis task's numbers:\n{numbers}\n\n` and the facts ask. `{board}` = `board.render` of the posts whose kind is not `step`, or `(nothing posted)`. `{numbers}` = `taskstats.describe(taskstats.measure(slug, key, rounds, until=now()), taskstats.typical(slug))`. At the end of `main`, after the done progress line and only when status is done: measure, then `save` with `started` = the life's first `at`, inside `contextlib.suppress(Exception)`.

- [ ] **Step 4: Run them to make sure they pass**

Run: `uv run pytest tests/integration/test_board_run.py tests/integration/test_team_meeting.py tests/unit/test_orchestrator.py -q`
Expected: PASS

- [ ] **Step 5: Stage** `src/ai_fact/orchestrator.py tests/integration/test_board_run.py`

---

### Task 5: The meeting saves facts worth keeping and posts its outcome

**Files:**
- Modify: `src/ai_fact/playbooks.py` (`CHANGES`, new `meeting_notes`, `save_facts`, `meeting_changes` becomes a wrapper)
- Modify: `src/ai_fact/orchestrator.py` (call `meeting_notes`, post the outcome)
- Modify: `tests/fakes/fake_claude.py` (`NOTE_TAKER` gains one fact)
- Test: `tests/integration/test_board_run.py`, `tests/integration/test_team_meeting.py`

**Interfaces:**
- Consumes: `knowledge.SCOPE`, `memory.remember`, `memory.recall`; Task 1's `board.post`; Task 3's `describe`
- Produces: `playbooks.FACTS_MAX = 5`
- Produces: `playbooks.meeting_notes(wf: str, key: str, said: Sequence[Sequence[str]], run: str = "", board_text: str = "", numbers: str = "") -> tuple[list[dict[str, Any]], list[str]]`: one note-taker call; returns the proposal rows and the fact texts saved.
- Produces: `playbooks.meeting_changes(wf, key, said, run="") -> list[dict[str, Any]]` = `meeting_notes(...)[0]` (callers and tests keep working).
- Produces: `playbooks.save_facts(facts: Sequence[Mapping[str, Any]], wf: str, key: str) -> list[str]`
- `CHANGES` gains an optional `facts` array of `{text, space, topic}` (only `text` required), so an answer without facts still validates.

- [ ] **Step 1: Write the failing tests:**
  - `test_the_meetings_facts_go_into_the_knowledge_store_without_approval`: note-taker answer with `facts: [{"text": "the orders table has 75M rows", "space": "database", "topic": "orders"}]` → `memory.recall(knowledge.SCOPE, "orders table", kinds=["index"])` returns it with meta `space` database, `topic` orders, `source` meeting, `ref` `w PROJ-7`; no proposal row was made for it.
  - `test_a_fact_stored_word_for_word_is_not_saved_again`: the same meeting twice → one entry.
  - `test_at_most_five_facts_each_cut_to_500_characters`: 7 facts, one of 900 characters, one blank → 5 saved, none longer than 500, the blank one dropped; a blank space or topic files as `unfiled` / `general`.
  - `test_an_answer_without_facts_still_offers_its_playbook_changes`: the old `FOUR_CHANGES` answer → the same rows as before, no facts.
  - `test_the_meeting_posts_its_outcome_on_the_board`: after a meeting, the last board post has kind `meeting`, who `meeting`, and lists the numbers, `Facts saved:` with the fact, and `Playbook changes waiting for your OK: 1`.

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run pytest tests/integration/test_board_run.py tests/integration/test_team_meeting.py -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement.** The note-taker prompt gains the board text, the numbers and: `Also list up to 5 facts worth keeping for later tasks: things this run measured or found (a table's size, a slow query, why a step took long). Only facts the step record or the board shows. Give each a space (like database, ci, service) and a topic.` `save_facts` cleans text to printable characters, cuts at 500, slugs space and topic (empty → `unfiled` / `general`), skips a text that `memory.recall` already returns word for word, and stops at 5. The orchestrator calls `meeting_notes`, then posts the outcome with `board.post(slug, key, "meeting", text, kind="meeting")` inside `contextlib.suppress(Exception)`. A meeting where everyone said nothing new still posts its numbers.

- [ ] **Step 4: Run the whole suite**

Run: `uv run pytest -q`
Expected: PASS

- [ ] **Step 5: Stage** `src/ai_fact/playbooks.py src/ai_fact/orchestrator.py tests/fakes/fake_claude.py tests/integration/test_board_run.py tests/integration/test_team_meeting.py`

---

### Task 6: `GET /api/board` and `POST /api/board`

**Files:**
- Create: `src/ai_fact/services/board.py`, `src/ai_fact/api/routes/board.py`
- Modify: `src/ai_fact/api/schemas.py` (`BoardPost`, `TaskBoard`, `BoardPosted`), `src/ai_fact/api/app.py` (include the router; the docstring's endpoint count becomes 17, counted by path as the endpoint test counts them: 19 method and path pairs)
- Modify: `docs/ARCHITECTURE.md`, `README.md` (the board, the numbers, the facts; the board file in the data-dir list)
- Test: `tests/integration/test_api_board.py`

**Interfaces:**
- Consumes: Task 1's `board.read`, `board.post`; Task 3's `measure`, `typical`; `services.names.clean_slug`, `clean_key`
- Produces: `services.board.read_board(slug: str, key: str) -> dict[str, Any]` → `{"slug", "key", "posts", "numbers", "typical"}` (numbers measured up to now).
- Produces: `services.board.post_board(slug: str | None, key: str | None, text: Any) -> dict[str, Any]` → `{"ok": True, "post": {...}}`; raises `ValueError("nothing to post")` or `ValueError("a post is at most 4000 characters")`, which the routing turns into a 400.

- [ ] **Step 1: Write the failing tests**, with the `api` TestClient fixture the other `test_api_*.py` files use:
  - `test_the_board_comes_back_oldest_first_with_live_numbers`
  - `test_a_person_posts_from_the_page`: `POST /api/board {"slug": "w", "key": "PROJ-8", "text": "merged"}` from the page's origin → 200 `{"ok": true, ...}`; the file's last line has kind `person`, who `person`.
  - `test_a_blank_or_too_long_post_is_a_400_and_nothing_is_written`: `{"error": "nothing to post"}`, `{"error": "a post is at most 4000 characters"}`.
  - `test_a_post_from_another_origin_is_a_403_and_nothing_is_written`
  - `test_odd_names_are_cleaned_like_every_other_endpoint`: slug `../W`, key `PROJ-8/..` → writes `logs/w__PROJ-8.board.jsonl`.
  - `test_a_ticket_with_no_board_is_an_empty_list` and `test_a_torn_line_does_not_break_the_board` (Review Focus 2).

- [ ] **Step 2: Run them to make sure they fail**

Run: `uv run pytest tests/integration/test_api_board.py -q`
Expected: FAIL, 404.

- [ ] **Step 3: Implement** the service, the route (`router = APIRouter(route_class=CompatRoute, tags=["board"])`, a GET with `slug` and `key` query parameters, a POST with an `Any` body like `start_run`), the schemas, and the docs.

- [ ] **Step 4: Run all gates**

Run: `uv run ruff check && uv run ruff format --check && uv run mypy src && uv run pytest -q`
Expected: all pass.

- [ ] **Step 5: Stage** the files above.

---

### Task 7: The board in the task pop-up (after the page split lands)

**Files:**
- Create: `web/src/board.ts`
- Modify: the split module that holds `openTask` (one call to `mountBoard` under the live log)
- Test: `web/test/board.test.ts` (Vitest), `web/e2e/board.spec.ts` (Playwright)

**Interfaces:**
- Consumes: Task 6's API
- Produces: `type TaskBoard = { slug: string; key: string; posts: BoardPost[]; numbers: Record<string, number>; typical: Record<string, number> }`
- Produces: `renderBoard(el: HTMLElement, data: TaskBoard): void`, `postToBoard(slug: string, key: string, text: string): Promise<string | null>` (null on success, else the server's error text), `mountBoard(el: HTMLElement, slug: string, key: string, live: boolean): () => void` (returns a stop function; refreshes every 2 s while `live`).

- [ ] **Step 1: Write the failing tests:**
  - Vitest `renders a post as text, never as HTML`: a post `<img src=x onerror=alert(1)>` creates no `img` element and its text shows as typed (Review Focus 4).
  - Vitest `an empty board says so`: `Nothing on the board yet.`
  - Vitest `shows the numbers on one line`: `time to PR 1h 10m · waiting on you 30s · review rounds 2`, durations formatted like `taskstats.describe`.
  - Vitest `postToBoard returns the server's error`: a 400 `{"error": "nothing to post"}` → `"nothing to post"`.
  - Playwright `a person posts from the task pop-up`: open Tasks, open a task whose board has one post → it shows; type `merged as #12`, click Post → it appears last.

- [ ] **Step 2: Run them to make sure they fail**

Run: `npm test -- board && npx playwright test board`
Expected: FAIL.

- [ ] **Step 3: Implement** `board.ts` (each post: `HH:MM · who · step n`, then the text with `textContent` and `white-space: pre-wrap`; a textarea and a Post button; Post disabled while sending) and call `mountBoard` from `openTask` under the live log, stopping it when the pop-up closes.

- [ ] **Step 4: Run the page gates**

Run: `npm run lint && npm run typecheck && npm test && npm run build && npx playwright test`
Expected: all pass.

- [ ] **Step 5: Stage** the files above.
