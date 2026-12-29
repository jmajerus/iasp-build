"""Build profiles that extend another, and warnings for metadata that is missing."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from iasp_tooling import build_book
from iasp_tooling.lib import profile_metadata

CHECKOUT = Path(__file__).resolve().parents[1]
CSL = CHECKOUT / "tests" / "fixtures" / "note-style.csl"

requires_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")

BOOK = """\
title: Main
subtitle: Main subtitle
abstract: Main abstract
version: 0.10
nocite: '@*'
csl: style.csl
bibliography: references.bib
link-citations: true
ai-disclosure:
  statement: Written with *some* help.
  placement: copyright
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project whose profiles and metadata a test writes with ``project(...)``."""

    build = tmp_path / "build"
    for name, value in {
        "ROOT": tmp_path,
        "BUILD_DIR": build,
        "ANNEX_OUTPUT_DIR": build / "annexes",
        "BUILD_PROFILES_FILE": tmp_path / "build-profiles.json",
        "METADATA_JSON": tmp_path / "metadata.json",
        "METADATA_YAML": tmp_path / "metadata.yaml",
        "INHERITED_METADATA_JSON": build / "inherited-metadata.json",
        "MERGED_METADATA_JSON": build / "merged-metadata.json",
        "AI_DISCLOSURE_INCLUDE": build / "ai-disclosure.md",
        "BIBLIOGRAPHY_FILES": [tmp_path / "references.bib"],
    }.items():
        monkeypatch.setattr(build_book, name, value)
    # apply_profile() assigns these globals; let monkeypatch restore them.
    for name in (
        "PROFILE", "BOOK_ORDER", "PROFILE_METADATA_FILES", "COVER_IMAGE",
        "EPUB_OUT", "PDF_OUT_SCREEN", "PDF_OUT_PRINT", "DOCX_OUT", "RTF_OUT",
    ):
        monkeypatch.setattr(build_book, name, getattr(build_book, name))
    (tmp_path / "references.bib").write_text("@book{doe2020, title={T}}\n", encoding="utf-8")

    def write(profiles: dict, **metadata: str):
        profiles = {"default": {"metadata": ["book.yaml"]}, **profiles}
        (tmp_path / "build-profiles.json").write_text(json.dumps(profiles), encoding="utf-8")
        for name, text in {"book": BOOK, **metadata}.items():
            (tmp_path / f"{name}.yaml").write_text(text, encoding="utf-8")
        return tmp_path

    return write


def _use(name: str) -> dict:
    """Activate a profile; return its metadata as Pandoc would combine it."""

    build_book.apply_profile(build_book.load_build_profile(name))
    return profile_metadata.load_metadata(build_book.PROFILE_METADATA_FILES)


def _warnings(capsys, root: Path, text: str) -> str:
    page = root / "page.md"
    page.write_text(text, encoding="utf-8")
    capsys.readouterr()
    build_book.warn_missing_metadata([str(page)])
    return capsys.readouterr().out


# ---------------------------------------------------------------------------
# Inheritance
# ---------------------------------------------------------------------------


def test_inherits_settings_but_not_what_identifies_the_book(project):
    project({"annex": {"extends": "default", "metadata": ["annex.yaml"]}}, annex="title: Annex\n")
    metadata = _use("annex")
    assert metadata["title"] == "Annex"
    assert metadata["csl"] == "style.csl"
    assert metadata["bibliography"] == "references.bib"
    assert metadata["link-citations"] is True
    assert not {"subtitle", "abstract", "nocite", "version"} & metadata.keys()


def test_without_extends_nothing_changes(project):
    root = project({"annex": {"metadata": ["annex.yaml"]}}, annex="title: Annex\n")
    assert _use("annex") == {"title": "Annex"}
    assert build_book.PROFILE_METADATA_FILES == [root / "annex.yaml"]
    assert not (root / "build" / "inherited-metadata.json").exists()


def test_own_values_win(project):
    project({"annex": {"extends": "default", "metadata": ["annex.yaml"]}}, annex="csl: other.csl\nnocite: '@doe2020'\n")
    metadata = _use("annex")
    assert metadata["csl"] == "other.csl"
    assert metadata["nocite"] == "@doe2020"


def test_disclosure_placement_can_change_without_repeating_the_statement(project):
    project(
        {"annex": {"extends": "default", "metadata": ["annex.yaml"]}},
        annex="ai-disclosure:\n  placement: titlepage\n",
    )
    assert _use("annex")["ai-disclosure"] == {
        "statement": "Written with *some* help.",
        "placement": "titlepage",
    }


def test_provenance_is_replaced_whole(project):
    project(
        {"annex": {"extends": "default", "metadata": ["annex.yaml"]}},
        book="provenance:\n  collaboration: aiPrimary\n  contributors: [A]\n",
        annex="provenance:\n  contributors: [B]\n",
    )
    assert _use("annex")["provenance"] == {"contributors": ["B"]}


def test_inherit_except_and_log(project, capsys):
    project({"annex": {"extends": "default", "inherit_except": ["link-citations"], "metadata": ["annex.yaml"]}}, annex="title: Annex\n")
    assert "link-citations" not in _use("annex")
    build_book.report_inheritance(build_book.PROFILE)
    out = capsys.readouterr().out
    assert "'annex' extends 'default'" in out
    assert "inherited: ai-disclosure, bibliography, csl" in out
    assert "not inherited: abstract, link-citations, nocite, subtitle, version" in out


def test_chain_and_pdf_page(project):
    project(
        {
            "default": {"metadata": ["book.yaml"], "pdf_page": "a4"},
            "annexes": {"extends": "default", "metadata": ["shared.yaml"]},
            "annex": {"extends": "annexes", "metadata": ["annex.yaml"]},
        },
        shared="title: Shared\nai-disclosure:\n  placement: titlepage\n",
        annex="title: Annex\n",
    )
    metadata = _use("annex")
    assert metadata["title"] == "Annex"
    assert metadata["csl"] == "style.csl"
    assert metadata["ai-disclosure"]["placement"] == "titlepage"
    assert metadata["ai-disclosure"]["statement"] == "Written with *some* help."
    assert build_book.PROFILE.pdf_page == "a4"


def test_output_and_cover_are_not_inherited(project):
    project({"default": {"metadata": ["book.yaml"], "cover": "c.jpg", "output_basename": "Book"}, "annex": {"extends": "default"}})
    profile = build_book.load_build_profile("annex")
    assert profile.cover_image is None
    assert profile.output_basename != "Book"
    assert profile.metadata_files == []


@pytest.mark.parametrize(
    ("profiles", "message"),
    [
        ({"annex": {"extends": "nope"}}, "extends unknown profile 'nope'"),
        ({"annex": {"extends": "b"}, "b": {"extends": "annex"}}, "loop: annex -> b -> annex"),
    ],
)
def test_bad_extends_stops_the_build(project, capsys, profiles, message):
    project(profiles)
    with pytest.raises(SystemExit):
        build_book.load_build_profile("annex")
    assert message in capsys.readouterr().out


def test_unreadable_parent_metadata_stops_the_build(project, capsys):
    project({"annex": {"extends": "default"}}, book="title: [unclosed\n")
    with pytest.raises(SystemExit):
        build_book.load_build_profile("annex")
    assert "cannot inherit metadata" in capsys.readouterr().out


def test_switching_profile_removes_stale_files(project):
    root = project(
        {"annex": {"extends": "default", "metadata": ["annex.yaml"]}},
        annex="ai-disclosure:\n  placement: titlepage\n",
    )
    _use("annex")
    assert (root / "build" / "merged-metadata.json").exists()
    _use("default")
    assert not list((root / "build").glob("*-metadata.json"))


def test_scalars_and_closed_documents_read_as_pandoc_does(tmp_path):
    path = tmp_path / "m.yaml"
    path.write_text("---\nversion: 0.10\ndate: 2026-01-02\nyes-word: yes\nflag: true\nempty:\n---\n", encoding="utf-8")
    assert profile_metadata.load_metadata([path]) == {
        "version": "0.10", "date": "2026-01-02", "yes-word": "yes", "flag": True, "empty": None,
    }


def test_inherited_bibliography_is_not_overridden(project):
    project({"annex": {"extends": "default", "metadata": ["annex.yaml"]}}, annex="title: Annex\n")
    _use("annex")
    cmd: list[str] = []
    build_book.append_metadata_files(cmd)
    assert "--metadata" not in cmd


@pytest.mark.parametrize("files", [["metadata.json", "metadata.yaml"], ["metadata.json"], None])
def test_generated_json_is_not_inherited_from(project, files):
    """metadata.json is rewritten from metadata.yaml only later in the build."""

    default = {} if files is None else {"metadata": files}
    root = project({"default": default, "annex": {"extends": "default"}}, metadata="csl: new.csl\n")
    assert _use("annex") == {"csl": "new.csl"}  # not written yet
    (root / "metadata.json").write_text('{"csl": "old.csl", "removed-key": true}', encoding="utf-8")
    assert _use("annex") == {"csl": "new.csl"}  # out of date


# ---------------------------------------------------------------------------
# Warnings
# ---------------------------------------------------------------------------


def test_warns_about_citations_without_a_style(project, capsys):
    root = project({"annex": {"metadata": ["annex.yaml"]}}, annex="ai-disclosure:\n  placement: none\n")
    _use("annex")
    out = _warnings(capsys, root, "Cited [@doe2020].\n")
    assert "'annex' has citations but no citation style" in out
    assert '"extends": "default"' in out
    assert _warnings(capsys, root, "Mail me@example.org. No citations.\n") == ""
    assert _warnings(capsys, root, "```\n[@doe2020]\n```\n") == ""


def test_warns_when_only_the_book_has_a_disclosure(project, capsys):
    root = project({"annex": {"metadata": ["annex.yaml"]}}, annex="title: Annex\n")
    _use("annex")
    assert "default profile prints an AI disclosure but profile 'annex' has none" in _warnings(capsys, root, "Text.\n")


def test_warns_when_the_book_inherits_its_disclosure(project, capsys):
    root = project(
        {
            "shared": {"metadata": ["book.yaml"]},
            "default": {"extends": "shared"},
            "annex": {"metadata": ["annex.yaml"]},
        },
        annex="title: Annex\n",
    )
    _use("annex")
    assert "default profile prints an AI disclosure but profile 'annex' has none" in _warnings(capsys, root, "Text.\n")


def test_a_broken_default_does_not_stop_an_independent_profile(project, capsys):
    root = project({"default": {"extends": "nope"}, "annex": {"metadata": ["annex.yaml"]}}, annex="title: Annex\n")
    _use("annex")
    assert _warnings(capsys, root, "Text.\n") == ""


@pytest.mark.parametrize(
    ("setting", "name", "content"),
    [
        ("bibliography: other.bib", "other.bib", "@book{roe2021, title={T}}\n"),
        ("bibliography: [missing.bib, other.json]", "other.json", '[{"id": "roe2021"}]'),
        ("bibliography: other.yaml", "other.yaml", "references:\n- id: roe2021\n"),
        ("references:\n- id: roe2021", None, None),
    ],
)
def test_style_warning_uses_the_profiles_own_bibliography(project, capsys, setting, name, content):
    root = project(
        {"default": {"metadata": ["book.yaml"]}, "annex": {"extends": "default"}},
        book=setting + "\n",
    )
    (root / "references.bib").unlink()
    if name:
        (root / name).write_text(content, encoding="utf-8")
    _use("annex")
    assert "'annex' has citations but no citation style" in _warnings(capsys, root, "Cited [@roe2021].\n")
    assert _warnings(capsys, root, "Follow @handle.\n") == ""


def test_placement_none_is_a_deliberate_choice(project, capsys):
    root = project({"annex": {"metadata": ["annex.yaml"]}}, annex="ai-disclosure:\n  placement: none\n")
    _use("annex")
    assert _warnings(capsys, root, "Text.\n") == ""


def test_warns_when_an_inherited_copyright_disclosure_has_no_page(project, capsys):
    root = project({"annex": {"extends": "default", "metadata": ["annex.yaml"]}}, annex="title: Annex\n")
    _use("annex")
    assert "no page in this build includes build/ai-disclosure.md" in _warnings(capsys, root, "Text.\n")
    include = '::: {.include path="build/ai-disclosure.md"}\n:::\n'
    assert _warnings(capsys, root, include) == ""
    (root / "inner.md").write_text(include, encoding="utf-8")
    assert _warnings(capsys, root, '::: {.include file="inner.md"}\n:::\n') == ""


def test_complete_profiles_are_silent(project, capsys):
    root = project(
        {"annex": {"extends": "default", "metadata": ["annex.yaml"]}},
        annex="ai-disclosure:\n  placement: titlepage\n",
    )
    _use("annex")
    assert _warnings(capsys, root, "Cited [@doe2020].\n") == ""


# ---------------------------------------------------------------------------
# End to end
# ---------------------------------------------------------------------------


@requires_pandoc
def test_annex_epub_gets_the_books_footnotes_and_disclosure(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    shutil.copy(CSL, root / "style.csl")
    (root / "iasp-config.yaml").write_text("toc:\n  enabled: false\n", encoding="utf-8")
    (root / "references.bib").write_text("@book{doe2020, title={Cited Title}, author={Doe, Jane}, year={2020}}\n", encoding="utf-8")
    (root / "metadata.yaml").write_text(BOOK + "lang: en-US\n", encoding="utf-8")
    (root / "annex.yaml").write_text("title: Annex\nai-disclosure:\n  placement: titlepage\n", encoding="utf-8")
    (root / "annex.md").write_text("# Intro\n\nClaim.[@doe2020]\n", encoding="utf-8")
    (root / "annex-order.txt").write_text("annex.md\n", encoding="utf-8")
    (root / "build-profiles.json").write_text(
        json.dumps(
            {
                "default": {"order_file": "annex-order.txt", "metadata": ["metadata.yaml"]},
                "annex": {
                    "extends": "default",
                    "order_file": "annex-order.txt",
                    "metadata": ["annex.yaml"],
                    "output_basename": "annex",
                },
            }
        ),
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k not in {"IASP_CONFIG_PATH", "BUILD_PROFILE"}}
    env |= {"PYTHONPATH": str(CHECKOUT), "SKIP_EPUBCHECK": "1"}
    result = subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(root), "--profile", "annex", "epub"],
        cwd=root, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Warning: profile" not in result.stdout

    with ZipFile(root / "build" / "annexes" / "annex.epub") as zf:
        pages = {n: zf.read(n).decode("utf-8") for n in zf.namelist() if n.endswith(".xhtml")}
    title = next(text for name, text in pages.items() if name.endswith("title_page.xhtml"))
    body = "".join(pages.values())
    assert '<div class="ai-disclosure">' in title
    assert "Written with <em>some</em> help." in title
    assert "Main subtitle" not in body
    assert 'epub:type="noteref"' in body
