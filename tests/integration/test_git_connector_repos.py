"""The git connector in front of real repos whose own config names a command for a read to run, or whose files point
a read outside the repo: the command never runs, no outside line is printed, and reads of a normal repo, a
superproject and a submodule keep working. Each repo is built in tmp_path with git's plumbing. A planted command
leaves a marker, and GIT_TRACE lists every git and every process git starts."""

import hashlib
import os
import shutil
import struct
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from ai_fact.connectors import github
from tests.conftest import Sandbox, script
from tests.integration.helpers import AI_FACT, ai_fact


@dataclass
class Read:
    code: object
    out: str
    err: str
    ran: set[str]  # the markers planted commands left
    started: list[str]  # each process git started, from GIT_TRACE
    trace: str  # all of GIT_TRACE: each git writes to it, so it is empty when no git ran


@dataclass
class Lab:
    root: Path
    marks: Path
    trace: Path
    capfd: pytest.CaptureFixture[str]

    def git(self, repo: Path, *args: str, stdin: str | None = None, index: Path | None = None) -> str:
        env = {**os.environ, **({"GIT_INDEX_FILE": str(index)} if index else {})}
        r = subprocess.run(["git", *args], cwd=repo, env=env, input=stdin, capture_output=True, text=True, check=True)
        return r.stdout.strip()

    def repo(self, name: str, config: str = "") -> Path:
        repo = self.root / name
        repo.mkdir(parents=True)
        self.git(repo, "init", "-q")
        with open(repo / ".git" / "config", "a") as f:
            f.write(config)
        return repo

    def commit(
        self, repo: Path, files: dict[str, str], parents: Sequence[str] = (), links: dict[str, str] | None = None
    ) -> str:
        """A commit of these files (and gitlinks), made with plumbing: nothing runs a filter or a hook."""
        index = repo / ".git" / "lab-index"
        index.unlink(missing_ok=True)
        for path, text in files.items():
            oid = self.git(repo, "hash-object", "-w", "--stdin", stdin=text)
            self.git(repo, "update-index", "--add", "--cacheinfo", f"100644,{oid},{path}", index=index)
        for path, oid in (links or {}).items():
            self.git(repo, "update-index", "--add", "--cacheinfo", f"160000,{oid},{path}", index=index)
        tree = self.git(repo, "write-tree", index=index)
        return self.git(repo, "commit-tree", tree, "-m", "c", *(x for p in parents for x in ("-p", p)))

    def land(self, repo: Path, oid: str, worktree: dict[str, str]) -> None:
        """HEAD's branch at oid, the index from it, and these files written by hand (no checkout)."""
        self.git(repo, "update-ref", "HEAD", oid)
        self.git(repo, "read-tree", "HEAD")
        for path, text in worktree.items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(text)

    def read(self, *args: str) -> Read:
        """`ai-fact connector github git <args>`, as an agent runs it."""
        for m in self.marks.iterdir():
            m.unlink()
        self.trace.write_text("")
        self.capfd.readouterr()
        with pytest.raises(SystemExit) as e:
            github.main(["git", *args])
        out, err = self.capfd.readouterr()
        trace = self.trace.read_text()
        started = [x.split("run_command: ", 1)[1] for x in trace.splitlines() if "run_command: " in x]
        return Read(e.value.code, out, err, {m.name for m in self.marks.iterdir()}, started, trace)

    def ungated(self, *args: str) -> str:
        """The command the connector runs for `git <args>`, with its pins, but no gate: its output and errors."""
        for m in self.marks.iterdir():
            m.unlink()
        r = subprocess.run(github.git_argv(args), capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
        return r.stdout + r.stderr


@pytest.fixture
def lab(sandbox: Sandbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> Lab:
    """Repos under tmp_path/repos with a global config of the user's own, and `planted <marker>` and gpg on PATH."""
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)
    root, marks = tmp_path / "repos", tmp_path / "marks"
    root.mkdir()
    marks.mkdir()
    script(sandbox.bin / "planted", f'touch "{marks}/$1"\ncat')  # as a filter: passes the file through
    script(sandbox.bin / "gpg", f'touch "{marks}/gpg"\nexit 1')  # gpg.program is pinned to gpg on PATH
    user = tmp_path / "gitconfig"  # the user's own config: a filter set up here is theirs
    user.write_text('[user]\n\tname = t\n\temail = t\n[filter "lfs"]\n\tclean = planted global-lfs\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(user))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.setenv("GIT_TRACE", str(tmp_path / "trace"))
    return Lab(root, marks, tmp_path / "trace", capfd)


def stat_dirty(lab: Lab, name: str, config: str, attrs: str) -> Path:
    """A repo whose a.txt has new contents in the worktree, so a read compares it through its filter."""
    repo = lab.repo(name, config)
    lab.land(
        repo, lab.commit(repo, {".gitattributes": attrs, "a.txt": "one\n"}), {".gitattributes": attrs, "a.txt": "two\n"}
    )
    return repo


@pytest.mark.parametrize(
    "config",
    [
        pytest.param('[filter "x"]\n\tclean = planted filter\n', id="a clean filter"),
        pytest.param('[filter "x"]\n\tprocess = planted filter\n', id="a long-running filter"),
    ],
)
@pytest.mark.parametrize(
    "read", [["status"], ["diff"], ["diff", "--stat"], ["blame", "a.txt"], ["ls-files", "-m"], ["log", "-p"]]
)
def test_a_repo_whose_own_config_names_a_filter_is_refused_before_git_runs(
    lab: Lab, config: str, read: list[str]
) -> None:
    repo = stat_dirty(lab, "r", config, "*.txt filter=x\n")
    key = "clean" if "clean" in config else "process"
    r = lab.read("-C", str(repo), *read)
    assert r.code == f"refused: this repo's own config sets filter.x.{key}, a command git would run on a read"
    assert (r.out, r.ran, r.started) == ("", set(), [])


def test_a_filter_in_a_file_the_repos_config_includes_counts_as_the_repos_own(lab: Lab, tmp_path: Path) -> None:
    (tmp_path / "extra.cfg").write_text('[filter "x"]\n\tclean = planted filter\n')
    repo = stat_dirty(lab, "r", f"[include]\n\tpath = {tmp_path / 'extra.cfg'}\n", "*.txt filter=x\n")
    r = lab.read("-C", str(repo), "diff")
    assert r.code == "refused: this repo's own config sets filter.x.clean, a command git would run on a read"
    assert (r.ran, r.started) == (set(), [])


def merge_repo(lab: Lab, config: str) -> Path:
    """HEAD is a merge whose parents changed the same line of f.m, which the repo hands to its merge driver m."""
    repo = lab.repo("m", config)
    attrs = {".gitattributes": "*.m merge=m\n"}
    base = lab.commit(repo, {**attrs, "f.m": "a\nb\n"})
    ours, theirs = (lab.commit(repo, {**attrs, "f.m": f"{x}\nb\n"}, (base,)) for x in "AB")
    lab.land(repo, lab.commit(repo, {**attrs, "f.m": "AB\nb\n"}, (ours, theirs)), {**attrs, "f.m": "AB\nb\n"})
    return repo


@pytest.mark.parametrize(
    ("config", "read"),
    [
        ("", ["show", "--remerge-diff", "HEAD"]),
        ("", ["log", "-1", "--diff-merges=remerge"]),
        ("", ["log", "-1", "--diff-merges=r"]),
        ("", ["log", "-1", "-p", "--diff-merges", "r"]),
        ("[log]\n\tdiffMerges = remerge\n", ["log", "-1", "-m", "-p"]),
        ("[log]\n\tdiffMerges = remerge\n", ["show", "-m", "HEAD"]),
    ],
)
def test_a_repo_whose_own_config_names_a_merge_driver_is_refused_before_a_merge_is_redone(
    lab: Lab, config: str, read: list[str]
) -> None:
    repo = merge_repo(lab, f'[merge "m"]\n\tdriver = planted merge\n{config}')
    r = lab.read("-C", str(repo), *read)
    assert r.code == "refused: this repo's own config sets merge.m.driver, a command git would run on a read"
    assert (r.ran, r.started) == (set(), [])


@pytest.mark.parametrize(
    "read", [["grep", "-e", "TOPSECRET"], ["diff"], ["ls-files", "--others"], ["status", "--short"], ["blame", "s.txt"]]
)
def test_a_repo_whose_core_worktree_points_elsewhere_is_refused_before_git_reads_there(
    lab: Lab, tmp_path: Path, read: list[str]
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "s.txt").write_text("TOPSECRET\n")
    (outside / "other.txt").write_text("x\n")
    repo = lab.repo("w", f"[core]\n\tworktree = {outside}\n")
    lab.land(repo, lab.commit(repo, {"s.txt": "x\n"}), {})
    r = lab.read("-C", str(repo), *read)
    assert r.code == "refused: this repo's own config sets core.worktree, which points git at files outside the repo"
    assert "TOPSECRET" not in r.out + r.err
    assert "other.txt" not in r.out


def superproject(lab: Lab, sub_config: str, super_config: str) -> Path:
    """HEAD moves sub from its first commit to its second; sub has a third on top, a new a.txt in its worktree, and
    these commands in its own config."""
    repo = lab.repo("super", super_config)
    sub = repo / "sub"
    sub.mkdir()
    lab.git(sub, "init", "-q")
    with open(sub / ".git" / "config", "a") as f:
        f.write(sub_config)
    attrs = {".gitattributes": "*.txt filter=x diff=t\n"}
    first = lab.commit(sub, {**attrs, "a.txt": "one\n"})
    second = lab.commit(sub, {**attrs, "a.txt": "two\n"}, (first,))
    lab.land(sub, lab.commit(sub, {**attrs, "a.txt": "three\n"}, (second,)), {**attrs, "a.txt": "four\n"})
    modules = {".gitmodules": '[submodule "sub"]\n\tpath = sub\n\turl = ./sub\n'}
    old = lab.commit(repo, modules, links={"sub": first})
    lab.land(repo, lab.commit(repo, modules, (old,), links={"sub": second}), modules)
    return repo


SUPER_ASKS = (  # the superproject's own config asks for each way into the submodule
    "[diff]\n\tsubmodule = diff\n\tignoreSubmodules = none\n[status]\n\tsubmoduleSummary = true\n"
    '[submodule "sub"]\n\tignore = none\n'
)
SUBMODULE_COMMANDS = (  # none of it is the superproject's config, which the gate reads
    "[diff]\n\texternal = planted sub-external-diff\n"
    '[diff "t"]\n\ttextconv = planted sub-textconv\n'
    '[filter "x"]\n\tclean = planted sub-filter\n'
    "[log]\n\tshowSignature = true\n"
)


@pytest.mark.parametrize(
    "read",
    [["status"], ["status", "--porcelain=v2"], ["diff"], ["diff", "HEAD"], ["log", "-p", "-1"], ["show", "HEAD"]],
)
def test_git_runs_no_git_inside_a_submodule_whose_own_config_the_gate_never_read(lab: Lab, read: list[str]) -> None:
    """The dirty check, an inline submodule diff and the status summary each run git inside the submodule."""
    repo = superproject(lab, SUBMODULE_COMMANDS, SUPER_ASKS)
    r = lab.read("-C", str(repo), *read)
    assert (r.code, r.ran, r.started, r.err) == (0, set(), [], "")


def test_the_same_reads_without_the_connector_do_run_git_and_its_commands_inside_the_submodule(lab: Lab) -> None:
    """The control: plain git enters the submodule three ways and runs what its config names, as the test above
    would see."""
    repo = superproject(lab, SUBMODULE_COMMANDS, SUPER_ASKS)
    lab.trace.write_text("")
    for read in (["status"], ["diff"], ["log", "-p", "-1"]):
        subprocess.run(["git", "-C", str(repo), *read], capture_output=True, stdin=subprocess.DEVNULL, check=False)
    started = [x for x in lab.trace.read_text().splitlines() if "run_command: " in x]
    assert any("git status --porcelain=2" in x for x in started)  # the dirty check
    assert any("git diff --submodule=diff" in x for x in started)  # the inline diff
    assert any("git submodule summary" in x for x in started)  # the status summary
    assert {"sub-filter", "sub-external-diff"} <= {m.name for m in lab.marks.iterdir()}


@pytest.mark.parametrize(
    "read",
    [
        ["diff", "--submodule=diff"],
        ["status", "--no-ignore-submodules"],
        ["log", "-p", "--submodule"],  # log, which reads the submodule's repo in-process
        ["show", "--submodule=log"],
        ["grep", "--recurse-submodules", "-e", "x"],
        ["ls-files", "--recurse-submodules"],
    ],
)
def test_an_option_that_would_let_git_into_the_submodule_is_refused(lab: Lab, read: list[str]) -> None:
    repo = superproject(lab, SUBMODULE_COMMANDS, "")
    r = lab.read("-C", str(repo), *read)
    assert str(r.code).startswith("refused: read-only connector")
    assert (r.ran, r.started) == (set(), [])


def signed_repo(lab: Lab, config: str) -> Path:
    repo = lab.repo("g", config)
    tree = lab.git(repo, "rev-parse", lab.commit(repo, {"a.txt": "one\n"}) + "^{tree}")
    signature = "-----BEGIN PGP SIGNATURE-----\n \n iQ==\n -----END PGP SIGNATURE-----"
    body = f"tree {tree}\nauthor t <t@e> 0 +0000\ncommitter t <t@e> 0 +0000\ngpgsig {signature}\n\nsigned\n"
    lab.land(repo, lab.git(repo, "hash-object", "-t", "commit", "-w", "--stdin", stdin=body), {"a.txt": "one\n"})
    return repo


def test_a_repo_that_asks_log_to_check_signatures_gets_no_gpg(lab: Lab) -> None:
    r = lab.read("-C", str(signed_repo(lab, "[log]\n\tshowSignature = true\n")), "log", "-1")
    assert (r.code, r.ran, r.started) == (0, set(), [])
    assert "signed" in r.out


@pytest.mark.parametrize(
    ("config", "read", "key"),
    [
        ("[pretty]\n\tsig = format:%h %G?\n", ["log", "-1", "--format=sig"], "pretty.sig"),
        ("[format]\n\tpretty = format:%h %G?\n", ["log", "-1"], "format.pretty"),
    ],
)
def test_a_repo_whose_own_log_format_checks_signatures_is_refused(
    lab: Lab, config: str, read: list[str], key: str
) -> None:
    r = lab.read("-C", str(signed_repo(lab, config)), *read)
    assert r.code == f"refused: this repo's own config sets {key}, a command git would run on a read"
    assert r.ran == set()


def test_a_normal_repo_keeps_working_and_the_users_own_filter_still_runs(lab: Lab) -> None:
    repo = lab.repo("n")
    attrs = {".gitattributes": "*.bin filter=lfs\n"}
    first = lab.commit(repo, {**attrs, "a.txt": "one\n", "b.bin": "bin\n"})
    second = lab.commit(repo, {**attrs, "a.txt": "two\n", "b.bin": "bin\n"}, (first,))
    lab.land(repo, second, {**attrs, "a.txt": "three\n", "b.bin": "bin, changed\n"})
    status = lab.read("-C", str(repo), "status", "--short")
    assert (status.code, status.out, status.ran) == (0, " M a.txt\n M b.bin\n", {"global-lfs"})
    assert lab.read("-C", str(repo), "log", "--format=%s").out == "c\nc\n"
    assert lab.read("-C", str(repo), "grep", "-e", "three").out == "a.txt:three\n"
    assert lab.read("-C", str(repo), "show", "HEAD:a.txt").out == "two\n"
    assert "+three" in lab.read("-C", str(repo), "diff", "a.txt").out


def test_a_submodule_reads_in_its_own_checkout_though_its_git_dir_sets_core_worktree(lab: Lab) -> None:
    repo = superproject(lab, "", "")
    lab.git(repo, "submodule", "absorbgitdirs")  # sub's git dir moves to .git/modules/sub, naming sub as its worktree
    assert lab.git(repo / "sub", "config", "core.worktree")
    r = lab.read("-C", str(repo / "sub"), "status", "--short")
    assert (r.code, r.out) == (0, " M a.txt\n")
    assert lab.read("-C", str(repo / "sub"), "log", "--format=%s").out == "c\nc\nc\n"


def test_a_dir_git_cannot_change_to_is_refused_before_any_git_runs(lab: Lab, tmp_path: Path) -> None:
    r = lab.read("-C", str(tmp_path / "missing"), "log")
    assert r.code == "refused: git could not change to a -C dir"
    assert (r.out, r.trace) == ("", "")


# ---------- reads that print a file from outside the repo, or run a command the gate cannot pin ----------

SECRET = "machine example.invalid login me password TOPSECRET/1\nTOPSECRET-2\nTOPSECRET-3\n"  # as a netrc is


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A file outside every repo, as a token file on the machine would be."""
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret.txt").write_text(SECRET)
    return tmp_path / "outside" / "secret.txt"


def one_commit(lab: Lab, name: str = "r", config: str = "") -> Path:
    repo = lab.repo(name, config)
    lab.land(repo, lab.commit(repo, {"a.txt": "one\n"}), {"a.txt": "one\n"})
    return repo


HELP_VIEWER = '[help]\n\tformat = man\n[man]\n\tviewer = v\n[man "v"]\n\tcmd = planted help\n'


@pytest.mark.parametrize("verb", ["grep", "ls-files", "rev-parse", "shortlog", "describe", "cat-file"])
def test_help_is_refused_since_git_help_runs_the_man_viewer_the_repos_own_config_names(lab: Lab, verb: str) -> None:
    repo = one_commit(lab, config=HELP_VIEWER)
    lab.ungated("-C", str(repo), verb, "--help")  # the control: <verb> --help, right after the verb, is git help <verb>
    assert {m.name for m in lab.marks.iterdir()} == {"help"}
    r = lab.read("-C", str(repo), verb, "--help")
    assert str(r.code).startswith("refused: read-only connector")
    assert (r.ran, r.trace) == (set(), "")


ALTERNATE_REFS = "[core]\n\talternateRefsCommand = planted altrefs\n"


def borrower(lab: Lab, config: str) -> Path:
    """A repo that reads its objects from another repo's object dir, as clone --reference sets up."""
    source = one_commit(lab, "source")
    repo = lab.repo("borrower", config)
    (repo / ".git" / "objects" / "info" / "alternates").write_text(f"{source}/.git/objects\n")
    lab.land(repo, lab.git(source, "rev-parse", "HEAD"), {"a.txt": "one\n"})
    return repo


@pytest.mark.parametrize(
    "read",
    [
        ["log", "--alternate-refs", "--oneline"],
        ["shortlog", "-s", "--alternate-refs", "HEAD"],
        ["show", "-s", "--alternate-refs"],
        ["blame", "--alternate-refs", "a.txt"],
    ],
)
def test_alternate_refs_is_refused_since_it_runs_the_repos_alternate_refs_command(lab: Lab, read: list[str]) -> None:
    repo = borrower(lab, ALTERNATE_REFS)
    lab.ungated("-C", str(repo), *read)  # the control
    assert {m.name for m in lab.marks.iterdir()} == {"altrefs"}
    r = lab.read("-C", str(repo), *read)
    assert str(r.code).startswith("refused: read-only connector")
    assert (r.ran, r.trace) == (set(), "")


def test_a_repo_whose_own_config_names_an_alternate_refs_command_is_refused(lab: Lab) -> None:
    r = lab.read("-C", str(borrower(lab, ALTERNATE_REFS)), "log", "--oneline")
    assert r.code == "refused: this repo's own config sets core.alternaterefscommand, a command git would run on a read"
    assert r.ran == set()


def test_a_repo_whose_own_config_names_a_hook_command_is_refused(lab: Lab) -> None:
    """git diff refreshes a stale index and writes it, which runs post-index-change; core.hooksPath does not reach a
    hook named in config."""
    repo = one_commit(lab, config='[hook "h"]\n\tcommand = planted hook\n\tevent = post-index-change\n')
    os.utime(repo / "a.txt", (1, 1))  # the index now holds a stale stat of a.txt
    lab.ungated("-C", str(repo), "diff")  # the control
    assert {m.name for m in lab.marks.iterdir()} == {"hook"}
    os.utime(repo / "a.txt", (1, 1))
    r = lab.read("-C", str(repo), "diff")
    assert r.code == "refused: this repo's own config sets hook.h.command, a command git would run on a read"
    assert r.ran == set()


def test_a_repo_whose_own_config_names_an_attributes_file_is_refused(lab: Lab, outside: Path) -> None:
    """git prints an attribute name there it cannot parse: here the token of a netrc."""
    repo = one_commit(lab, config=f"[core]\n\tattributesFile = {outside}\n")
    (repo / "a.txt").write_text("two\n")
    assert "TOPSECRET/1 is not a valid attribute name" in lab.ungated("-C", str(repo), "diff")  # the control
    r = lab.read("-C", str(repo), "diff")
    assert r.code == (
        "refused: this repo's own config sets core.attributesfile, which can point git at a file outside the repo"
    )
    assert "TOPSECRET" not in r.out + r.err


def test_a_repo_whose_own_config_names_a_mailmap_file_is_refused(lab: Lab, outside: Path) -> None:
    """git log prints the name on a line there whose email a commit uses, as a crafted commit can."""
    outside.write_text(f"{SECRET}TOPSECRET Name <t>\n")  # the email the lab's commits use
    repo = one_commit(lab, config=f"[mailmap]\n\tfile = {outside}\n")
    assert "Author: TOPSECRET Name" in lab.ungated("-C", str(repo), "log", "-1")  # the control
    r = lab.read("-C", str(repo), "log", "-1")
    assert r.code == "refused: this repo's own config sets mailmap.file, which can point git at a file outside the repo"
    assert "TOPSECRET" not in r.out + r.err


def include_last(repo: Path, path: str) -> None:
    """Appended once the repo is built: the lab's own git, whose stdin is the test's, would read it too."""
    with open(repo / ".git" / "config", "a") as f:
        f.write(f"[include]\n\tpath = {path}\n")


FD_PAYLOADS = {  # each is refused in the repo's own config; an include of an fd the looks could not read hid it
    "a filter": ('[filter "x"]\n\tclean = planted fd\n', ["status"]),
    "a merge driver": ('[merge "m"]\n\tdriver = planted fd\n', ["show", "--remerge-diff", "HEAD"]),
    "a signature format": ("[format]\n\tpretty = format:%h %G?\n", ["log", "-1"]),
    "an attributes file": ("[core]\n\tattributesFile = {outside}\n", ["diff"]),
    "a mailmap file": ("[mailmap]\n\tfile = {outside}\n", ["log", "-1"]),
}


def payload_repo(lab: Lab, payload: str) -> Path:
    """A repo where the payload's read runs what it names, or prints from the file it names."""
    if payload == "a filter":
        return stat_dirty(lab, "r", "", "*.txt filter=x\n")
    if payload == "a merge driver":
        return merge_repo(lab, "")
    if payload == "a signature format":
        return signed_repo(lab, "")
    repo = one_commit(lab)
    (repo / "a.txt").write_text("two\n")
    return repo


def marks(lab: Lab) -> set[str]:
    return {m.name for m in lab.marks.iterdir()}


@pytest.mark.parametrize("include", ["/dev/stdin", "/dev/fd/0"])
@pytest.mark.parametrize("payload", list(FD_PAYLOADS))
def test_a_config_that_includes_the_callers_stdin_finds_nothing_there(
    lab: Lab, outside: Path, tmp_path: Path, include: str, payload: str
) -> None:
    """The gate's looks read /dev/null there and listed nothing: so does the read, whatever the caller pipes in."""
    outside.write_text(f"{SECRET}TOPSECRET Name <t>\n")  # an attributes file, and a mailmap
    text, read = FD_PAYLOADS[payload]
    (tmp_path / "payload.cfg").write_text(text.format(outside=outside))
    repo = payload_repo(lab, payload)
    include_last(repo, include)
    with open(tmp_path / "payload.cfg") as f:
        r = ai_fact("connector", "github", "git", "-C", str(repo), *read, stdin=f)
    assert (r.returncode, marks(lab)) == (0, set())
    assert "TOPSECRET" not in r.stdout + r.stderr


def test_a_tracked_file_piped_from_one_read_is_no_config_for_the_next(lab: Lab) -> None:
    """Only allowed reads: the first prints a file of the repo that would be refused as its config, into the next."""
    repo, attrs = lab.repo("r"), {".gitattributes": "*.txt filter=x\n"}
    payload = {"payload.cfg": FD_PAYLOADS["a filter"][0]}
    lab.land(repo, lab.commit(repo, {**attrs, **payload, "a.txt": "one\n"}), {**attrs, **payload, "a.txt": "two\n"})
    include_last(repo, "/dev/stdin")
    read = '"$0" connector github git -C "$1"'
    shell = f"{read} show HEAD:payload.cfg </dev/null | {read} status --short"
    argv = ["sh", "-c", shell, AI_FACT, str(repo)]
    r = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120, check=False)
    assert (r.returncode, r.stdout, marks(lab)) == (0, " M a.txt\n", set())


@pytest.mark.parametrize("fd", [3, 4, 5, 6])
def test_a_config_that_includes_another_fd_the_caller_holds_finds_nothing_there(
    lab: Lab, tmp_path: Path, fd: int
) -> None:
    """`3< payload.cfg` on the command line: the read holds no fd of the caller's past stderr, so git takes
    /dev/fd/<n> as the looks did: a file git itself opened, or an fd it does not hold, which it skips or refuses.
    Which of these each <n> is depends on the system and on GIT_TRACE, hence the range."""
    (tmp_path / "payload.cfg").write_text(FD_PAYLOADS["a filter"][0])
    repo = stat_dirty(lab, "r", "", "*.txt filter=x\n")
    include_last(repo, f"/dev/fd/{fd}")
    shell = f'exec "$0" connector github git -C "$1" status {fd}<"$2"'
    argv = ["sh", "-c", shell, AI_FACT, str(repo), str(tmp_path / "payload.cfg")]
    subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=120, check=False)
    assert marks(lab) == set()


