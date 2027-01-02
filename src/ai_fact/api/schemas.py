"""Pydantic models for every request and response body of the HTTP API.

A response carries exactly the keys the old server sent: routes drop the fields a service left unset, and a
record another module writes to its JSON files (a proposal, a progress line) keeps every key it carries.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel


class Record(BaseModel):
    """A record another module writes: the fields below, and any others it carries."""

    model_config = ConfigDict(extra="allow")


# ---------- shared ----------


class Error(BaseModel):
    """A refusal or a failure: the server's own (400, 403, 404, 500, 501), or a 200 the page shows as an error."""

    error: str


class Ok(BaseModel):
    ok: Literal[True]


class Refused(BaseModel):
    """A request the server understood and turned down; the page shows the error."""

    ok: Literal[False]
    error: str


class ChatLine(BaseModel):
    """One message of a chat in the chat box: the advisor's, in logs/advisor.jsonl, or an agent's, in logs/chats/."""

    who: str = Field(description="you, or who answered: advisor, or the agent's name")
    text: str
    at: str


# ---------- state ----------


class State(RootModel[Any]):
    """The page's whole saved state: stored and returned exactly as the page sent it."""


# ---------- install ----------


class Installed(BaseModel):
    ok: Literal[True]
    slug: str
    written: list[str]
    schedule: str | None = Field(default=None, description="only when a launchd plist was written")


# ---------- runs ----------


class RunStarted(BaseModel):
    ok: Literal[True]
    started: str
    key: str


class RunHistory(RootModel[list[Any]]):
    """Every line of runs.jsonl that is JSON, as written: the runner's {slug, key, status, at, kind} records (a
    watcher's with the session it saved) and whatever an agent appended (a workflow's skill asks it for {ticket,
    workflow, status, pr, at})."""


class RunLog(BaseModel):
    slug: str
    log: str
    running: bool | None = Field(description="null when the log has no run marker to tell by")


class ProgressBoard(RootModel[dict[str, dict[str, Any]]]):
    """Keyed by "<slug>::<key>": the latest line reported for that ticket, as written ({slug, key, step, who,
    status, at} from `ai-fact progress`; the orchestrator's add from and rounds, a team meeting's by and said).
    The step may be a number or text."""


# ---------- a task's board ----------


class BoardPost(Record):
    """One post as its board line holds it: board.post writes {at, who, step, kind, text}. Only a text is sure:
    a hand-edited line keeps whatever else it holds, so one odd line never breaks the board."""

    text: str


class TaskBoard(BaseModel):
    slug: str
    key: str
    posts: list[BoardPost] = Field(description="oldest first")
    numbers: dict[str, float] = Field(description="taskstats.measure up to now: seconds, and review_rounds")
    typical: dict[str, float] = Field(description="each number's median over the factory's last 20 finished tasks")


class BoardPosted(BaseModel):
    ok: Literal[True]
    post: BoardPost


# ---------- playbooks ----------


class DraftRow(BaseModel):
    slug: str
    stuck: str
    seen: int
    sessions: int
    status: str
    passed: int = Field(alias="pass")
    total: int
    patched: bool | None
    created: str
    uses: int
    days: int | None = Field(None, description="how many days its moments were seen on (none on older drafts)")
    again: int | None = Field(
        None, description="an installed one: how often its mistake was seen again since it was installed"
    )


class Term(Record):
    id: str | None = None
    term: str | None = None
    means: str | None = None
    status: str | None = None


class Proposal(Record):
    id: str
    action: str
    targets: list[str]
    status: str
    reason: str | None = None


class Rule(Record):
    """A one-line rule discovery offered, for every task or for one playbook this app made."""

    id: str | None = None
    rule: str | None = None
    where: str | None = None
    status: str | None = None


class LastJobs(BaseModel):
    discover: dict[str, Any] | None
    prune: dict[str, Any] | None


class Skill(BaseModel):
    slug: str
    name: str
    description: str


