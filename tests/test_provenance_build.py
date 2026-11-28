"""Build integration of `provenance` metadata (warnings, credit line, precedence)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

CHECKOUT = Path(__file__).resolve().parents[1]
requires_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")

PROVENANCE = """\
author: ["John Majerus"]
provenance:
  collaboration: humanPrimary
  contributors:
    - "John Majerus"
    - { name: "Claude", model: "Claude Opus 5.5" }
    - "Codex (gpt-6-sol)"
    - { name: "Muse", model: "Muse Spark 2.0" }
    - { name: "Codex", model: "Imaginary Model 9" }
"""


def _project(root: Path, metadata: str) -> None:
    (root / "chapters").mkdir(parents=True)
    (root / "iasp-config.yaml").write_text("toc:\n  enabled: false\n", encoding="utf-8")
    (root / "metadata.yaml").write_text('title: "T"\nlang: en-US\n' + metadata, encoding="utf-8")
    (root / "chapters" / "ch1.md").write_text(
        '# Chapter\n\nBody.\n\n::: {.include path="build/ai-disclosure.md"}\n:::\n', encoding="utf-8"
    )
    (root / "book-order.txt").write_text("chapters/ch1.md\n", encoding="utf-8")


def _build(root: Path) -> str:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(CHECKOUT)
    env["SKIP_EPUBCHECK"] = "1"
    env.pop("IASP_CONFIG_PATH", None)
    env.pop("BUILD_PROFILE", None)
    result = subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(root), "epub"],
        cwd=root, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def _epub(root: Path) -> tuple[str, str]:
    with ZipFile(root / "build" / "manuscript.epub") as zf:
        names = zf.namelist()
        title = zf.read(next(n for n in names if n.endswith("title_page.xhtml"))).decode("utf-8")
        body = "".join(
            zf.read(n).decode("utf-8") for n in names if n.endswith(".xhtml") and "title_page" not in n
        )
    return title, body


@requires_pandoc
def test_credit_line_fills_titlepage_and_warnings_are_logged(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE + "ai-disclosure:\n  placement: titlepage\n")
    log = _build(root)

    assert "-- Provenance vocabulary: generative-systems v" in log
    assert '[unknownModel] contributor "Codex" model "Imaginary Model 9"' in log
    assert '"Muse Spark 2.0"' not in log  # a local overlay exception since overlay rev 2
    title, _body = _epub(root)
    assert '<div class="ai-disclosure">' in title
    assert "By Claude (Opus 5.5), Codex (GPT-6 Sol), Muse (Spark 2.0), and Codex (Imaginary Model 9), with editorial direction by John Majerus" in title


@requires_pandoc
def test_statement_wins_over_credit_line(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE + "ai-disclosure:\n  placement: copyright\n  statement: \"HAND-WRITTEN STATEMENT\"\n")
    _build(root)
    _title, body = _epub(root)
    assert "HAND-WRITTEN STATEMENT" in body
    assert "editorial direction" not in body


@requires_pandoc
def test_unlisted_silences_warning_and_validation_errors_are_logged(tmp_path):
    root = tmp_path / "p"
    metadata = PROVENANCE.replace('model: "Imaginary Model 9" }', 'model: "Imaginary Model 9", unlisted: true }')
    metadata = metadata.replace("humanPrimary", "ai")
    _project(root, metadata)
    log = _build(root)
    assert "[unknownModel]" not in log
    assert "[aiWithHuman]" in log


@requires_pandoc
def test_no_provenance_means_no_provenance_output(tmp_path):
    root = tmp_path / "p"
    _project(root, "author: [\"John Majerus\"]\n")
    log = _build(root)
    assert "-- Provenance" not in log and "provenance [" not in log
    title, body = _epub(root)
    assert "ai-disclosure" not in title and "ai-disclosure" not in body