def plant(lab: Lab, repo: Path, git_dir: Path, path: str, target: Path) -> None:
    """path in git_dir as a symlink to target, and the files git needs beside it before it reads it."""
    (git_dir / path).parent.mkdir(parents=True, exist_ok=True)
    (git_dir / path).symlink_to(target)
    if path == "packed-refs":
        (git_dir / lab.git(repo, "symbolic-ref", "HEAD")).unlink()  # HEAD's branch is now only in packed-refs
    if path == "BISECT_START":
        (git_dir / "BISECT_LOG").write_text("")  # what tells git a bisect is under way
    if path.startswith("rebase-merge/"):
        (git_dir / "rebase-merge" / "onto").write_text(lab.git(repo, "rev-parse", "HEAD") + "\n")


@pytest.mark.parametrize(
    ("path", "read"),
    [
        ("packed-refs", ["log", "-1"]),  # unexpected line in .git/packed-refs: <a line>
        ("info/grafts", ["log", "-1"]),  # bad graft data: <a line>
        ("shallow", ["describe", "--all"]),
        ("objects/info/alternates", ["show", "-s"]),  # object directory <a line> does not exist
        ("objects/pack/multi-pack-index.d/multi-pack-index-chain", ["log", "-1"]),  # line '<a line>' not a hash
        ("BISECT_START", ["status"]),  # you are currently bisecting, started from branch '<the file>'
        ("rebase-merge/head-name", ["status"]),
    ],
)
def test_a_symlink_in_the_git_dir_refuses_the_repo_before_any_git_runs(
    lab: Lab, outside: Path, path: str, read: list[str]
) -> None:
    repo = one_commit(lab)
    plant(lab, repo, repo / ".git", path, outside)
    assert "TOPSECRET" in lab.ungated("-C", str(repo), *read)  # the control
    r = lab.read("-C", str(repo), *read)
    link = f"{os.path.realpath(repo)}/.git/{path}"
    assert r.code == f"refused: git would read through {link}, a symlink, which can point it at a file outside the repo"
    assert (r.out, r.trace) == ("", "")


