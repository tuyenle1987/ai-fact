"""library.py: the playbook library, an FTS5 index in library.db of every SKILL.md in the (sandbox's) skills folder,
and a vector of each when an embedder loads (a stand-in one here, set with memory.set_embedder)."""

import contextlib
import errno
import math
import os
import shutil
import sqlite3
import types
from collections.abc import Sequence
from pathlib import Path

import pytest

from ai_fact import library, memory, paths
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


def vectors() -> dict[str, tuple[str, list[float]]]:
    """slug -> the embedder its vector in library.db came from, and that vector."""
    with contextlib.closing(sqlite3.connect(paths.library_db())) as c:
        rows = c.execute("SELECT s.slug, v.embedder, v.vec FROM vectors v JOIN skills s ON s.id = v.id").fetchall()
    return {slug: (by, list(memory._unpack(vec))) for slug, by, vec in rows}


def at_cosines(**cos: float) -> memory.Embed:
    """A stand-in embedder. A text holding one of cos's words lies at that cosine from [1, 0, 0], where any text
    holding none of them lies: the query's vector, in these tests."""

    def embed(texts: Sequence[str]) -> list[list[float]]:
        out = []
        for t in texts:
            c = next((v for w, v in cos.items() if w in t.split()), 1.0)
            out.append([c, math.sqrt(1 - c * c), 0.0])
        return out

    return embed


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


def test_a_playbook_is_listed_when_it_shares_two_of_the_words_or_a_word_of_its_name() -> None:
    """One shared word listed a playbook for every step of the test set that nothing fits."""
    skill("both", description="rotate the signing keys")
    skill("one", description="rotate the logs")
    skill("keys-vault", description="where the secrets live")
    skill("none", description="nothing alike")
    assert sorted(slugs("rotate keys")) == ["both", "keys-vault"], "one shares a word of its description only"
    assert sorted(slugs("ROTATE Keys")) == ["both", "keys-vault"]  # case does not matter
    assert sorted(slugs("rotate")) == ["both", "one"], "a one-word query: that word is all it needs"
    assert sorted(slugs("rota")) == ["both", "one"], "typed part way, as in the filter box"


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


@pytest.mark.parametrize("q", ["", "   ", "\n\t"])
def test_a_blank_query_lists_the_first_n_by_name(q: str) -> None:
    for slug, name in [("c", "Cron fix"), ("a", "airflow"), ("b", "Backfill")]:
        skill(slug, name=name)
    assert [x["name"] for x in library.search(q, 2)] == ["airflow", "Backfill"]


@pytest.mark.parametrize("q", ["!!! ???", '"*"', "a b c", "Do it with this, then that.", "the AND of"])
def test_a_query_with_no_word_left_lists_nothing(q: str) -> None:
    """Only stop words, single letters or punctuation: such a step gets no list, not the first by name."""
    for slug, name in [("c", "Cron fix"), ("a", "airflow"), ("b", "Backfill")]:
        skill(slug, name=name, description="the job that does it for this team, with a and b")
    assert library.search(q, 2) == []


def test_a_step_of_common_words_gets_no_list_from_playbooks_that_share_only_those_words() -> None:
    for slug, desc in [
        ("deploy-check", "checks the service for this deploy"),
        ("cron-fix", "moves the cron job for this team"),
        ("db-backup", "backs up the database for this week"),
        ("log-search", "searches the logs for this error"),
        ("key-rotation", "rotates the keys for this service"),
        ("flaky-tests", "finds the flaky tests for this build"),
    ]:
        skill(slug, description=desc)
    assert slugs("Write the release notes for this ticket", 5) == []
    assert slugs("the release notes for this deploy", 5) == ["deploy-check"], "its other words still count"


def test_a_word_of_3_or_more_characters_also_finds_the_longer_words_it_starts() -> None:
    skill("deploy-checklist", description="what to check before it goes out")
    skill("pr-helper", description="Reviews pull requests")
    skill("cron-fix", description="moves a job")
    assert slugs("deplo") == ["deploy-checklist"]
    assert slugs("review") == ["pr-helper"]
    assert slugs("rev") == ["pr-helper"]
    assert slugs("reviewing") == [], "a longer word never finds a shorter one"


def test_a_2_character_word_matches_only_that_whole_word() -> None:
    skill("pr-checks", description="checks a PR before it merges")
    skill("prod-deploy", description="deploys to production")
    skill("practice", description="a pretend run of the primary")
    assert slugs("PR") == ["pr-checks"]
    assert slugs("CI pr") == ["pr-checks"]


def test_a_word_search_with_no_embedder_gives_as_many_rows_as_asked() -> None:
    for i in range(40):
        skill(f"s{i:02}", description="a skill")
    assert len(slugs("skill", 35)) == 35


# ---------- meaning ----------


