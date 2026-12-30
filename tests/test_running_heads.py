"""Running heads set with data-running-head, and where they start and stop."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CHECKOUT = Path(__file__).resolve().parents[1]
LUA_DIR = CHECKOUT / "iasp_tooling" / "lua"

requires_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")
requires_pdf_tools = pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("pandoc", "xelatex", "pdftotext")),
    reason="Pandoc, XeLaTeX and pdftotext are required",
)


def _latex(source: str) -> str:
    """Run the two filters in the order the builder uses."""

    cmd = ["pandoc", "--from=markdown", "--to=latex", "--top-level-division=chapter"]
    for name in ("iasp-semantics.lua", "running_headers.lua"):
        cmd += ["--lua-filter", str(LUA_DIR / name)]
    return subprocess.run(cmd, input=source, check=True, capture_output=True, text=True).stdout


@requires_pandoc
@pytest.mark.parametrize(("classes", "env"), [(".frontmatter .toc", "tocblock"), (".bridge", "bridgeheadblock")])
def test_label_survives_blocks_that_become_environments(classes, env):
    latex = _latex(f'::: {{{classes} data-running-head="Contents & More"}}\n# Heading\n\nText.\n:::\n')
    order = [
        latex.index(part)
        for part in (f"\\begin{{{env}}}", "Heading", "\\iaspSetRunningHeadNow{Contents \\& More}", "Text.",
                     f"\\end{{{env}}}", "\\iaspClearRunningHead")
    ]
    assert order == sorted(order)


@requires_pandoc
def test_persist_is_kept_and_unlabelled_blocks_are_unchanged():
    latex = _latex('::: {.toc data-running-head="Contents" data-running-head-persist="true"}\n# H\n:::\n')
    assert "\\iaspSetRunningHeadNow{Contents}" in latex
    assert "\\iaspClearRunningHead" not in latex
    assert "RunningHead" not in _latex("::: {.toc}\n# H\n:::\n")


@requires_pandoc
def test_block_inside_a_chapter_brings_the_earlier_head_back():
    latex = _latex('::: {.bridge data-running-head="Mid"}\n## Section\n\nText.\n:::\n')
    order = [
        latex.index(part)
        for part in ("\\iaspSaveRunningHead", "\\begin{bridgeheadblock}", "Section", "\\iaspSetRunningHeadNow{Mid}",
                     "\\end{bridgeheadblock}", "\\iaspRestoreRunningHead")
    ]
    assert order == sorted(order)
    assert "\\iaspClearRunningHead" not in latex


FILLER = "".join(f"Paragraph {i}.\n\n" for i in range(60))  # more than one page

PAGES = {
    "part": "::: {.part}\n# Part One\n:::\n",
    "toc": f'::: {{.frontmatter .toc data-running-head="Contents label"}}\n# CONTENTS\n\n{FILLER}TOC-END\n:::\n',
    "after": f"## After Contents\n\nAFTER-START\n\n{FILLER}AFTER-END\n",
    "appendix": f"::: {{.appendix}}\n# Appendix One\n\nAPPENDIX-START\n\n{FILLER}:::\n",
    "part2": "::: {.part}\n# Part Two\n:::\n",
    "toc2": f'::: {{.frontmatter .toc data-running-head="Second label"}}\n# CONTENTS TWO\n\n{FILLER}TOC2-END\n:::\n',
    "after2": f"## After Two\n\n{FILLER}AFTER2-END\n",
    "last": "# Last Chapter\n\nLAST-START\n",
}


class Pages:
    """The built PDF's pages, found by a marker in their text."""

    def __init__(self, root: Path, sources: dict[str, str], scope: str):
        for name, text in sources.items():
            (root / f"{name}.md").write_text(text, encoding="utf-8")
        (root / "book-order.txt").write_text("".join(f"{name}.md\n" for name in sources), encoding="utf-8")
        (root / "metadata.yaml").write_text(
            "title: T\nlang: en-US\ndocumentclass: book\nclassoption: [oneside]\n", encoding="utf-8"
        )
        (root / "iasp-config.yaml").write_text(
            "toc:\n  enabled: false\nlayout:\n  running_headers:\n    body: true\n    appendices: true\n"
            f"    scope: {scope}\n    appendix_scope: chapter\n",
            encoding="utf-8",
        )
        env = {k: v for k, v in os.environ.items() if k not in {"IASP_CONFIG_PATH", "BUILD_PROFILE"}}
        result = subprocess.run(
            [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(root), "pdf"],
            cwd=root, env=env | {"PYTHONPATH": str(CHECKOUT)}, capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        pdf = next((root / "build").glob("*.pdf"))
        text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], check=True, capture_output=True, text=True).stdout
        self.pages = text.split("\f")

    def page(self, marker: str) -> int:
        return next(i for i, content in enumerate(self.pages) if marker in content)

    def head(self, number: int) -> str:
        return next((line.strip() for line in self.pages[number].splitlines() if line.strip()), "")


@requires_pdf_tools
def test_each_page_shows_its_own_head(tmp_path):
    built = Pages(tmp_path, PAGES, scope="part")
    page, head = built.page, built.head

    # Before the appendices, heads name the part.
    start, end = page("CONTENTS"), page("TOC-END")
    assert end > start
    assert {head(n) for n in range(start, end + 1)} == {"Contents label"}
    # The rest of the part, up to the page before the first appendix.
    assert end < page("AFTER-END") == page("APPENDIX-START") - 1
    assert {head(n) for n in range(end + 1, page("AFTER-END") + 1)} == {"Part One"}

    # From the first appendix on, heads name the chapter.
    assert head(page("APPENDIX-START")) == "Appendix One"
    start, end = page("CONTENTS TWO"), page("TOC2-END")
    assert {head(n) for n in range(start, end + 1)} == {"Second label"}
    # No chapter follows the contents yet, so the part is named instead.
    assert head(page("AFTER2-END")) == "Part Two"
    assert head(page("LAST-START")) == "Last Chapter"


def _labelled_block(name: str) -> str:
    return (
        f'::: {{.bridge data-running-head="{name} label"}}\n## {name} section\n\n{FILLER}{name}-BLOCK-END\n:::\n\n'
        f"{FILLER}{name}-AFTER-END\n"
    )


@requires_pdf_tools
@pytest.mark.parametrize(("scope", "body_head"), [("chapter", "Chapter One"), ("part", "Part One")])
def test_heads_return_after_a_block_inside_a_chapter(tmp_path, scope, body_head):
    built = Pages(tmp_path, {
        "part": "::: {.part}\n# Part One\n:::\n",
        "toc": f'::: {{.frontmatter .toc data-running-head="Contents label"}}\n# CONTENTS\n\n{FILLER}\n:::\n\n{FILLER}TOC-AFTER-END\n',
        "chapter": f"# Chapter One\n\n{FILLER}\n" + _labelled_block("Body"),
        "appendix": f"::: {{.appendix}}\n# Appendix One\n\n{FILLER}\n:::\n\n" + _labelled_block("Appendix"),
    }, scope=scope)

    # The contents started a chapter of its own, so the part is named after it.
    assert built.head(built.page("TOC-AFTER-END")) == "Part One"
    for name, expected in (("Body", body_head), ("Appendix", "Appendix One")):
        end = built.page(f"{name}-BLOCK-END")
        after = built.page(f"{name}-AFTER-END")
        assert after > end
        assert built.head(end) == f"{name} label"
        assert {built.head(n) for n in range(end + 1, after + 1)} == {expected}