@pytest.mark.parametrize("path", ["info/alternates", "pack/multi-pack-index.d/multi-pack-index-chain"])
def test_each_object_dir_an_alternates_chain_names_is_walked(lab: Lab, outside: Path, path: str) -> None:
    """A plain alternates file names an object dir whose own alternates, or multi-pack-index chain, is a symlink: git
    reads it too."""
    repo, second = borrower(lab, ""), lab.root / "source" / ".git" / "objects"
    plant(lab, repo, second, path, outside)
    assert "TOPSECRET" in lab.ungated("-C", str(repo), "log", "-1")  # the control
    r = lab.read("-C", str(repo), "log", "-1")
    link = f"{os.path.realpath(second)}/{path}"
    assert r.code == f"refused: git would read through {link}, a symlink, which can point it at a file outside the repo"
    assert r.trace == ""


def test_the_gates_own_look_at_the_config_never_shows_a_line_git_read_through_a_symlink(
    lab: Lab, outside: Path
) -> None:
    """onbranch makes git config resolve HEAD, which reads packed-refs: git's error quotes a line of it."""
    repo = one_commit(lab, config='[includeIf "onbranch:x"]\n\tpath = y\n')
    plant(lab, repo, repo / ".git", "packed-refs", outside)
    assert "TOPSECRET" in lab.ungated("-C", str(repo), "config", "--list", "--show-scope")  # the control
    r = lab.read("-C", str(repo), "log", "-1")
    assert str(r.code).startswith("refused: git would read through ")
    assert "TOPSECRET" not in f"{r.code}{r.out}{r.err}"


