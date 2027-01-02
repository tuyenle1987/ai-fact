"""library.py: the playbook library, an FTS5 index in library.db of every SKILL.md in the (sandbox's) skills folder."""

import contextlib
import os
import shutil
import sqlite3
import types
from pathlib import Path

import pytest

from ai_fact import library, paths
from tests.conftest import Sandbox


def skill(slug: str, name: str | None = None, description: str = "", body: str = "") -> Path:
    """<skills folder>/<slug>/SKILL.md with this name and description."""
    f = paths.skills_dir() / slug / "SKILL.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"---\nname: {name or slug}\ndescription: {description}\n---\n{body}\n")
    return f


def edited(f: Path, text: str) -> None:
    """f rewritten a second later, as an editor saving it would leave it."""
    st = f.stat()
    f.write_text(text)
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))


def slugs(q: str = "", n: int = 50, exclude: tuple[str, ...] = ()) -> list[str]:
    return [x["slug"] for x in library.search(q, n, exclude=exclude)]


# ---------- refresh ----------


def test_refresh_picks_up_an_added_skill_a_changed_description_and_a_removed_one() -> None:
    skill("deploy-check", description="checks a release")
    cron = skill("cron-fix", description="fixes the cron")
    library.refresh(force=True)
    assert slugs() == ["cron-fix", "deploy-check"]
    skill("airflow", description="runs the DAG")
    edited(cron, "---\nname: cron-fix\ndescription: moves a cron job to Airflow\n---\n")
    shutil.rmtree(paths.skills_dir() / "deploy-check")
    library.refresh(force=True)
    assert library.search("", 50) == [
        {"slug": "airflow", "name": "airflow", "description": "runs the DAG"},
        {"slug": "cron-fix", "name": "cron-fix", "description": "moves a cron job to Airflow"},
    ]
    assert library.total() == 2


def test_refresh_reads_only_the_files_that_are_new_or_changed_since_the_last_one() -> None:
    for i in range(3):
        skill(f"s{i}", description=f"skill {i}")
    assert library.refresh(force=True) == 3
    assert library.refresh(force=True) == 0
    edited(paths.skills_dir() / "s1" / "SKILL.md", "---\nname: s1\ndescription: changed\n---\n")
    assert library.refresh(force=True) == 1
    assert library.search("changed", 5) == [{"slug": "s1", "name": "s1", "description": "changed"}]


