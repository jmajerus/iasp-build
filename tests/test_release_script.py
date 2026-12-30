"""Starting a release with a current match table, against a throwaway local origin and a fake gh."""

from __future__ import annotations

import copy
import json
import os
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from iasp_tooling.scripts import release

SAVED = json.loads(release.TABLE_TARGET.read_bytes())
TODAY = datetime.now(timezone.utc).date()


def _table(day: date = TODAY, revision: int = 1000, **changes) -> dict:
    table = copy.deepcopy(SAVED)
    table["sources"]["overlay"] = {"revision": revision, "source": "service"}
    table["sources"]["modelsDev"] = {"snapshot": day.isoformat(), "syncedAt": f"{day.isoformat()}T01:02:03.000Z"}
    table.update(changes)
    return table


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Setup:
    def __init__(self, tmp_path: Path):
        self.origin, self.checkout = tmp_path / "origin.git", tmp_path / "checkout"
        self.gh_log, self.served = tmp_path / "gh.log", tmp_path / "served.json"
        self.official = tmp_path / "official.txt"
        self.url = self.served.as_uri()

    def commits(self) -> list[str]:
        return _git(self.origin, "log", "--format=%s", "main").splitlines()

    def started(self) -> list[str]:
        lines = self.gh_log.read_text().splitlines() if self.gh_log.exists() else []
        return [line for line in lines if line.startswith("workflow")]

    def worktrees(self) -> int:
        return len(_git(self.checkout, "worktree", "list").splitlines())


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Setup:
    setup = Setup(tmp_path)
    for name in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{name}_NAME", "T")
        monkeypatch.setenv(f"{name}_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(setup.origin))
    _git(tmp_path, "clone", "-q", str(setup.origin), str(setup.checkout))
    _git(setup.checkout, "checkout", "-q", "-B", "main")
    table = setup.checkout / release.TABLE_PATH
    table.parent.mkdir(parents=True)
    table.write_text(json.dumps(_table(TODAY - timedelta(days=30), 5)), encoding="utf-8")
    cases = setup.checkout / release.CASES_PATH
    cases.mkdir(parents=True)
    for name in ("MANIFEST.json", "kind.json", "table.json"):
        (cases / name).write_text(name, encoding="utf-8")
    setup.official.write_text(
        "".join(f"{_git(cases, 'hash-object', name)} {name}\n" for name in ("kind.json", "table.json")) + "0123 stamp.json\n",
        encoding="utf-8",
    )
    _git(setup.checkout, "add", "-A")
    _git(setup.checkout, "commit", "-q", "-m", "Start")
    _git(setup.checkout, "push", "-q", "origin", "main")

    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f'#!/bin/sh\necho "$@" >> "{setup.gh_log}"\n[ "$1" != api ] || cat "{setup.official}"\n', encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(release, "ROOT", setup.checkout)
    return setup


def test_a_release_commits_the_current_table_and_starts_the_workflow(repo, capsys):
    new = _table(overlay=[*SAVED["overlay"], {"label": "Imaginary Model 9", "model": None, "local": True}])
    repo.served.write_text(json.dumps(new), encoding="utf-8")
    # Unfinished work on another branch is left as it is.
    _git(repo.checkout, "checkout", "-q", "-b", "work")
    (repo.checkout / release.TABLE_PATH).write_text("half done", encoding="utf-8")

    release.main(["patch", "--table-url", repo.url, "--dry-run"])
    assert repo.commits() == ["Start"] and repo.started() == []
    assert "New models: Imaginary Model 9." in capsys.readouterr().out

    release.main(["patch", "--table-url", repo.url])
    assert repo.commits() == [f"Refresh the saved match table (models.dev {TODAY}, overlay rev 1000)", "Start"]
    assert _git(repo.origin, "show", f"main:{release.TABLE_PATH}") == repo.served.read_text()
    assert _git(repo.origin, "diff", "--name-only", "main~", "main") == str(release.TABLE_PATH)
    assert repo.started() == ["workflow run release.yml --ref main -f bump=patch"]
    assert (repo.checkout / release.TABLE_PATH).read_text() == "half done"
    assert _git(repo.checkout, "branch", "--show-current") == "work"
    assert repo.worktrees() == 1

    release.main(["minor", "--table-url", repo.url])
    assert len(repo.commits()) == 2, "an unchanged table isn't committed again"
    assert repo.started()[-1].endswith("bump=minor")


@pytest.mark.parametrize("served, message", [
    ("<html>", "not JSON"),
    (json.dumps(_table(schema=2)), "schema-1"),
    (json.dumps(_table(overlay=SAVED["overlay"][:5])), "incomplete: 5 overlay"),
    (json.dumps({key: value for key, value in _table().items() if key != "credit"}), "'credit' section is missing"),
    (json.dumps(_table(clients={})), "'clients' section is missing or malformed"),
    (json.dumps(_table(sources=[])), "'sources' section is missing or malformed"),
    (json.dumps(_table(sources={**_table()["sources"], "modelsDev": []})), "'sources.modelsDev' section is missing or malformed"),
    (json.dumps(_table(overlay=["Claude"] * len(SAVED["overlay"]))), "'overlay' section is missing or malformed"),
    (json.dumps(_table(revision="new")), "isn't a number"),
    (json.dumps(_table(revision=4)), "older than the saved one"),
    (json.dumps(_table(TODAY - timedelta(days=31))), "older than the saved one"),
    (json.dumps(_table(TODAY - timedelta(days=8))), "synced 8 days ago"),
    (None, "Could not download"),
], ids=["html", "schema", "incomplete", "no-credit", "clients", "sources", "nested", "rows", "revision-type", "revision", "date", "stale", "missing"])
def test_a_bad_table_commits_and_starts_nothing(repo, served, message):
    if served is not None:
        repo.served.write_text(served, encoding="utf-8")
    with pytest.raises(SystemExit, match=message):
        release.main(["patch", "--table-url", repo.url])
    assert repo.commits() == ["Start"] and repo.started() == []
    assert repo.worktrees() == 1


@pytest.mark.parametrize("change, message", [
    (lambda text: text.replace(text[:40], "0" * 40), "differ from provenance-mcp's: kind.json\\."),
    (lambda text: text + "0123 new.json\n", "differ from provenance-mcp's: new.json\\."),
    (lambda text: "".join(text.splitlines(True)[1:]), "differ from provenance-mcp's: kind.json\\."),
    (lambda text: "", "lists no test cases"),
    (None, "gh api .* failed"),
], ids=["changed", "added", "removed", "empty", "unreachable"])
def test_outdated_provenance_test_cases_commit_and_start_nothing(repo, change, message):
    repo.served.write_text(json.dumps(_table()), encoding="utf-8")
    if change:
        repo.official.write_text(change(repo.official.read_text()), encoding="utf-8")
    else:
        repo.official.unlink()
    # What counts is main on GitHub, not the files in the checkout.
    (repo.checkout / release.CASES_PATH / "kind.json").write_text("being updated", encoding="utf-8")
    for options in (["--dry-run"], []):
        with pytest.raises(SystemExit, match=message):
            release.main(["patch", "--table-url", repo.url, *options])
    assert repo.commits() == ["Start"] and repo.started() == []


def test_a_refused_push_starts_no_release(repo):
    repo.served.write_text(json.dumps(_table()), encoding="utf-8")
    hook = repo.origin / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    with pytest.raises(SystemExit, match="git push origin failed"):
        release.main(["patch", "--table-url", repo.url])
    assert repo.started() == []
    assert repo.worktrees() == 1


def test_the_workflow_check_allows_a_week():
    release.check_age(_table(TODAY - timedelta(days=7)))
    with pytest.raises(SystemExit, match="8 days ago"):
        release.check_age(_table(TODAY - timedelta(days=8)))
    with pytest.raises(SystemExit, match="doesn't say"):
        release.check_age({"sources": {}})