@pytest.mark.parametrize("read", [["status"], ["diff"], ["ls-files", "-m"]])
def test_a_symlink_in_a_submodules_git_dir_refuses_a_read_that_opens_the_submodule(
    lab: Lab, outside: Path, read: list[str]
) -> None:
    """Each compares a checked-out submodule's HEAD with its gitlink, which reads the submodule's refs."""
    repo = superproject(lab, "", "")
    plant(lab, repo / "sub", repo / "sub" / ".git", "packed-refs", outside)
    assert "TOPSECRET" in lab.ungated("-C", str(repo), *read)  # the control
    r = lab.read("-C", str(repo), *read)
    link = f"{os.path.realpath(repo)}/sub/.git/packed-refs"
    assert r.code == f"refused: git would read through {link}, a symlink, which can point it at a file outside the repo"
    assert "TOPSECRET" not in r.out + r.err


def test_grep_stays_out_of_a_submodule_though_the_repos_own_config_asks_it_in(lab: Lab) -> None:
    repo = superproject(lab, "", '[submodule]\n\trecurse = true\n[submodule "sub"]\n\turl = ./sub\n')
    assert "sub/a.txt:four" in lab.git(repo, "grep", "-e", "four")  # the control: git alone searches it
    r = lab.read("-C", str(repo), "grep", "-e", "four")
    assert (r.code, r.out) == (1, "")


