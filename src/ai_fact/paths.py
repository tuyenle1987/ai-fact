"""Where everything lives: the data dir, its files, Claude Code's folders, and the package's own files.

The data dir is $AI_FACT_HOME, else ~/.ai-fact. The code folder holds only code: nothing writes there.
Every function reads the environment when called, so tests can point HOME and AI_FACT_HOME at a tmp dir.
"""

import os
import re
import shutil
import sys
from pathlib import Path

HOME_ENV = "AI_FACT_HOME"  # the data dir
CLAUDE_ENV = "AI_FACT_CLAUDE"  # the claude binary
MODEL_ENV = "AI_FACT_MODEL"  # the embedder model
DB_ENV = "AI_FACT_DB"  # the memory database
CONTEXT_ENV = "AI_FACT_CONTEXT"  # the UI's "Run it on" text, from the server to the runner

DEFAULT_MODEL = "minishlab/potion-base-8M"
PACKAGE = Path(__file__).resolve().parent


def exists(f: Path) -> bool:
    """Whether f is there; False when that cannot be told. On Python 3.12 exists() raises instead of answering for
    a name longer than a file name holds, which a long name's slug may be, or in a folder it may not enter."""
    try:
        return f.exists()
    except OSError:
        return False


# ---------- the data dir ----------


def data_dir() -> Path:
    v = os.environ.get(HOME_ENV)
    return Path(v).expanduser().absolute() if v else Path.home() / ".ai-fact"


def config_file() -> Path:
    return data_dir() / "config.json"


def runs_dir() -> Path:
    return data_dir() / "runs"


def run_spec(slug: str) -> Path:
    """The run-spec Install writes: what the runner replays into a claude command."""
    return runs_dir() / f"{slug}.json"


def run_state(slug: str, key: str) -> Path:
    """A workflow run's resume cursor: where a re-run starts, after a person's step, at a gate's step, or where a
    killed run or meeting stopped."""
    return runs_dir() / f"{slug}__{key or 'nokey'}.state.json"


def start_lock() -> Path:
    """Held while services.runs.starting starts a run, in whichever process that is."""
    return runs_dir() / "start.lock"


def progress_file() -> Path:
    return runs_dir() / "progress.jsonl"


def sessions_file() -> Path:
    """Agent name -> its persistent claude session id, shared by every task."""
    return runs_dir() / "agent-sessions.json"


def advisor_session_file() -> Path:
    """The advisor's one claude session id. Its own file: an agent may be named advisor."""
    return runs_dir() / "advisor-session.json"


def advisor_context() -> Path:
    """What the advisor's claude appends to its system prompt on every turn: its guide and ai-fact's own docs."""
    return runs_dir() / "advisor-context.md"


def locks_dir() -> Path:
    return runs_dir() / "locks"


def runs_log() -> Path:
    return data_dir() / "runs.jsonl"


def logs_dir() -> Path:
    return data_dir() / "logs"


def clean_key(key: str) -> str:
    """A ticket key cut to letters, digits and dashes. One with no letter or digit is no ticket, which the board
    command and the run log's marker write as '-': the orchestrator and the server read a key this way too."""
    k = re.sub(r"[^A-Za-z0-9-]", "", key)
    return k if re.search(r"[A-Za-z0-9]", k) else ""


def clean_names(slug: str, key: str = "") -> tuple[str, str]:
    """A task's slug and ticket key (clean_key) cut to what a file name may hold: neither leaves the logs dir, and
    an allow rule built from them (board.allow_rule) holds nothing else. A slug that cleans to nothing is "item", as
    on the page, so no field of the board command is empty and the shell never shifts the rest."""
    return re.sub(r"[^A-Za-z0-9_-]", "", slug) or "item", clean_key(key)


def log_file(slug: str, key: str = "") -> Path:
    """logs/<slug>.log, or logs/<slug>__<KEY>.log for a ticket, so tickets running at once never share a log."""
    s, k = clean_names(slug, key)
    return logs_dir() / (f"{s}__{k}.log" if k else f"{s}.log")


def board_file(slug: str, key: str = "") -> Path:
    """A task's board (board.py): its run log's name with .board.jsonl."""
    return log_file(slug, key).with_suffix(".board.jsonl")


