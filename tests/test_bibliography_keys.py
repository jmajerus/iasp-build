"""The pre-Pandoc citation check accepts BibLaTeX `ids` aliases, as citeproc does."""

from __future__ import annotations

import pytest

from iasp_tooling import build_book

BIB = """\
@book{taylor1979liberty,
  title = {What's Wrong with Negative Liberty},
  author = {Taylor, Charles},
  year = 1979,
  ids = {oldkey1979, older:key}
}

@article{smith2001word,
  title = {A title that mentions ids = {notakey} inline},
  IDS = "smithold"
}
"""


@pytest.fixture
def bib(tmp_path):
    path = tmp_path / "references.bib"
    path.write_text(BIB, encoding="utf-8")
    return path


def test_collects_entry_keys_and_ids_aliases(bib):
    assert build_book.bibliography_file_keys(bib) == {
        "taylor1979liberty",
        "oldkey1979",
        "older:key",
        "smith2001word",
        "smithold",
    }


def test_one_line_entries_and_non_entries():
    text = """\
@comment{ notes about @book{commentkey, ids = {notakey}} }
@string{pub = {Oxford}}
@book{compact2020, ids = {compactold}, title = {One, line}}
@misc(paren2021, ids = "parenold", note = {see @fake{x}})
"""
    assert build_book.bibliography_keys_from_text(text) == {
        "compact2020",
        "compactold",
        "paren2021",
        "parenold",
    }


def test_quoted_values_do_not_end_entries():
    text = """\
@article(parenq, title = "A parenthesized title (draft)", ids = {oldparen})
@article{braceq, title = "Quoted {\\"}brace{\\"} and {a} text", ids = {oldbrace}}
@book{after, title = {x}}
"""
    assert build_book.bibliography_keys_from_text(text) == {
        "parenq",
        "oldparen",
        "braceq",
        "oldbrace",
        "after",
    }


def test_old_key_passes_and_unknown_key_fails(bib, tmp_path, monkeypatch):
    monkeypatch.setattr(build_book, "ROOT", tmp_path)
    metadata = tmp_path / "metadata.yaml"
    metadata.write_text(f"bibliography: {bib.name}\n", encoding="utf-8")
    monkeypatch.setattr(build_book, "PROFILE_METADATA_FILES", [metadata])
    chapter = tmp_path / "ch.md"
    chapter.write_text("Old [@oldkey1979, p. 3], new [@taylor1979liberty].\n", encoding="utf-8")
    build_book.verify_citations([str(chapter)])

    chapter.write_text("Gone [@gone1999].\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        build_book.verify_citations([str(chapter)])