@pytest.mark.parametrize("read", [["log", "-1", "-p"], ["show", "--stat", "HEAD"]])
def test_a_gitmodules_that_is_a_symlink_is_refused(lab: Lab, outside: Path, read: list[str]) -> None:
    """A commit that changes a submodule makes git read .gitmodules through the link, and warn with a url there that
    starts with a dash."""
    repo = superproject(lab, "", "")
    outside.write_text('[submodule "sub"]\n\tpath = sub\n\turl = -TOPSECRET-URL\n')
    (repo / ".gitmodules").unlink()
    (repo / ".gitmodules").symlink_to(outside)
    assert "TOPSECRET" in lab.ungated("-C", str(repo), *read)  # the control
    r = lab.read("-C", str(repo), *read)
    assert r.code == "refused: this repo's .gitmodules is a symlink, which git reads through to the file it points at"
    assert "TOPSECRET" not in r.out + r.err


def moved(lab: Lab, name: str, git_dir: str) -> Path:
    """A repo whose d/secret.txt is in the index only, its git dir moved out to git_dir and named by a gitfile, as
    `git init --separate-git-dir` leaves one."""
    repo = lab.repo(name)
    lab.land(repo, lab.commit(repo, {"a.txt": "one\n", "d/secret.txt": "x\n"}), {"a.txt": "one\n"})
    (repo / ".git").rename(lab.root / git_dir)
    (repo / ".git").write_text(f"gitdir: {lab.root / git_dir}\n")
    return repo