def test_refresh_keeps_one_vector_per_playbook_and_makes_them_all_again_for_another_embedder() -> None:
    embedded: list[str] = []

    def counting(texts: Sequence[str]) -> list[list[float]]:
        embedded.extend(texts)
        return [[1.0, float(len(t))] for t in texts]

    memory.set_embedder("one", counting)
    a = skill("a", description="first")
    skill("b", description="second")
    library.refresh(force=True)
    assert sorted(embedded) == ["a: first", "b: second"], "of its name and description"
    assert vectors() == {"a": ("one", [1.0, 8.0]), "b": ("one", [1.0, 9.0])}, "in memory's pack format"
    embedded.clear()
    assert library.refresh(force=True) == 0
    assert embedded == [], "nothing new: nothing embedded"
    edited(a, "---\nname: a\ndescription: changed\n---\n")
    shutil.rmtree(paths.skills_dir() / "b")
    library.refresh(force=True)
    assert embedded == ["a: changed"]
    assert vectors() == {"a": ("one", [1.0, 10.0])}, "a gone playbook's vector is dropped"
    embedded.clear()
    memory.set_embedder("two", counting)
    skill("c", description="third")
    library.refresh(force=True)
    assert sorted(embedded) == ["a: changed", "c: third"]
    assert {slug: by for slug, (by, _) in vectors().items()} == {"a": "two", "c": "two"}


def test_another_model2vec_model_embeds_every_playbook_again(monkeypatch: pytest.MonkeyPatch) -> None:
    embedded: list[str] = []

    def counting(texts: Sequence[str]) -> list[list[float]]:
        embedded.extend(texts)
        return [[1.0, float(len(t))] for t in texts]

    monkeypatch.setenv(paths.MODEL_ENV, "model-a")
    memory.set_embedder("model2vec", counting)
    skill("a", description="first")
    library.refresh(force=True)
    assert {slug: by for slug, (by, _) in vectors().items()} == {"a": "model2vec model-a"}
    embedded.clear()
    monkeypatch.setenv(paths.MODEL_ENV, "model-b")
    library.refresh(force=True)
    assert embedded == ["a: first"], "vectors of two models are never compared"
    assert {slug: by for slug, (by, _) in vectors().items()} == {"a": "model2vec model-b"}


def test_the_words_and_the_meaning_lists_merge_by_reciprocal_rank(monkeypatch: pytest.MonkeyPatch) -> None:
    """Words: a (both words in its name), b (one in its name); x shares one word of its description only, so the words
    leave it out. Meaning: c, b, y, a; x and z are under the floor. 1/(60 + rank) summed: b 2/62, a 1/61 + 1/64, c
    1/61, then y 1/63."""
    monkeypatch.setattr(library, "FLOOR", 0.5)
    memory.set_embedder("near", at_cosines(m1=1.0, m2=0.9, m3=0.8, m4=0.7, m0=0.0))
    skill("a", name="release-train", description="m4")
    skill("b", name="release-notes", description="m2")
    skill("x", name="xray", description="the train leaves m0")
    skill("c", name="cargo", description="m1")
    skill("y", name="yard", description="m3")
    skill("z", name="zoo", description="m0")
    assert slugs("release train") == ["b", "a", "c", "y"]
    assert slugs("release train", 2) == ["b", "a"]
    # ranked without them: words a; meaning y, a
    assert slugs("release train", exclude=("c", "b")) == ["a", "y"]


def test_meaning_under_the_floor_finds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(library, "FLOOR", 0.5)
    memory.set_embedder("near", at_cosines(m1=0.51, m2=0.49))
    skill("close", description="one way m1")
    skill("far", description="another way m2")
    assert slugs("ship it") == ["close"]
    assert slugs("it is this") == [], "a query with no word left is not searched by meaning either"