def test_a_refresh_reads_every_file_before_it_takes_the_write_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reading many new files takes a while: meanwhile another refresh must still find library.db writable."""
    skill("first")
    library.refresh(force=True)
    skill("second")
    skill("third")
    meta = library.playbooks.skill_meta

    def reading(text: str, fallback: str) -> tuple[str, str]:
        with contextlib.closing(sqlite3.connect(paths.library_db(), isolation_level=None, timeout=0)) as other:
            other.execute("BEGIN IMMEDIATE")  # a writer's lock: refused while a refresh holds one
            other.execute("ROLLBACK")
        return meta(text, fallback)

    monkeypatch.setattr(library.playbooks, "skill_meta", reading)
    assert library.refresh(force=True) == 2


def test_a_skill_md_that_cannot_be_read_is_left_out(sandbox: Sandbox) -> None:
    skill("fine", description="reads")
    (paths.skills_dir() / "a-folder" / "SKILL.md").mkdir(parents=True)  # no file to read
    (paths.skills_dir() / "dangling").mkdir()
    (paths.skills_dir() / "dangling" / "SKILL.md").symlink_to(sandbox.home / "nowhere")
    library.refresh(force=True)
    assert slugs() == ["fine"]


def test_no_skills_folder_is_an_empty_library() -> None:
    assert (library.search("anything", 5), library.search("", 5), library.total()) == ([], [], 0)


def test_the_library_is_its_own_file_in_the_data_dir_not_the_memory_store(sandbox: Sandbox) -> None:
    skill("fine")
    library.refresh(force=True)
    assert (sandbox.data / "library.db").is_file()
    assert not paths.db_file().exists()


def test_search_rescans_the_skills_folder_at_most_once_a_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(library, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))
    skill("first")
    assert slugs() == ["first"]
    skill("second")
    clock[0] += 59
    assert slugs() == ["first"]
    clock[0] += 1
    assert slugs() == ["first", "second"]


# ---------- search ----------


def test_a_playbook_named_for_the_words_ranks_above_one_that_only_mentions_them() -> None:
    skill("zeta", name="zeta-deploy", description="checks things before a release")
    skill("alpha", name="alpha-notes", description="writes the notes after a deploy")
    for i in range(6):
        skill(f"other-{i}", description=f"something else entirely, number {i}")
    assert slugs("deploy") == ["zeta", "alpha"]


def test_every_word_counts_and_the_best_fit_comes_first() -> None:
    skill("both", description="rotate the signing keys")
    skill("one", description="rotate the logs")
    skill("none", description="nothing alike")
    assert slugs("rotate keys") == ["both", "one"]
    assert slugs("ROTATE Keys") == ["both", "one"]  # case does not matter
    assert slugs("rotate keys", 1) == ["both"]


@pytest.mark.parametrize(
    "q",
    [
        '"',
        '"half',
        "*",
        "deploy*",
        "AND",
        "OR",
        "NOT",
        "deploy AND",
        "NOT deploy",
        "deploy OR",
        "NEAR(deploy check)",
        "NEAR",
        "(",
        ")",
        "(deploy",
        "name:deploy",
        "description:release",
        "a:b",
        "^deploy",
        "-deploy",
        "+deploy",
        "deploy - check",
        "!!!",
        "'",
        "\\",
        "{deploy}",
        "deploy\x00check",
    ],
)
def test_a_query_of_punctuation_or_fts5_syntax_is_read_as_plain_words(q: str) -> None:
    skill("deploy-check", description="checks a release")
    skill("cron-fix", description="fixes the cron")
    found = slugs(q)
    assert set(found) <= {"deploy-check", "cron-fix"}
    if "deploy" in q:
        assert found == ["deploy-check"]


@pytest.mark.parametrize("q", ["", "   ", "!!! ???", '"*"'])
def test_a_query_with_no_words_lists_the_first_n_by_name(q: str) -> None:
    for slug, name in [("c", "Cron fix"), ("a", "airflow"), ("b", "Backfill")]:
        skill(slug, name=name)
    assert [x["name"] for x in library.search(q, 2)] == ["airflow", "Backfill"]


def test_exclude_leaves_a_slug_out_and_the_rest_still_fill_n() -> None:
    for slug in ("fix-it", "fix-tests", "fix-docs"):
        skill(slug, description=f"{slug.replace('-', ' ')}: fix what is broken")
    assert len(slugs("fix", 2)) == 2
    assert slugs("fix", 2, exclude=("fix-it",)) == [s for s in slugs("fix") if s != "fix-it"][:2]
    assert "fix-it" not in slugs("fix", 3, exclude=("fix-it", "not-there"))
    assert slugs("", 50, exclude=("fix-it",)) == ["fix-docs", "fix-tests"]


# ---------- read ----------


def test_read_gives_a_playbooks_skill_md_as_the_file_holds_it() -> None:
    f = skill("deploy-check", description="checks a release", body="1. <b>run</b> the checks")
    assert library.read("deploy-check") == f.read_text()


# folder names with a character outside lowercase a-z, 0-9 and '-', each with that name lowercased and without it
ODD = [
    ("Pdf_Tools", "pdftools"),
    ("my.dotted", "mydotted"),
    ("two words", "twowords"),
    ("Upper-Case", "upper-case"),
    ("café-notes", "caf-notes"),
]


@pytest.mark.parametrize(("folder", "plain"), ODD)
def test_the_slug_the_library_lists_reads_that_playbook_whatever_its_folder_is_named(folder: str, plain: str) -> None:
    f = skill(folder, description="fills and merges pdf forms")
    if not (paths.skills_dir() / plain).exists():  # on a case-insensitive disk, upper-case is Upper-Case
        skill(plain, description="another playbook")
    assert slugs("merges") == [folder]
    assert library.read(folder) == f.read_text()


def test_a_link_to_another_playbook_inside_the_folder_is_read() -> None:
    f = skill("real", description="the real one")
    (paths.skills_dir() / "alias").symlink_to(f.parent, target_is_directory=True)
    assert library.read("alias") == f.read_text()


@pytest.mark.parametrize("link", ["folder", "file"])
def test_read_refuses_a_playbook_whose_skill_md_is_outside_the_skills_folder(tmp_path: Path, link: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("---\nname: mine\n---\nnot the library's to show\n")
    paths.skills_dir().mkdir(parents=True)
    if link == "folder":
        (paths.skills_dir() / "linked").symlink_to(outside, target_is_directory=True)
    else:
        (paths.skills_dir() / "linked").mkdir()
        (paths.skills_dir() / "linked" / "SKILL.md").symlink_to(outside / "SKILL.md")
    with pytest.raises(library.NotFound, match="outside"):
        library.read("linked")


@pytest.mark.parametrize("slug", ["nope", "", "../nope", "a/../../b", ".", "..", "fine\x00"])
def test_read_of_an_unknown_slug_is_not_found(slug: str) -> None:
    skill("fine")
    (paths.skills_dir() / "SKILL.md").write_text("the skills folder's own file, no playbook's\n")
    with pytest.raises(library.NotFound, match="no playbook"):
        library.read(slug)