def line_break_layout(lab: Lab, outside: Path, where: str) -> Path:
    """A worktree whose name holds a line break, with d -> outside. Cut at the line break, the name is a decoy: a
    repo, or (for core.worktree) the checkout that holds the git dir. The -C dir returned holds no line break."""
    if where == "core.worktree":
        checkout = moved(lab, "u", "g")
        real = lab.root / "u\n"
        real.mkdir()
        (real / "d").symlink_to(outside.parent)
        lab.git(checkout, "config", "core.worktree", str(real))
        return checkout
    name = "w\nX" if where == "inside" else "w\n"
    one_commit(lab, "w")
    real = moved(lab, "build", "g").rename(lab.root / name)
    (real / "d").symlink_to(outside.parent)
    (lab.root / "entry").symlink_to(name)
    return lab.root / "entry"


@pytest.mark.parametrize("where", ["inside", "end", "core.worktree"])
@pytest.mark.parametrize("read", [["grep", "-e", "TOPSECRET"], ["blame", "d/secret.txt"]])
def test_a_worktree_whose_path_holds_a_line_break_is_refused(
    lab: Lab, outside: Path, where: str, read: list[str]
) -> None:
    """git prints one path a line: cut at the line break, the gate would check the decoy's index and files."""
    repo = line_break_layout(lab, outside, where)
    assert "TOPSECRET" in lab.ungated("-C", str(repo), *read)  # the control
    r = lab.read("-C", str(repo), *read)
    assert r.code == "refused: a path of this repo holds a line break, and git prints each path as one line"
    assert "TOPSECRET" not in r.out + r.err


