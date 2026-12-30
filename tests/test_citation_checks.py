"""check-citations, check-commit and its git hook."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from iasp_tooling import build_book
from iasp_tooling.lib import commit_check

CHECKOUT = Path(__file__).resolve().parents[1]
ENV = {
    key: value
    for key, value in os.environ.items()
    if not key.startswith("GIT_") and key not in {"IASP_CONFIG_PATH", "IASP_PROJECT_ROOT", "BUILD_PROFILE"}
} | {"PYTHONPATH": str(CHECKOUT), "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is required")


def bib(*keys: str) -> str:
    return "".join(f"@book{{{key},\n  title = {{T}}\n}}\n\n" for key in keys)


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


BOOK = {
    "book-order.txt": "chapters/one.md\n",
    "metadata.yaml": "title: T\nbibliography: references.bib\n",
    "chapters/one.md": '# One\n\nText [@smith2001].\n\n::: {.include path="fragments/part.md"}\n:::\n',
    "fragments/part.md": "Included text [@jones2002].\n",
    "references.bib": bib("smith2001", "jones2002"),
}


def iasp(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(root), *args],
        env=ENV, cwd=root, capture_output=True, text=True,
    )


# --- Reading citations -------------------------------------------------------


KEYS = {
    "Says @smith2004.": ["smith2004"],
    "See [@a.b2020; -@c:d-e, p. 3].": ["a.b2020", "c:d-e"],
    "@10.1000/abc, then @foo--bar and @_x": ["10.1000/abc", "foo", "_x"],
    "mail me@x.com or \\@name": [],
    "`@code` and ``a ` @code`` but @yes": ["yes"],
    "[t](https://x.org/@name) <https://x.org/@name> @yes": ["yes"],
    "[ref]: https://x.org/@name": [],
    "Text[^1]\n\n[^1]: @smith2004 and [@jones2005].": ["smith2004", "jones2005"],
    "https://x.org/@name": ["name"],
}


@pytest.mark.parametrize(("text", "keys"), KEYS.items())
def test_citation_keys_are_read_as_pandoc_reads_them(tmp_path, text, keys):
    path = tmp_path / "a.md"
    path.write_text(text, encoding="utf-8")
    assert [key for _path, _line, key, _text in build_book.iter_citations([str(path)])] == keys

    if shutil.which("pandoc"):
        result = subprocess.run(["pandoc", "-f", "markdown", "-t", "json"], input=text, capture_output=True, text=True, check=True)
        found: list[str] = []

        def walk(node):
            if isinstance(node, dict):
                if node.get("t") == "Cite":
                    found.extend(item["citationId"] for item in node["c"][0])
                node = list(node.values())
            if isinstance(node, list):
                for item in node:
                    walk(item)

        walk(json.loads(result.stdout))
        assert found == keys


# --- check-citations ---------------------------------------------------------


def test_reports_included_files_and_writes_nothing(tmp_path):
    write(tmp_path, BOOK | {"references.bib": bib("smith2001")})
    before = sorted(tmp_path.rglob("*"))
    result = iasp(tmp_path, "check-citations")
    assert result.returncode == 1
    assert "jones2002: fragments/part.md:1 (not in references.bib)" in result.stdout
    assert "smith2001" not in result.stdout
    assert sorted(tmp_path.rglob("*")) == before


def test_each_profile_uses_its_own_bibliography(tmp_path):
    write(tmp_path, BOOK | {
        "build-profiles.json": json.dumps({
            "default": {"metadata": ["metadata.yaml"]},
            "annex": {"order_file": "annex-order.txt", "metadata": ["annex.yaml"]},
        }),
        "annex-order.txt": "annex/a.md\n",
        "annex.yaml": "title: A\nbibliography: [annex.json]\n",
        "annex.json": '[{"id": "only2003", "type": "book"}]',
        "annex/a.md": "[@only2003; @smith2001]\n",
    })
    result = iasp(tmp_path, "check-citations")
    assert result.returncode == 1
    assert "smith2001: annex/a.md:1 (not in annex.json)" in result.stdout
    assert "only2003" not in result.stdout
    assert iasp(tmp_path, "check-citations", "--profile", "default").returncode == 0


@pytest.mark.parametrize("directive", [
    '{.include path="parts/p.md"}', "{.include src='parts/p.md'}", "{.include file=parts/p.md}",
    '{.include dir="parts"}', '{.include data-dir="parts/" separator="none"}', '{.include path="parts" mode="dir"}',
    '{.include\n  dir="parts"}', '{.include paths="other.md, parts/p.md"}', '{.include list-file="list.txt"}',
])
def test_every_form_of_include_is_followed(tmp_path, directive):
    write(tmp_path, BOOK | {
        "chapters/one.md": f"# One\n\n::: {directive}\n:::\n", "other.md": "x\n", "list.txt": "# Parts\nparts/p.md\n",
        "parts/p.md": "[@gone2000]\n", "iasp-config.yaml": "toc:\n  enabled: false\n",
    })
    result = iasp(tmp_path, "check-citations")
    assert result.returncode == 1 and "gone2000: parts/p.md:1" in result.stdout
    # A build with a folder in path= stops earlier, in generate_order_snapshot.py.
    if shutil.which("pandoc") and 'path="parts"' not in directive:
        assert "gone2000" in (build := iasp(tmp_path, "docx")).stdout + build.stderr


@pytest.mark.parametrize("directive", ['{.include .code file="parts/p.md"}', '{.include path="parts/p.md" mode="literal"}'])
def test_files_included_as_code_have_no_citations(tmp_path, directive):
    write(tmp_path, BOOK | {"chapters/one.md": f"::: {directive}\n:::\n", "parts/p.md": "[@gone2000]\n"})
    assert iasp(tmp_path, "check-citations").returncode == 0


def test_include_paths_start_at_the_project_root_as_in_a_build(tmp_path):
    files = BOOK | {
        "chapters/one.md": '# One\n\n::: {.include path="part.md"}\n:::\n', "iasp-config.yaml": "toc:\n  enabled: false\n",
        "part.md": "[@smith2001]\n", "chapters/part.md": "[@gone2000]\n",
    }
    write(tmp_path, files)
    result = iasp(tmp_path, "check-citations", "--profile", "default")
    assert result.returncode == 0 and "gone2000" not in result.stdout
    if shutil.which("pandoc"):
        build = iasp(tmp_path, "docx")
        assert build.returncode == 0 and "gone2000" not in build.stdout + build.stderr

    (tmp_path / "part.md").unlink()
    result = iasp(tmp_path, "check-citations", "--profile", "default")
    assert "part.md was not checked: there is no such file" in result.stdout and "gone2000" not in result.stdout


@pytest.mark.parametrize("example", [
    '```\n::: {.include path="parts/p.md"}\n:::\n```\n',
    '````md\n```\n::: {.include path="parts/p.md"}\n:::\n```\n````\n',
    'Write `::: {.include path="parts/p.md"}` to include it.\n',
])
def test_an_include_shown_as_an_example_is_not_followed(tmp_path, example):
    write(tmp_path, BOOK | {"chapters/one.md": example})
    result = iasp(tmp_path, "check-citations")
    assert result.returncode == 0 and "Every citation is in" in result.stdout

    write(tmp_path, {"parts/p.md": "[@gone2000]\n"})
    assert iasp(tmp_path, "check-citations").returncode == 0


def test_files_that_do_not_exist_are_listed_without_failing(tmp_path):
    write(tmp_path, BOOK | {
        "book-order.txt": "chapters/one.md\nchapters/two.md\n",
        "chapters/one.md": '::: {.include path="gone.md"}\n:::\n\n::: {.include list-file="list.txt"}\n:::\n\n'
                           '::: {.include path="build/ai-disclosure.md"}\n:::\n',
    })
    result = iasp(tmp_path, "check-citations")
    assert result.returncode == 0 and "Every citation is in" not in result.stdout
    for name in ("chapters/two.md", "gone.md", "list.txt"):
        assert f"{name} was not checked: there is no such file" in result.stdout
    assert "ai-disclosure" not in result.stdout


@pytest.mark.parametrize(("files", "reason"), [
    ({"book-order.txt": None}, "Profile 'default' was not checked: there is no order file book-order.txt"),
    ({"metadata.yaml": "title: [T\n"}, "Profile 'default' was not checked: unable to read metadata from metadata.yaml"),
    ({"chapters/one.md": "---\ntitle: [T\n---\n"}, "unable to read the header of chapters/one.md"),
    ({"build-profiles.json": "{"}, "No profile in build-profiles.json was checked"),
])
def test_a_profile_that_cannot_be_read_fails_the_check(tmp_path, files, reason):
    write(tmp_path, {name: text for name, text in (BOOK | files).items() if text is not None})
    result = iasp(tmp_path, "check-citations")
    assert result.returncode == 1
    assert reason in result.stdout and "Every citation is in" not in result.stdout


def test_a_bibliography_on_the_web_is_mentioned_without_failing(tmp_path):
    write(tmp_path, BOOK | {"metadata.yaml": "bibliography: https://x.org/a.bib\n"})
    result = iasp(tmp_path, "check-citations")
    assert result.returncode == 0
    assert "its bibliography is a web address" in result.stdout and "Every citation is in" not in result.stdout


def test_drafts_are_listed_without_failing_and_notes_are_left_alone(tmp_path):
    write(tmp_path, BOOK | {
        "chapters/draft.md": "[@new2004]\n", "README.md": "Ask @someone.\n", "docs/notes.md": "[@idea2005]\n",
    })
    result = iasp(tmp_path, "check-citations")
    assert result.returncode == 0
    assert "new2004: chapters/draft.md:1" in result.stdout
    assert "someone" not in result.stdout and "idea2005" not in result.stdout


PROFILES = json.dumps({"default": {}, "annex": {"order_file": "book-order.txt", "metadata": ["metadata.yaml"]}})


@pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")
@pytest.mark.parametrize(("profile", "bibliography", "passes"), [
    ("default", "", False),
    ("default", "bibliography: []\n", False),
    ("default", "bibliography: references.bib\n", True),
    ("annex", "", True),  # The builder gives other profiles references.bib.
    ("annex", "bibliography: []\n", False),
])
def test_agrees_with_the_build_about_which_bibliography_applies(tmp_path, profile, bibliography, passes):
    write(tmp_path, {
        "book-order.txt": "a.md\n",
        "a.md": "# A\n\n[@smith2001]\n",
        "metadata.yaml": f"title: T\nlang: en-US\n{bibliography}",
        "references.bib": bib("smith2001"),
        "build-profiles.json": PROFILES,
        "iasp-config.yaml": "toc:\n  enabled: false\n",
    })
    result = iasp(tmp_path, "check-citations", "--profile", profile)
    assert (result.returncode == 0) == passes, result.stdout
    assert passes or f"profile '{profile}' has no bibliography file" in result.stdout
    assert (iasp(tmp_path, "--profile", profile, "docx").returncode == 0) == passes


@pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")
def test_a_build_uses_the_profiles_or_the_documents_own_bibliography(tmp_path):
    write(tmp_path, {
        "book-order.txt": "a.md\n",
        "a.md": "# A\n\n[@annex2003]\n",
        "own.md": "---\nbibliography: own.json\n---\n\n# O\n\n[@own2004]\n",
        "own-order.txt": "own.md\n",
        "metadata.yaml": "title: T\nlang: en-US\nbibliography: references.bib\n",
        "annex.yaml": "title: A\nlang: en-US\nbibliography: annex.json\n",
        "annex.json": '[{"id": "annex2003", "type": "book", "title": "X"}]',
        "own.json": '[{"id": "own2004", "type": "book", "title": "Y"}]',
        "references.bib": bib("other2001"),
        "build-profiles.json": json.dumps({
            "default": {"order_file": "own-order.txt"}, "annex": {"order_file": "book-order.txt", "metadata": ["annex.yaml"]},
        }),
        "iasp-config.yaml": "toc:\n  enabled: false\n",
    })
    for profile in ("default", "annex"):
        result = iasp(tmp_path, "--profile", profile, "docx")
        assert result.returncode == 0, result.stdout + result.stderr
        assert iasp(tmp_path, "check-citations", "--profile", profile).returncode == 0

    write(tmp_path, {"a.md": "[@other2001]\n"})
    result = iasp(tmp_path, "--profile", "annex", "docx")
    assert result.returncode == 1
    assert "Please add these keys to annex.json" in result.stdout


@pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")
@pytest.mark.parametrize(("profile", "bibliography", "key"), [
    # The last header's bibliography replaces the profile's, for every input.
    ("default", "bibliography: references.bib\n", "last2003"),
    ("annex", "bibliography: references.bib\n", "last2003"),
    # The builder passes references.bib on the command line, which outranks headers.
    ("annex", "", "smith2001"),
])
def test_agrees_with_the_build_when_documents_name_a_bibliography(tmp_path, profile, bibliography, key):
    for cited in ("smith2001", "first2002", "last2003"):
        root = tmp_path / cited
        write(root, {
            "book-order.txt": "a.md\nb.md\nc.md\n",
            "a.md": f"# A\n\n[@{cited}]\n",
            "b.md": "---\nbibliography: first.bib\n---\n\n# B\n",
            "c.md": "---\nbibliography: last.bib\n---\n\n# C\n",
            "metadata.yaml": f"title: T\nlang: en-US\n{bibliography}",
            "references.bib": bib("smith2001"), "first.bib": bib("first2002"), "last.bib": bib("last2003"),
            "build-profiles.json": PROFILES,
            "iasp-config.yaml": "toc:\n  enabled: false\n",
        })
        check, build = iasp(root, "check-citations", "--profile", profile), iasp(root, "--profile", profile, "docx")
        assert (check.returncode == 0) == (build.returncode == 0) == (cited == key), check.stdout + build.stdout + build.stderr


# --- check-commit ------------------------------------------------------------


def test_only_new_problems_count_and_moves_do_not():
    def item(key, path, text="Text."):
        return {"profile": "default", "key": key, "path": path, "line": 1, "text": text, "bibliography": ["references.bib"]}

    old = [item("a", "one.md")]
    assert commit_check.added(old, old) == []
    assert commit_check.added(old, [item("a", "moved.md")]) == []
    assert commit_check.added(old, [*old, item("a", "two.md")]) == [item("a", "two.md")]
    assert commit_check.added(old, [*old, item("b", "one.md")]) == [item("b", "one.md")]

    # Removing one citation does not hide another that is added elsewhere.
    two = [*old, item("a", "two.md", "Old.")]
    assert commit_check.added(two, [*old, item("a", "three.md", "New.")]) == [item("a", "three.md", "New.")]
    assert commit_check.added(two, [*old, item("a", "three.md", "Old."), item("a", "four.md", "Old.")]) == [item("a", "four.md", "Old.")]

    # The same citation can go missing from another profile's bibliography.
    annex = item("a", "one.md") | {"profile": "annex", "bibliography": ["annex.bib"]}
    assert commit_check.added(old, [*old, annex]) == [annex]


class Repo:
    def __init__(self, top: Path, project: str = "."):
        self.top, self.root = top, top / project
        write(self.root, BOOK)
        self.git("init", "-q")
        self.git("config", "user.name", "T")
        self.git("config", "user.email", "t@example.com")

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=self.top, env=ENV, capture_output=True, text=True)

    def commit(self, *args: str) -> tuple[bool, str]:
        result = self.git("commit", "-m", "x", *args)
        return result.returncode == 0, result.stdout + result.stderr


@pytest.fixture(params=[".", "my book"])
def repo(tmp_path, request):
    """A manuscript with the hook on, at the top of a repository or in a folder of it."""

    repo = Repo(tmp_path / "repo", request.param)
    result = iasp(repo.root, "install-hook")
    assert result.returncode == 0, result.stdout + result.stderr
    repo.git("add", ".")
    ok, output = repo.commit()
    assert ok, output
    return repo


@requires_git
def test_text_committed_without_its_bibliography_is_stopped(repo):
    write(repo.root, {"fragments/part.md": "New [@new2004].\n", "references.bib": bib("smith2001", "jones2002", "new2004")})
    repo.git("add", str(repo.root / "fragments"))
    ok, output = repo.commit()
    assert not ok
    assert "new2004: fragments/part.md:1" in output
    assert "The copy of references.bib on disk has them. Add it to this commit." in output

    ok, output = repo.commit("-a")  # git gives the hook a temporary index here
    assert ok, output


@requires_git
def test_removing_an_entry_that_unchanged_text_cites_is_stopped(repo):
    write(repo.root, {"references.bib": bib("smith2001")})
    ok, output = repo.commit("-a")
    assert not ok
    assert "jones2002" in output and "Add the sources to the bibliography, or fix the keys." in output


@requires_git
def test_an_older_problem_does_not_block_later_commits(repo):
    write(repo.root, {"fragments/part.md": "Bad [@nosuch2000].\n"})
    assert repo.commit("-a", "--no-verify")[0]
    write(repo.root, {"chapters/one.md": BOOK["chapters/one.md"] + "\nMore.\n"})
    ok, output = repo.commit("-a")
    assert ok, output


@requires_git
def test_a_commit_that_breaks_the_check_is_stopped_once(repo):
    write(repo.root, {"metadata.yaml": "title: [T\n"})
    ok, output = repo.commit("-a")
    assert not ok and "unable to read metadata from metadata.yaml" in output and "--no-verify" in output

    assert repo.commit("-a", "--no-verify")[0]
    write(repo.root, {"chapters/one.md": BOOK["chapters/one.md"] + "\nMore.\n"})
    ok, output = repo.commit("-a")
    assert ok and "profile 'default' was not checked" in output


@requires_git
@pytest.mark.parametrize("change", [
    {"book-order.txt": "chapters/one.md\nchapters/two.md\n"},
    {"chapters/one.md": '# One\n\n::: {.include path="chapters/two.md"}\n:::\n'},
])
def test_a_file_left_out_of_the_commit_that_starts_using_it_is_reported(repo, change):
    write(repo.root, change)
    ok, output = repo.commit("-a")
    assert ok and "chapters/two.md was not checked: there is no such file" in output  # Not on disk either.
    repo.git("reset", "-q", "--soft", "HEAD~1")

    write(repo.root, {"chapters/two.md": "Two [@smith2001].\n"})
    ok, output = repo.commit()
    assert not ok and "uses files that are not in it" in output and "   - chapters/two.md" in output

    assert repo.commit("--no-verify")[0]
    write(repo.root, {"fragments/part.md": "Later [@jones2002].\n"})
    ok, output = repo.commit("-a")  # Only the commit that starts it is stopped.
    assert ok and "chapters/two.md" not in output

    repo.git("reset", "-q", "--soft", "HEAD~2")
    repo.git("add", ".")
    ok, output = repo.commit()
    assert ok and "was not checked" not in output


@requires_git
def test_a_committed_file_that_the_check_does_not_read_is_not_reported(repo):
    write(repo.root, {
        "chapters/one.md": '::: {.include path="notes/a.text"}\n:::\n\n::: {.include path="gen.md"}\n:::\n\n'
                           '::: {.include path="../beyond.md"}\n:::\n',
        "notes/a.text": "Text.\n", "gen.md": "Generated.\n", ".gitignore": "gen.md\n", "../beyond.md": "Outside.\n",
    })
    repo.git("add", ".")
    ok, output = repo.commit()
    assert ok and "was not checked" not in output


@requires_git
def test_an_ignored_bibliography_is_skipped_with_a_note(repo):
    repo.git("rm", "-q", "--cached", str(repo.root / "references.bib"))
    write(repo.root, {".gitignore": "references.bib\n"})
    repo.git("add", ".")
    ok, output = repo.commit()
    assert ok and "were not checked: git ignores the file" in output


@requires_git
def test_the_hook_steps_aside_when_iasp_build_is_gone(repo):
    write(repo.root, {"fragments/part.md": "Bad [@nosuch2000].\n"})
    result = subprocess.run(
        ["git", "commit", "-am", "x"], cwd=repo.top, env=ENV | {"PYTHONPATH": "", "PYTHONNOUSERSITE": "1"},
        capture_output=True, text=True,
    )
    probe = subprocess.run([sys.executable, "-c", "import iasp_tooling"], env=ENV | {"PYTHONPATH": ""}, cwd=repo.top, capture_output=True)
    if probe.returncode == 0:
        pytest.skip("iasp-build is installed for this Python")
    assert result.returncode == 0
    assert "citations were not checked" in result.stderr


@requires_git
def test_another_hook_is_never_replaced(tmp_path):
    repo = Repo(tmp_path)
    hook = repo.top / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    result = iasp(repo.root, "install-hook")
    assert result.returncode == 1
    assert "check-commit || exit 1" in result.stdout
    assert hook.read_text(encoding="utf-8") == "#!/bin/sh\necho mine\n"


@requires_git
def test_installing_again_keeps_what_was_added_to_the_hook(repo):
    hook = repo.top / ".git" / "hooks" / "pre-commit"
    installed = hook.read_text(encoding="utf-8")
    edited = installed.replace("#!/bin/sh\n", "#!/bin/sh\necho before\n") + "echo after\n"
    old = edited.replace(sys.executable, "/old/python")
    hook.write_text(old, encoding="utf-8")
    assert old != edited
    assert iasp(repo.root, "install-hook").returncode == 0
    assert hook.read_text(encoding="utf-8") == edited

    write(repo.root, {"chapters/one.md": BOOK["chapters/one.md"] + "\nMore.\n"})
    ok, output = repo.commit("-a")
    assert ok and "before" in output and "after" in output


def test_install_hook_outside_a_repository(tmp_path):
    result = iasp(tmp_path, "install-hook")
    assert result.returncode == 1 and "could not be installed" in result.stdout