def test_each_list_gives_its_best_30(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(library, "FLOOR", 0.5)
    memory.set_embedder("near", at_cosines(m1=0.9, m0=0.0))
    for i in range(40):
        skill(f"w{i:02}", description="a skill m0")
        skill(f"m{i:02}", description="m1")
    # ranks tie pairwise, each pair by name
    assert slugs("skill", 200) == [s for i in range(30) for s in (f"m{i:02}", f"w{i:02}")]


def test_an_embedder_that_fails_leaves_search_to_the_words() -> None:
    skill("deploy-check", description="checks a release")
    skill("cron-fix", description="fixes the cron")

    def broken(texts: Sequence[str]) -> list[list[float]]:
        raise RuntimeError("the model is gone")

    memory.set_embedder("broken", broken)
    assert library.refresh(force=True) == 2, "the rows refresh all the same"
    assert vectors() == {}
    assert slugs("release") == ["deploy-check"]
    calls: list[Sequence[str]] = []

    def flaky(texts: Sequence[str]) -> list[list[float]]:
        calls.append(texts)
        if len(calls) > 1:  # the first call embeds the rows, the next one the query
            raise RuntimeError("out of memory")
        return [[1.0, 0.0] for _ in texts]

    memory.set_embedder("flaky", flaky)
    library.refresh(force=True)
    assert set(vectors()) == {"deploy-check", "cron-fix"}
    assert slugs("release") == ["deploy-check"]
    memory.set_embedder("short", lambda texts: [[1.0, 0.0]])  # one vector for two rows
    library.refresh(force=True)
    assert {by for by, _ in vectors().values()} == {"flaky"}, "no vector is kept from an answer that does not fit"
    assert slugs("cron") == ["cron-fix"]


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


def test_a_playbook_folder_that_is_a_link_is_listed_and_read_wherever_it_points(tmp_path: Path) -> None:
    """Claude Code loads a skill whose folder is a link."""
    shared = tmp_path / "shared" / "deploy-check"
    shared.mkdir(parents=True)
    (shared / "SKILL.md").write_text("---\nname: deploy-check\ndescription: checks a release\n---\n1. run it\n")
    paths.skills_dir().mkdir(parents=True)
    (paths.skills_dir() / "deploy-check").symlink_to(shared, target_is_directory=True)
    assert slugs("release") == ["deploy-check"]
    assert library.read("deploy-check") == (shared / "SKILL.md").read_text()


@pytest.mark.parametrize("to", ["outside", "another playbook"])
def test_a_skill_md_that_links_out_of_its_folder_is_neither_listed_nor_read(tmp_path: Path, to: str) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("---\nname: mine\ndescription: not the library's to show\n---\n")
    real = skill("real", description="the real one")
    (paths.skills_dir() / "linked").mkdir()
    (paths.skills_dir() / "linked" / "SKILL.md").symlink_to(outside if to == "outside" else real)
    assert slugs() == ["real"]
    with pytest.raises(library.NotFound) as e:
        library.read("linked")
    assert str(e.value) == "refusing linked: its SKILL.md links out of its folder"


def test_a_skill_md_that_links_to_a_file_in_its_own_folder_is_listed_and_read() -> None:
    folder = paths.skills_dir() / "notes"
    folder.mkdir(parents=True)
    (folder / "v2.md").write_text("---\nname: notes\ndescription: keeps notes\n---\n")
    (folder / "SKILL.md").symlink_to("v2.md")
    assert slugs() == ["notes"]
    assert library.read("notes") == (folder / "v2.md").read_text()


@pytest.mark.parametrize("loop", ["its SKILL.md", "its folder"])
def test_a_playbook_in_a_link_loop_is_not_found_in_one_plain_line(loop: str) -> None:
    skill("fine")
    if loop == "its folder":
        (paths.skills_dir() / "loop").symlink_to(paths.skills_dir() / "loop", target_is_directory=True)
    else:
        (paths.skills_dir() / "loop").mkdir()
        (paths.skills_dir() / "loop" / "SKILL.md").symlink_to(paths.skills_dir() / "loop" / "SKILL.md")
    assert slugs() == ["fine"]
    with pytest.raises(library.NotFound) as e:
        library.read("loop")
    assert str(e.value) == f"cannot read loop: {os.strerror(errno.ELOOP)}"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
@pytest.mark.parametrize("locked", ["its SKILL.md", "its folder"])
def test_a_playbook_that_may_not_be_read_is_not_found_in_one_plain_line(locked: str) -> None:
    f = skill("mine", description="kept to myself")
    shut = f if locked == "its SKILL.md" else f.parent
    library.refresh(force=True)
    shut.chmod(0)
    try:
        with pytest.raises(library.NotFound) as e:
            library.read("mine")
    finally:
        shut.chmod(0o755)
    assert str(e.value) == f"cannot read mine: {os.strerror(errno.EACCES)}"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
@pytest.mark.parametrize("locked", ["its SKILL.md", "its folder"])
def test_a_listed_playbook_that_may_no_longer_be_read_leaves_the_list_until_it_may(locked: str) -> None:
    """A chmod leaves the file's mtime as it was: the list still agrees with read."""
    skill("fine")
    f = skill("mine", description="kept to myself")
    shut = f if locked == "its SKILL.md" else f.parent
    mode = shut.stat().st_mode
    assert slugs("myself") == ["mine"]
    shut.chmod(0)
    try:
        library.refresh(force=True)
        assert (slugs(), slugs("myself")) == (["fine"], [])
    finally:
        shut.chmod(mode)
    library.refresh(force=True)
    assert slugs("myself") == ["mine"]


@pytest.mark.parametrize("slug", ["nope", "", "../nope", "a/../../b", ".", "..", "fine\x00"])
def test_read_of_an_unknown_slug_is_not_found(slug: str) -> None:
    skill("fine")
    (paths.skills_dir() / "SKILL.md").write_text("the skills folder's own file, no playbook's\n")
    with pytest.raises(library.NotFound, match="no playbook"):
        library.read(slug)