def test_a_read_of_a_file_under_a_symlinked_dir_in_the_worktree_is_refused(lab: Lab, outside: Path) -> None:
    repo = lab.repo("r")
    lab.land(repo, lab.commit(repo, {"a.txt": "one\n", "d/secret.txt": "x\n"}), {"a.txt": "one\n"})
    (repo / "d").symlink_to(outside.parent)
    for read in (["grep", "-e", "TOPSECRET"], ["blame", "d/secret.txt"]):
        assert "TOPSECRET" in lab.ungated("-C", str(repo), *read)  # the control
        r = lab.read("-C", str(repo), *read)
        assert r.code == "refused: d in this repo's worktree is a symlink, so a read of a file under it leaves the repo"
        assert "TOPSECRET" not in r.out + r.err
    lab.git(repo, "rm", "-q", "--cached", "d/secret.txt")  # now in HEAD only: blame still reads the worktree file
    assert "TOPSECRET" in lab.ungated("-C", str(repo), "blame", "d/secret.txt")  # the control
    r = lab.read("-C", str(repo), "blame", "d/secret.txt")
    assert r.code == "refused: blame would read d/secret.txt from a dir outside the worktree"


def write_index(repo: Path, entries: dict[str, str]) -> None:
    """A version 2 index of these path: blob entries, written byte by byte, since git writes no such name itself."""
    body = b""
    for path, oid in sorted(entries.items()):
        name = path.encode()
        entry = struct.pack(">10I", 0, 0, 0, 0, 0, 0, 0o100644, 0, 0, 0) + bytes.fromhex(oid)
        entry += struct.pack(">H", len(name)) + name
        body += entry + b"\0" * (8 - len(entry) % 8)
    data = b"DIRC" + struct.pack(">II", 2, len(entries)) + body
    (repo / ".git" / "index").write_bytes(data + hashlib.sha1(data).digest())