class PlaybooksOverview(BaseModel):
    drafts: list[DraftRow]
    installed: list[DraftRow]
    terms: list[Term]
    glossary: list[Term]
    rules: list[Rule]
    rules_in_use: list[Rule]
    proposals: list[Proposal]
    last: LastJobs
    schedule: dict[str, Literal["on", "written", "off"]]
    skills: list[Skill]
    running: bool


class PlaybookView(BaseModel):
    slug: str
    skill: str
    meta: dict[str, Any]
    moments: list[dict[str, Any]]


class Library(BaseModel):
    total: int = Field(description="how many playbooks the library holds: one per SKILL.md in the skills folder")
    items: list[Skill] = Field(
        description="the best matches first, by words and, with an embedder, by meaning; a blank q gives the first by "
        "name, and a q of only common words (the, for, this) gives none"
    )


class LibraryText(BaseModel):
    slug: str
    text: str = Field(description="its SKILL.md as the file holds it")


# ---------- memory ----------


class Memory(BaseModel):
    score: float | None
    at: str
    text: str
    kind: str | None
    meta: dict[str, Any]


class Recall(BaseModel):
    mode: str
    agent: str
    results: list[Memory]


class Topic(BaseModel):
    count: int
    latest: str


class Space(Topic):
    topics: dict[str, Topic]


class KnowledgeTree(BaseModel):
    scope: str
    spaces: dict[str, Space]


class ReasonAnswer(BaseModel):
    agent: str
    answer: str
    used: int
    mode: Literal["session", "memory"] = Field(
        description="what answered: a copy of the agent's session, or its memory"
    )


class AgentChat(BaseModel):
    agent: str
    history: list[ChatLine] = Field(description="its chat's last 50 messages, oldest first")
    asking: str | None = Field(description="the question it is answering now, not yet in history; null when none")


# ---------- this machine ----------


class Limits(BaseModel):
    cores: int
    memGB: int | None
    maxAgents: int


class Meter(BaseModel):
    label: str
    used: int
    resets: str


class Usage(Record):
    """The last /usage reading, as usage.json keeps it: no meters until a read succeeds."""

    meters: list[Meter] = Field(default_factory=list)
    checked: float | None = None
    tried: float | None = None


# ---------- the advisor ----------


class FailedTurn(BaseModel):
    q: str = Field(description="its question")
    error: str = Field(description="what the turn answered: the error its POST got")


class AdvisorStatus(BaseModel):
    canInstall: bool = Field(description="this is macOS or Linux, the systems the advisor installs Claude Code on")
    installed: bool = Field(description="`claude --version` ran")
    version: str | None = Field(description="the version it printed, e.g. 2.1.358; null when it did not run")
    loggedIn: bool = Field(description="the loggedIn field of `claude auth status --json`, and nothing else of it")
    installing: bool = Field(description="Claude Code's installer is running")
    signingIn: bool = Field(description="`claude auth login` is running")
    history: list[ChatLine] = Field(description="the chat's last 50 messages, oldest first")
    asking: str | None = Field(description="the question a turn is answering now, not yet in history; null when none")
    failed: FailedTurn | None = Field(
        description="the last turn, when it failed: its question and the error its request got; null when not"
    )


class AdvisorChat(BaseModel):
    """The chat alone, with no claude run: what the page polls while a turn runs."""

    history: list[ChatLine] = Field(description="the chat's last 50 messages, oldest first")
    asking: str | None = Field(description="the question a turn is answering now, not yet in history; null when none")
    failed: FailedTurn | None = Field(
        description="the last turn, when it failed: its question and the error its request got; null when not"
    )


class AdvisorInstall(BaseModel):
    ok: bool
    log: str = Field(description="the installer's last lines, or why nothing ran")
    status: AdvisorStatus = Field(description="the status after it")


class AdvisorLogin(BaseModel):
    started: bool = Field(description="false when already signed in: nothing ran")


class AdvisorAnswer(BaseModel):
    answer: str
