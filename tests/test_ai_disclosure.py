"""Tests for the statement-only `ai-disclosure` metadata key."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from iasp_tooling.scripts.ghost_export import GhostExporter

CHECKOUT = Path(__file__).resolve().parents[1]
FRAGMENT_FILTER = CHECKOUT / "iasp_tooling" / "lua" / "titlepage_notice.lua"

requires_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")

STATEMENT = (
    "  statement: |\n"
    "    Drafting was *assisted* by AI; see [policy](https://example.org/ai).\n"
    "    The author reviewed all text.\n"
)


def _render(tmp_path: Path, metadata: str, writer: str, *extra: str) -> subprocess.CompletedProcess[str]:
    meta_file = tmp_path / "meta.yaml"
    meta_file.write_text(metadata, encoding="utf-8")
    cmd = ["pandoc", "--from=markdown", f"--to={writer}", "--wrap=none", "--metadata-file", str(meta_file)]
    cmd += ["--metadata", "iasp-fragment-source=ai-disclosure"]
    for item in extra:
        cmd += ["--metadata", item]
    cmd += ["--lua-filter", str(FRAGMENT_FILTER)]
    return subprocess.run(cmd, input="", capture_output=True, text=True, check=False)


# ---------------------------------------------------------------------------
# Lua resolution
# ---------------------------------------------------------------------------


@requires_pandoc
def test_statement_keeps_formatting_and_links(tmp_path):
    result = _render(tmp_path, "ai-disclosure:\n" + STATEMENT, "html5")
    assert result.returncode == 0, result.stderr
    assert "<em>assisted</em>" in result.stdout
    assert '<a href="https://example.org/ai">policy</a>' in result.stdout


@requires_pandoc
@pytest.mark.parametrize(
    ("placement_line", "wanted", "renders"),
    [
        ("", "copyright", False),  # default placement is none
        ("", "any", True),
        ("  placement: copyright\n", "copyright", True),
        ("  placement: copyright\n", "titlepage", False),
        ("  placement: TitlePage\n", "titlepage", True),
    ],
)
def test_placement_selects_where_statement_renders(tmp_path, placement_line, wanted, renders):
    metadata = "ai-disclosure:\n" + STATEMENT + placement_line
    result = _render(tmp_path, metadata, "plain", f"iasp-fragment-placement={wanted}")
    assert result.returncode == 0, result.stderr
    assert ("reviewed all text" in result.stdout) is renders


@requires_pandoc
def test_unknown_placement_warns_and_prints_nowhere(tmp_path):
    metadata = "ai-disclosure:\n" + STATEMENT + "  placement: footer\n"
    for wanted in ("copyright", "titlepage"):
        result = _render(tmp_path, metadata, "plain", f"iasp-fragment-placement={wanted}")
        assert result.stdout.strip() == ""
        assert "unknown placement 'footer'" in result.stderr


@requires_pandoc
def test_bare_string_is_a_statement_with_no_placement(tmp_path):
    metadata = 'ai-disclosure: "Assisted by AI."\n'
    assert "Assisted by AI." in _render(tmp_path, metadata, "plain").stdout
    assert _render(tmp_path, metadata, "plain", "iasp-fragment-placement=titlepage").stdout.strip() == ""


@requires_pandoc
@pytest.mark.parametrize("metadata", ["title: X\n", "ai-disclosure:\n  placement: titlepage\n"])
def test_missing_statement_renders_nothing(tmp_path, metadata):
    result = _render(tmp_path, metadata, "plain")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


@requires_pandoc
def test_titlepage_notice_source_is_unchanged_by_ai_disclosure(tmp_path):
    meta_file = tmp_path / "meta.yaml"
    meta_file.write_text("ai-disclosure:\n" + STATEMENT + "  placement: titlepage\n", encoding="utf-8")
    result = subprocess.run(
        ["pandoc", "--from=markdown", "--to=plain", "--metadata-file", str(meta_file), "--lua-filter", str(FRAGMENT_FILTER)],
        input="",
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == ""


# ---------------------------------------------------------------------------
# Ghost article export
# ---------------------------------------------------------------------------


def _article(tmp_path: Path, sidecar: dict) -> Path:
    article = tmp_path / "articles" / "example.md"
    article.parent.mkdir(parents=True, exist_ok=True)
    article.write_text("::: {.article}\n\nBody text.\n\n:::\n", encoding="utf-8")
    article.with_suffix(".ai.json").write_text(json.dumps(sidecar), encoding="utf-8")
    return article


def test_ghost_export_prefers_statement_over_turn_template(tmp_path):
    article = _article(
        tmp_path,
        {
            "turns": 7,
            "ai_disclosure": "AI Disclosure: {turns}-turn session.",
            "technical_note": "Technical Note: built with a pipeline.",
            "ai-disclosure": {"statement": "AI assistants helped draft this; the author reviewed it."},
        },
    )
    rendered = GhostExporter(tmp_path)._render_document(article)
    assert "AI assistants helped draft this; the author reviewed it." in rendered
    assert "7-turn session" not in rendered
    assert "Technical Note: built with a pipeline." in rendered


def test_ghost_export_without_statement_keeps_legacy_behaviour(tmp_path):
    article = _article(tmp_path, {"turns": 3, "ai_disclosure": "AI Disclosure: {turns}-turn session."})
    rendered = GhostExporter(tmp_path)._render_document(article)
    assert "AI Disclosure: 3-turn session." in rendered


# ---------------------------------------------------------------------------
# End-to-end builds
# ---------------------------------------------------------------------------


def _write_project(root: Path, *, main_disclosure: str | None, annex_disclosure: str | None) -> None:
    (root / "front").mkdir(parents=True)
    (root / "annexes" / "annex1").mkdir(parents=True)
    (root / "iasp-config.yaml").write_text("toc:\n  enabled: false\n", encoding="utf-8")
    (root / "metadata.yaml").write_text(
        'title: "Main"\nlang: en-US\n' + (main_disclosure or ""), encoding="utf-8"
    )
    (root / "annexes" / "annex1" / "annex1-metadata.yaml").write_text(
        'title: "Annex"\nlang: en-US\nbibliography: []\n' + (annex_disclosure or ""), encoding="utf-8"
    )
    (root / "build-profiles.json").write_text(
        json.dumps(
            {
                "default": {"order_file": "book-order.txt", "metadata": ["metadata.yaml"]},
                "annex1": {
                    "order_file": "annexes/annex1/book-order.txt",
                    "metadata": ["annexes/annex1/annex1-metadata.yaml"],
                    "output_basename": "annex1",
                },
            }
        ),
        encoding="utf-8",
    )
    (root / "front" / "copyright.md").write_text(
        '# Copyright\n\nCOPYRIGHT-PAGE\n\n::: {.include path="build/ai-disclosure.md"}\n:::\n',
        encoding="utf-8",
    )
    (root / "annexes" / "annex1" / "intro.md").write_text(
        "# Annex Intro\n\nAnnex body.\n\n::: {.include path=\"build/ai-disclosure.md\"}\n:::\n",
        encoding="utf-8",
    )
    (root / "book-order.txt").write_text("front/copyright.md\nannexes/annex1/intro.md\n", encoding="utf-8")
    (root / "annexes" / "annex1" / "book-order.txt").write_text("annexes/annex1/intro.md\n", encoding="utf-8")


def _build(root: Path, profile: str) -> str:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(CHECKOUT)
    env["SKIP_EPUBCHECK"] = "1"
    env.pop("IASP_CONFIG_PATH", None)
    env.pop("BUILD_PROFILE", None)
    result = subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(root), "--profile", profile, "epub"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def _epub(path: Path) -> tuple[str, str]:
    with ZipFile(path) as zf:
        names = zf.namelist()
        title = zf.read(next(n for n in names if n.endswith("title_page.xhtml"))).decode("utf-8")
        body = "".join(
            zf.read(n).decode("utf-8") for n in names if n.endswith(".xhtml") and not n.endswith("title_page.xhtml")
        )
    return title, body


@requires_pandoc
def test_copyright_and_titlepage_placements_end_to_end(tmp_path):
    root = tmp_path / "project"
    _write_project(
        root,
        main_disclosure="ai-disclosure:\n" + STATEMENT + "  placement: copyright\n",
        annex_disclosure="ai-disclosure:\n" + STATEMENT + "  placement: titlepage\n",
    )

    _build(root, "default")
    title, body = _epub(root / "build" / "manuscript.epub")
    assert 'class="ai-disclosure"' not in title
    assert "COPYRIGHT-PAGE" in body
    assert '<div class="ai-disclosure">' in body
    assert '<a href="https://example.org/ai">policy</a>' in body
    # No files are written next to the outputs.
    written = [p.name for p in (root / "build").rglob("*ai-disclosure*")]
    assert written == ["ai-disclosure.md"]

    # The annex places its statement on the title page; the shared include
    # renders empty instead of an error.
    _build(root, "annex1")
    title, body = _epub(root / "build" / "annexes" / "annex1.epub")
    assert '<div class="ai-disclosure">' in title
    assert "ai-disclosure" not in body
    assert "could not be" not in body
    assert (root / "build" / "ai-disclosure.md").read_text(encoding="utf-8") == ""
    assert not any("ai-disclosure" in p.name for p in (root / "build" / "annexes").iterdir())


@requires_pandoc
def test_placeholders_expand_in_both_placements(tmp_path):
    """The two placements take different routes: a fragment, and an included page."""

    disclosure = 'ai-disclosure:\n  statement: "Build {{meta:build-number}}, {{meta:missing}}."\n  placement: %s\n'
    root = tmp_path / "project"
    _write_project(root, main_disclosure=disclosure % "copyright", annex_disclosure=disclosure % "titlepage")

    def expected() -> str:
        metadata = json.loads((root / "build" / "build-metadata.json").read_text(encoding="utf-8"))
        return f"Build {metadata['build-number']}, {{{{meta:missing}}}}."

    _build(root, "default")
    _title, body = _epub(root / "build" / "manuscript.epub")
    assert expected() in body

    _build(root, "annex1")
    title, _body = _epub(root / "build" / "annexes" / "annex1.epub")
    assert expected() in title


@requires_pandoc
def test_absent_key_changes_nothing(tmp_path):
    root = tmp_path / "project"
    _write_project(root, main_disclosure=None, annex_disclosure=None)

    log = _build(root, "default")
    title, body = _epub(root / "build" / "manuscript.epub")
    assert "ai-disclosure" not in title and "ai-disclosure" not in body
    assert "could not be" not in body
    assert "ai-disclosure" not in log