def advisor_log() -> Path:
    """The advisor chat: one {who, text, at} line per message."""
    return logs_dir() / "advisor.jsonl"


def playbook_reads() -> Path:
    """Each library playbook a workflow step read: one {at, factory, key, step, who, playbook} line per read."""
    return logs_dir() / "playbook-reads.jsonl"


def chat_log(slug: str) -> Path:
    """An agent's chat in the page's chat box, as advisor_log keeps the advisor's. Its own folder: an agent may be
    named advisor."""
    return logs_dir() / "chats" / f"{slug}.jsonl"


def report_file(slug: str, stamp: str) -> Path:
    """One run's report: logs/<slug>-<stamp>.md."""
    return logs_dir() / f"{slug}-{stamp}.md"


def bin_dir() -> Path:
    """The one `ai-fact` claude's agents find first on PATH (see claude.env)."""
    return data_dir() / "bin"


def playbooks_dir() -> Path:
    """State of the playbook automation: moments, drafts, proposals, terms, rules."""
    return data_dir() / "playbooks"


def backups_dir() -> Path:
    """A copy of ~/.claude/CLAUDE.md from before each time this app wrote it."""
    return data_dir() / "backups"


def db_file() -> Path:
    v = os.environ.get(DB_ENV)
    return Path(v).expanduser() if v else data_dir() / "index.db"


def library_db() -> Path:
    """The playbook library's index of the skills folder (library.py), apart from the memory store."""
    return data_dir() / "library.db"


def embed_model() -> str:
    return os.environ.get(MODEL_ENV) or DEFAULT_MODEL


# ---------- Claude Code's folders, from HOME at call time ----------


def claude_dir() -> Path:
    return Path.home() / ".claude"


def skills_dir() -> Path:
    return claude_dir() / "skills"


def claude_md() -> Path:
    """What Claude Code reads on every task. This app writes only its own block there, two marker lines and what is
    between them, and the blank line it puts before the block (playbooks.write_lessons)."""
    return claude_dir() / "CLAUDE.md"


def agents_dir() -> Path:
    return claude_dir() / "agents"


def projects_dir() -> Path:
    """Claude Code's session logs, which discovery reads."""
    return claude_dir() / "projects"


def launch_agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def claude_bin() -> str:
    """$AI_FACT_CLAUDE, else claude on PATH. launchd's login shell may not have the installer's
    folder on PATH, so the usual install locations are tried before giving up."""
    v = os.environ.get(CLAUDE_ENV)
    if v:
        return v
    found = shutil.which("claude")
    if found:
        return found
    for c in (Path.home() / ".local/bin/claude", Path("/opt/homebrew/bin/claude"), Path("/usr/local/bin/claude")):
        if c.exists():
            return str(c)
    return "claude"


# ---------- the package's own files (read-only) ----------


def seed_file() -> Path:
    """The ONE copy of the starter examples."""
    return PACKAGE / "examples" / "seed.json"


def advisor_guide() -> Path:
    """What the advisor is told to do, appended to its system prompt on every turn."""
    return PACKAGE / "advisor.md"


def own_docs() -> list[Path]:
    """ai-fact's README and architecture notes, which the advisor reads: the copies the wheel ships in ai_fact/docs/
    (pyproject.toml's force-include), else the source tree's, which an editable install reads."""
    found = []
    for doc in ("README.md", "docs/ARCHITECTURE.md"):
        shipped = PACKAGE / "docs" / Path(doc).name
        found.append(shipped if shipped.exists() else PACKAGE.parents[1] / doc)
    return found


def static_dir() -> Path:
    """The built page (web/ -> static/), shipped in the wheel."""
    return PACKAGE / "static"


def index_html() -> Path:
    """The built page the server serves at /."""
    return static_dir() / "index.html"


def ai_fact_command() -> list[str]:
    """How to run this ai-fact: its installed executable, else this Python with -m.
    The folder of the running Python comes first, so a venv's ai-fact wins over another one on PATH."""
    search = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])
    exe = shutil.which("ai-fact", path=search)
    return [os.path.abspath(exe)] if exe else [sys.executable, "-m", "ai_fact"]
