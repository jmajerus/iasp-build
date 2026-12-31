"""Which files an .include directive may name, in Pandoc builds, the Ghost export and the order snapshot."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from iasp_tooling.lib.include_paths import resolve_include
from iasp_tooling.scripts import generate_order_snapshot as gos
from iasp_tooling.scripts.ghost_export import GhostExporter

LUA = Path(gos.__file__).resolve().parents[1] / "lua"
PART = "Text of part one."
requires_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")

ALLOWED = {
    "parts/one.md": PART,
    "./parts/../parts/one.md": PART,
    "{base}/project/parts/one.md": PART,
    "{base}/project-alias/parts/one.md": PART,
    "it's parts/it's one.md": "Text with a quoted path.",
    "it's parts/é ’two’.md": "Text with a typographic path.",
    "link-in.md": PART,
    "folder-in/one.md": PART,
}
REFUSED = [
    "{base}/project-notes/note.md",
    "../project-notes/note.md",
    "parts/../../project-notes/note.md",
    "link-out.md",
    "link-link-out.md",
    "folder-out/note.md",
    "parts/nope.md",
    "{base}/project-notes/nope.md",
    ".env",
    "link-hidden.md",
    ".private/note.md",
]


@pytest.fixture
def project(tmp_path):
    """A project, and a folder beside it whose name starts like the project's."""

    if os.name == "nt":
        pytest.skip("needs symbolic links, which the filter does not resolve on Windows")

    for name, text in {
        "project/articles/article.md": "",
        "project/articles/sibling.md": "Text beside the article.\n",
        "project/parts/one.md": f"{PART}\n",
        "project/it's parts/it's one.md": "Text with a quoted path.\n",
        "project/it's parts/é ’two’.md": "Text with a typographic path.\n",
        "project/mixed/kept.md": "Text kept from the folder.\n",
        "project/list.txt": "parts/one.md\n",
        "project/.env": "Outside text.\n",
        "project/.private/note.md": "Outside text.\n",
        "project-notes/note.md": "Outside text.\n",
        "project-notes/list.txt": "parts/one.md\n",
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    root = tmp_path / "project"
    for link, target in {
        "link-in.md": "parts/one.md",
        "folder-in": "parts",
        "link-out.md": "../project-notes/note.md",
        "link-hidden.md": ".env",
        "link-link-out.md": "link-out.md",
        "folder-out": "../project-notes",
        "mixed/linked.md": "../../project-notes/note.md",
        "../project-alias": "project",
    }.items():
        (root / link).symlink_to(target)
    return root


def include(attrs: str) -> str:
    return f"::: {{.include {attrs}}}\n:::\n"


def pandoc(project: Path, *directives: str, name: str = "articles/article.md", cwd: Path | None = None, locale: str = "C.UTF-8"):
    article = project / name
    article.write_text("\n".join(directives), encoding="utf-8")
    result = subprocess.run(
        ["pandoc", str(article), "-t", "plain", "--wrap=none", f"--lua-filter={LUA / 'iasp-semantics.lua'}"],
        cwd=cwd or project, env={**os.environ, "LC_ALL": locale}, capture_output=True, text=True, encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@requires_pandoc
@pytest.mark.parametrize("locale", ["C.UTF-8", "C"])
def test_a_build_inserts_files_from_the_project(project, locale):
    for target, text in ALLOWED.items():
        target = target.format(base=project.parent)
        assert pandoc(project, include(f'path="{target}"'), locale=locale).strip() == text, target


@requires_pandoc
def test_a_build_inserts_nothing_from_outside_the_project(project):
    targets = [target.format(base=project.parent) for target in REFUSED]
    output = pandoc(project, *(include(f'path="{target}"') for target in targets))
    assert "Outside text" not in output
    assert output.count("could not be inserted here") == len(targets)


@requires_pandoc
def test_every_form_of_include_has_the_same_limits(project):
    output = pandoc(
        project,
        include('dir="it\'s parts"'),
        include('path="mixed"'),
        include('dir="mixed" list="names"'),
        include('sequence="parts/one.md, link-in.md"'),
        include('sequence-file="list.txt"'),
        include('path="parts/one.md" mode="code"'),
    )
    for text, times in {"quoted path": 1, "typographic path": 1, "kept from the folder": 1, PART: 4, "linked": 0, "Outside": 0}.items():
        assert output.count(text) == times, text

    output = pandoc(
        project,
        include(f'dir="{project.parent}/project-notes"'),
        include('dir="folder-out"'),
        include('path="../project-notes/"'),
        include('dir="../project-notes" list="names"'),
        include('sequence="../project-notes/note.md,link-out.md"'),
        include('sequence-file="../project-notes/list.txt"'),
        include('path="link-out.md" mode="code"'),
    )
    assert "Outside" not in output and PART not in output
    assert not re.search(r"^\s*-\s+note\b", output, re.MULTILINE)


@requires_pandoc
def test_a_document_outside_the_project_can_include_from_its_own_folder(project):
    directives = [include(f'path="{project}/articles/sibling.md"'), include(f'path="{project}/parts/one.md"')]
    output = pandoc(project, *directives, cwd=project.parent / "project-notes")
    assert "Text beside the article." in output and PART not in output


@requires_pandoc
def test_a_document_in_a_hidden_folder_can_include_from_it(project):
    output = pandoc(project, include('path=".private/note.md"'), name=".private/article.md")
    assert output.strip() == "Outside text."


def test_the_ghost_export_has_the_same_limits(project):
    article = project / "articles" / "article.md"
    for target, text in ALLOWED.items():
        article.write_text(include(f'path="{target.format(base=project.parent)}"'), encoding="utf-8")
        assert GhostExporter(project)._process_file(article).strip() == text, target
    for target in REFUSED:
        target = target.format(base=project.parent)
        article.write_text(include(f'path="{target}"'), encoding="utf-8")
        assert GhostExporter(project)._process_file(article).strip() == f"<!-- include not found: {target} -->"
    article.write_text(include('path="sibling.md"'), encoding="utf-8")
    assert GhostExporter(project)._process_file(article).strip() == "Text beside the article."


def test_the_order_snapshot_lists_only_what_a_build_inserts(project, monkeypatch):
    monkeypatch.setattr(gos, "ROOT", project)
    gos.FILE_INCLUDE_CACHE.clear()

    class Order:
        def label_for(self, rel_path: str) -> str:
            return rel_path

    def node(attrs):
        return gos._build_include_node(gos.IncludeBlock(None, ["include"], attrs, "a.md", 1), project, 1, 2, Order(), set())

    assert [child.path for child in node({"dir": "mixed"}).children] == ["mixed/kept.md"]
    assert [child.path for child in node({"path": "link-in.md"}).children] == ["parts/one.md"]
    for target in REFUSED:
        target = target.format(base=project.parent)
        found = node({"path": target})
        assert found.children == [] and found.note == f"File not found: {target}"
    assert node({"dir": "folder-out"}).note == "Directory not found: folder-out"


def test_a_target_that_is_not_a_path_is_missing(project):
    assert resolve_include("bad\0name.md", project, project) is None
    (project / "loop.md").symlink_to("loop.md")
    assert resolve_include("loop.md", project, project) is None


def test_the_lua_filters_look_files_up_with_pandocs_functions():
    filters = sorted(LUA.rglob("*.lua"))
    assert LUA / "iasp" / "include.lua" in filters
    for path in filters:
        assert not re.search(r"io\.popen|os\.execute", path.read_text(encoding="utf-8")), path.name
