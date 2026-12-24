"""Class names with a hyphen, and terms with more than one class name, through the Lua filter and the Ghost export."""

import shutil
import subprocess

import pytest

from iasp_tooling.paths import TOOLING_ROOT
from iasp_tooling.scripts.ghost_export import BRIDGE_STYLE, VARIANT_STYLES, GhostExporter

FILTER = TOOLING_ROOT / "lua" / "iasp-semantics.lua"
needs_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required for the Lua filter")


def render(classes, to, lua_filter=FILTER, *args):
    result = subprocess.run(
        ["pandoc", "-f", "markdown", "-t", to, "--lua-filter", str(lua_filter), *args],
        input=f"::: {{{classes}}}\nText.\n:::\n",
        text=True,
        capture_output=True,
        check=True,
    )
    return result.stdout


@needs_pandoc
@pytest.mark.parametrize(
    "preferred, other",
    [(".front-matter", ".frontmatter"), (".back-matter", ".backmatter"), (".endnotes", ".footnotes")],
)
def test_both_class_names_get_the_same_semantics(preferred, other):
    html = render(preferred, "html5")
    assert "epub:type=" in html
    assert html.replace(preferred[1:], other[1:], 1) == render(other, "html5")


@needs_pandoc
@pytest.mark.parametrize("classes", [".front-matter", ".frontmatter", ".back-matter", ".backmatter"])
def test_article_builds_leave_out_front_and_back_matter(classes):
    assert "Text." in render(classes, "html5")
    assert "Text." not in render(classes, "html5", FILTER, "--metadata=article-build:true")


@needs_pandoc
def test_insight_major_prints_alike_in_both_spellings():
    latex = render(".note .insight-major", "latex")
    assert r"\notevariantinsightmajor" in latex
    assert latex == render(".note .insight .major", "latex")


@needs_pandoc
def test_a_note_style_with_a_hyphen_is_found(tmp_path):
    """A NOTE_VARIANT_CONFIG entry is all a hyphenated note style needs; the filter used to skip such names."""
    lua = tmp_path / "lua"
    shutil.copytree(TOOLING_ROOT / "lua", lua)
    source = (lua / "iasp-semantics.lua").read_text(encoding="utf-8")
    entry = 'local NOTE_VARIANT_CONFIG = {\n'
    assert source.count(entry) == 1
    (lua / "iasp-semantics.lua").write_text(
        source.replace(entry, entry + '  ["two-words"] = { env = "noteboxtwowords" },\n'), encoding="utf-8"
    )
    latex = render(".note .two-words", "latex", lua / "iasp-semantics.lua")
    assert r"\begin{noteboxtwowords}" in latex
    assert r"\notevariant{two-words}" in latex


@needs_pandoc
@pytest.mark.parametrize("classes", [".note .bridge", ".bridge .note"])
def test_note_and_bridge_print_as_a_bridge(classes):
    latex = render(classes, "latex")
    assert r"\begin{bridgeheadblock}" in latex
    assert "notebox" not in latex and r"\notevariant" not in latex


def test_ghost_export_reads_the_same_class_names(tmp_path):
    def export(classes):
        source = tmp_path / "article.md"
        source.write_text(f"::: {{{classes}}}\nText.\n:::\n", encoding="utf-8")
        return GhostExporter(tmp_path)._process_file(source)

    assert VARIANT_STYLES["insight-major"]["bg"] in export(".note .insight-major")
    assert export(".note .insight-major") == export(".note .insight .major")
    assert BRIDGE_STYLE["bg"] in export(".note .bridge")
    assert export(".note .bridge") == export(".bridge .note")
    # orientation is a label of navigation, not a class name, so it gets the default note style.
    assert VARIANT_STYLES["navigation"]["bg"] in export(".note .navigation")
    assert VARIANT_STYLES["navigation"]["bg"] not in export(".note .orientation")
    assert VARIANT_STYLES["insight"]["bg"] in export(".note .orientation")