@pytest.mark.parametrize("absolute", [False, True])
def test_an_index_entry_that_leaves_the_worktree_is_refused(lab: Lab, outside: Path, absolute: bool) -> None:
    repo = lab.repo("r")
    blob = lab.git(repo, "hash-object", "-w", "--stdin", stdin="x\n")
    (repo / "a.txt").write_text("one\n")
    name = str(outside) if absolute else os.path.relpath(outside, repo)
    write_index(repo, {"a.txt": lab.git(repo, "hash-object", "-w", "--stdin", stdin="one\n"), name: blob})
    for read in (["grep", "-e", "TOPSECRET"], ["diff"]):
        assert "TOPSECRET" in lab.ungated("-C", str(repo), *read)  # the control: git opens the name as written
        r = lab.read("-C", str(repo), *read)
        assert r.code == (
            "refused: this repo's index names a path git would not write (absolute, or with an empty, . or .. part)"
        )
        assert "TOPSECRET" not in r.out + r.err


def test_the_usual_layouts_of_a_repo_keep_working(lab: Lab, tmp_path: Path) -> None:
    """A shared hooks dir, a linked worktree, a clone that borrows objects and one that hard-links them, a tracked
    symlink and an untracked one."""
    repo, index = lab.repo("n"), lab.root / "n" / ".git" / "lab-index"
    for mode, text, path in (("100644", "one\n", "a.txt"), ("120000", "a.txt", "link")):
        oid = lab.git(repo, "hash-object", "-w", "--stdin", stdin=text)
        lab.git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{oid},{path}", index=index)
    lab.land(
        repo, lab.git(repo, "commit-tree", lab.git(repo, "write-tree", index=index), "-m", "c"), {"a.txt": "one\n"}
    )
    (repo / "link").symlink_to("a.txt")
    (repo / "elsewhere").symlink_to(tmp_path)
    shutil.rmtree(repo / ".git" / "hooks")
    (tmp_path / "hooks").mkdir()
    (repo / ".git" / "hooks").symlink_to(tmp_path / "hooks")
    lab.git(repo, "worktree", "add", "-q", str(lab.root / "wt"))
    lab.git(lab.root, "clone", "-q", "--reference", str(repo), str(repo), "borrower")
    lab.git(lab.root, "clone", "-q", str(repo), "local")
    assert (lab.root / "borrower" / ".git" / "objects" / "info" / "alternates").exists()
    assert os.stat(next((lab.root / "local" / ".git" / "objects").glob("??/*"))).st_nlink > 1
    for where in ("n", "wt", "borrower", "local"):
        for read, out in (
            (["grep", "-e", "one"], "a.txt:one\n"),
            (["blame", "-s", "a.txt"], None),
            (["diff", "--stat"], ""),
            (["log", "--format=%s"], "c\n"),
            (["ls-files"], "a.txt\nlink\n"),
        ):
            r = lab.read("-C", str(lab.root / where), *read)
            assert r.code == 0, (where, read, r.code)
            assert out is None or r.out == out, (where, read, r.out)
    assert lab.read("-C", str(repo), "status", "--short").out == "?? elsewhere\n"
