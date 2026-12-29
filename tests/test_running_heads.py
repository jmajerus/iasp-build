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


@requires_pdf_tools
def test_each_page_shows_its_own_head(tmp_path):
    for name, text in PAGES.items():
        (tmp_path / f"{name}.md").write_text(text, encoding="utf-8")
    (tmp_path / "book-order.txt").write_text("".join(f"{name}.md\n" for name in PAGES), encoding="utf-8")
    (tmp_path / "metadata.yaml").write_text("title: T\nlang: en-US\ndocumentclass: book\nclassoption: [oneside]\n", encoding="utf-8")
    (tmp_path / "iasp-config.yaml").write_text(
        "toc:\n  enabled: false\nlayout:\n  running_headers:\n    body: true\n    appendices: true\n"
        "    scope: part\n    appendix_scope: chapter\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k not in {"IASP_CONFIG_PATH", "BUILD_PROFILE"}}
    result = subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(tmp_path), "pdf"],
        cwd=tmp_path, env=env | {"PYTHONPATH": str(CHECKOUT)}, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    pdf = next((tmp_path / "build").glob("*.pdf"))
    text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], check=True, capture_output=True, text=True).stdout
    pages = text.split("\f")

    def page(marker: str) -> int:
        return next(i for i, content in enumerate(pages) if marker in content)

    def head(number: int) -> str:
        return next((line.strip() for line in pages[number].splitlines() if line.strip()), "")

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
