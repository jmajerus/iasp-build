"""Tests for the Ghost-style Markdown article exporter."""

from __future__ import annotations

import re
import json
from pathlib import Path
import sys

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from iasp_tooling import build_book
from iasp_tooling.scripts.ghost_export import GhostExporter, rewrite_bracketed_spans


def test_export_expands_includes_and_renders_epigraph_as_blockquote(tmp_path):
    article_dir = tmp_path / "articles"
    notes_dir = tmp_path / "notes"
    article_dir.mkdir(parents=True, exist_ok=True)
    notes_dir.mkdir(parents=True, exist_ok=True)

    (notes_dir / "snippet.md").write_text("Included *Markdown* text.", encoding="utf-8")

    article = article_dir / "example.md"
    article.write_text(
        """
::: {.article}

Intro paragraph.

::: {.include path="notes/snippet.md"}
:::

::: {.epigraph}
*He suffered ever the same unceasing agonies.*

— Leo Tolstoy
:::

:::
""".strip(),
        encoding="utf-8",
    )

    exporter = GhostExporter(tmp_path)
    rendered = exporter._process_file(article)

    assert "Intro paragraph." in rendered
    assert "Included *Markdown* text." in rendered
    assert "> *He suffered ever the same unceasing agonies.*" in rendered
    assert "> — Leo Tolstoy" in rendered


def test_export_injects_ai_disclosure_metadata_before_works_cited(tmp_path):
    article = tmp_path / "articles" / "example.md"
    article.parent.mkdir(parents=True, exist_ok=True)
    article.write_text(
        """
::: {.article}

Body text.

## Works Cited

Reference body.

:::
""".strip(),
        encoding="utf-8",
    )

    sidecar = article.with_suffix(".ai.json")
    sidecar.write_text(
        json.dumps(
            {
                "turns": 7,
                "ai_disclosure": "AI Disclosure: This text was generated via a {turns}-turn drafting session with Claude Sonnet.",
                "technical_note": "Technical Note: This article was published via a custom automated build pipeline co-engineered with ChatGPT.",
            }
        ),
        encoding="utf-8",
    )

    exporter = GhostExporter(tmp_path)
    rendered = exporter._render_document(article)

    assert "AI Disclosure: This text was generated via a 7-turn drafting session with Claude Sonnet." in rendered
    assert "Technical Note: This article was published via a custom automated build pipeline co-engineered with ChatGPT." in rendered
    assert "AI DISCLOSURE" in rendered
    assert "<div style=\"background-color" in rendered

    disclosure_index = rendered.index("AI Disclosure:")
    works_cited_index = rendered.index("## Works Cited")
    assert disclosure_index < works_cited_index


def test_export_does_not_duplicate_existing_disclosures(tmp_path):
    article = tmp_path / "articles" / "example.md"
    article.parent.mkdir(parents=True, exist_ok=True)
    article.write_text(
        """
::: {.article}

AI Disclosure: Existing line from source.
Technical Note: Existing note from source.

## Works Cited

Reference body.

:::
""".strip(),
        encoding="utf-8",
    )

    sidecar = article.with_suffix(".ai.json")
    sidecar.write_text(
        json.dumps(
            {
                "turns": 42,
                "ai_disclosure": "AI Disclosure: This text was generated via a {turns}-turn drafting session with Claude Sonnet.",
                "technical_note": "Technical Note: This article was published via a custom automated build pipeline co-engineered with ChatGPT.",
            }
        ),
        encoding="utf-8",
    )

    exporter = GhostExporter(tmp_path)
    rendered = exporter._render_document(article)

    assert rendered.count("AI Disclosure:") == 1
    assert rendered.count("Technical Note:") == 1


def test_export_supports_fuzzy_turn_placeholders(tmp_path):
    article = tmp_path / "articles" / "example.md"
    article.parent.mkdir(parents=True, exist_ok=True)
    article.write_text(
        """
::: {.article}

Body text.

## Works Cited

Reference body.

:::
""".strip(),
        encoding="utf-8",
    )

    sidecar = article.with_suffix(".ai.json")
    sidecar.write_text(
        json.dumps(
            {
                "turns": 12,
                "turns_fuzzy_min": 10,
                "turns_fuzzy_max": 18,
                "ai_disclosure": "AI Disclosure: This text was generated via approximately {turns_fuzzy} turns (exact-log baseline {turns_exact}).",
                "technical_note": "Technical Note: This article was published via a custom automated build pipeline co-engineered with ChatGPT.",
            }
        ),
        encoding="utf-8",
    )

    exporter = GhostExporter(tmp_path)
    rendered = exporter._render_document(article)

    assert "approximately ~10-18 turns" in rendered
    assert "exact-log baseline 12" in rendered


def test_export_supports_turn_bucket_placeholders(tmp_path):
    article = tmp_path / "articles" / "example.md"
    article.parent.mkdir(parents=True, exist_ok=True)
    article.write_text(
        """
::: {.article}

Body text.

## Works Cited

Reference body.

:::
""".strip(),
        encoding="utf-8",
    )

    sidecar = article.with_suffix(".ai.json")
    sidecar.write_text(
        json.dumps(
            {
                "turns": 8,
                "ai_disclosure": "AI Disclosure: This text was generated via {turns_bucket} AI-assisted turns.",
                "technical_note": "Technical Note: {turns_bucket_phrase} were used across revision workflows.",
            }
        ),
        encoding="utf-8",
    )

    exporter = GhostExporter(tmp_path)
    rendered = exporter._render_document(article)

    assert "via several AI-assisted turns" in rendered
    assert "Technical Note: several turns were used" in rendered


def test_export_supports_turn_bucket_override(tmp_path):
    article = tmp_path / "articles" / "example.md"
    article.parent.mkdir(parents=True, exist_ok=True)
    article.write_text(
        """
::: {.article}

Body text.

## Works Cited

Reference body.

:::
""".strip(),
        encoding="utf-8",
    )

    sidecar = article.with_suffix(".ai.json")
    sidecar.write_text(
        json.dumps(
            {
                "turns": 30,
                "turns_bucket_override": "around twenty",
                "ai_disclosure": "AI Disclosure: This text was generated via {turns_bucket} AI-assisted turns.",
                "technical_note": "Technical Note: {turns_bucket_phrase} were used across revision workflows.",
            }
        ),
        encoding="utf-8",
    )

    exporter = GhostExporter(tmp_path)
    rendered = exporter._render_document(article)

    assert "via around twenty AI-assisted turns" in rendered
    assert "Technical Note: around twenty turns were used" in rendered


def test_export_renders_note_ai_variant(tmp_path):
    article = tmp_path / "articles" / "example.md"
    article.parent.mkdir(parents=True, exist_ok=True)
    article.write_text(
        """
::: {.article}

::: {.note.ai}
AI-specific authored disclosure content.
:::

:::
""".strip(),
        encoding="utf-8",
    )

    exporter = GhostExporter(tmp_path)
    rendered = exporter._render_document(article)

    assert "AI-specific authored disclosure content." in rendered
    assert "AI DISCLOSURE" in rendered


def test_export_respects_disclosure_variant_override(tmp_path):
    article = tmp_path / "articles" / "example.md"
    article.parent.mkdir(parents=True, exist_ok=True)
    article.write_text(
        """
::: {.article}

Body text.

## Works Cited

Reference body.

:::
""".strip(),
        encoding="utf-8",
    )

    sidecar = article.with_suffix(".ai.json")
    sidecar.write_text(
        json.dumps(
            {
                "turns": 5,
                "disclosure_variant": "disclosure",
                "ai_disclosure": "AI Disclosure: Variant override check.",
                "technical_note": "Technical Note: Variant override check.",
            }
        ),
        encoding="utf-8",
    )

    exporter = GhostExporter(tmp_path)
    rendered = exporter._render_document(article)

    assert "DISCLOSURE" in rendered
    assert "AI DISCLOSURE" not in rendered


def test_export_rewrites_bracketed_spans(tmp_path):
    article = tmp_path / "article.md"
    article.write_text(
        'A [marked sentence.]{voice="said" by="John Majerus"} The rest.\n\n'
        "::: {.note .insight}\nA [term]{#t .key}.\n:::\n",
        encoding="utf-8",
    )

    rendered = GhostExporter(tmp_path)._render_document(article)

    assert "A marked sentence. The rest." in rendered
    assert 'A <span id="t" class="key">term</span>.' in rendered
    assert "voice=" not in rendered


def test_batch_articles_build_rewrites_bracketed_spans(tmp_path, monkeypatch):
    articles = tmp_path / "articles"
    articles.mkdir()
    source = articles / "essay.md"
    source.write_text("A [marked sentence.]{by=x} The rest.[ Not yet.]{.draft}\n", encoding="utf-8")
    ghost_dir = tmp_path / "ghost"
    monkeypatch.setattr(build_book, "ROOT", tmp_path)
    monkeypatch.setattr(build_book, "ARTICLES_DIR", articles)
    monkeypatch.setattr(build_book, "ARTICLE_OUTPUT_DIR", tmp_path / "pdf")
    monkeypatch.setattr(build_book, "GHOST_OUTPUT_DIR", ghost_dir)
    monkeypatch.setattr(build_book, "ensure_build_dir", lambda: None)
    monkeypatch.setattr(build_book, "list_flat_article_sources", lambda: [source])
    monkeypatch.setattr(build_book, "flat_article_output_path", lambda _: tmp_path / "pdf" / "essay.pdf")
    monkeypatch.setattr(build_book, "build_article_pdf", lambda *args, **kwargs: None)

    build_book.build_all_articles()

    assert (ghost_dir / "essay-ghost.md").read_text(encoding="utf-8").strip() == "A marked sentence. The rest."


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("[a [b]{.x} c]{.y}", '<span class="y">a <span class="x">b</span> c</span>'),
        ("[one\ntwo]{.x} three", '<span class="x">one\ntwo</span> three'),
        ("[see [@k, p. 3]]{.x}", '<span class="x">see [@k, p. 3]</span>'),
        ("""[mot]{lang=fr title='a "b"'}""", '<span title="a &quot;b&quot;" lang="fr">mot</span>'),
        ("- item\n\n    more [text]{by=x}", "- item\n\n    more text"),
        ("Kept[ draft]{.draft}[ final]{.final}[ both]{.final .draft}.", "Kept final."),
        ('[a]{lang="" title="" by=""}', '<span title="" lang="">a</span>'),
        ("<div>\n[a]{by=x}\n</div>", "<div>\na\n</div>"),
        ("> - item\n>\n>     more [b]{by=x}", "> - item\n>\n>     more b"),
        ("- a ` b\n- [c]{by=x} ` d", "- a ` b\n- c ` d"),
        # In a paragraph, Pandoc reads these as wrapped text.
        ("Text [one\n- two]{by=x}", "Text one\n- two"),
        ("Text [one\n# two]{by=x}", "Text one\n# two"),
        ("- by [J.\nA. Smith]{by=x}", "- by J.\nA. Smith"),
    ],
)
def test_bracketed_spans_read_as_pandoc_reads_them(source, expected):
    assert rewrite_bracketed_spans(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "`[a]{.x}` and ``[b]` {.x}``",
        "```\n[a]{.x}\n```",
        "Text.\n\n    [a]{.x}",
        ">     [a]{.x}",
        "> Text.\n>\n>     [a]{.x}",
        "> [a\n>\n> b]{.x}",
        "- [one\n- two]{.x}",
        "- [one\n  1. two]{.x}",
        "## [one\ntwo]{.x}",
        "[one\n---\ntwo]{.x}",
        "> - [one\n> - two]{.x}",
        "[^1]: [one\n[^2]: two]{.x}",
        r"$\sqrt[3]{.x}$ and \sqrt[3]{.x}",
        r"\[a\]{.x}",
        "[a]{b} and [a]{.5} and [a] {.x}",
        "[^1]{.x}",
        "[a](http://x.example)",
        "<!-- [a]{.x} -->",
        "Trailing newline\n",
    ],
)
def test_text_that_is_not_a_span_is_left_alone(source):
    assert rewrite_bracketed_spans(source) == source


def _render(tmp_path: Path, source: str) -> str:
    article = tmp_path / "essay.md"
    article.write_text(source, encoding="utf-8")
    return re.sub(r"\n{2,}", "\n\n", GhostExporter(tmp_path)._render_document(article)).strip()


@pytest.mark.parametrize(
    "block",
    [
        "::: {.draft}\nSECRET\n:::",
        "::: draft\nSECRET\n:::",
        "::: {.note .insight .Draft}\nSECRET\n:::",
        "::: {.final .draft}\nSECRET\n:::",
        "::: {.draft} SECRET :::",
        "::: {.draft} :::\nSECRET\n:::",
        ":::: {.draft}\nSECRET\n\n::: {.note}\nSECRET\n:::\n\nSECRET\n::::",
        '::: {.include .draft path="part.md"}\n:::',
        "## SECRET {#id .draft}",
    ],
)
def test_draft_content_is_left_out(tmp_path, block):
    (tmp_path / "part.md").write_text("SECRET\n", encoding="utf-8")
    assert _render(tmp_path, f"Before.\n\n{block}\n\nAfter.\n") == "Before.\n\nAfter."
    inside = _render(tmp_path, f":::: {{.sidebar}}\nBefore.\n\n{block}\n\nAfter.\n::::\n")
    assert "Before.\n\nAfter." in inside
    assert "SECRET" not in inside


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("## Why it matters[ SECRET]{.draft}", "## Why it matters"),
        ("## Why [it matters]{by=x}[ SECRET]{.draft}", "## Why it matters"),
        ("## Why [it [matters]{by=y}]{by=x}", "## Why it matters"),
        ("## SECRET [too]{by=x} {.draft}", ""),
        ("## SECRET [sic] {.draft}", ""),
        ("## [SECRET]{.draft}", ""),
    ],
)
def test_a_draft_span_at_the_end_of_a_heading_hides_only_itself(tmp_path, heading, expected):
    assert _render(tmp_path, f"Before.\n\n{heading}\n\nAfter.") == "\n\n".join(filter(None, ["Before.", expected, "After."]))


def test_draft_content_in_an_included_file_is_left_out(tmp_path):
    (tmp_path / "part.md").write_text("Kept.\n\n::: {.draft}\nSECRET\n:::\n", encoding="utf-8")
    assert _render(tmp_path, '::: {.include path="part.md"}\n:::\n\nAfter.\n') == "Kept.\n\nAfter."


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("::: {.final}\nKept.\n:::", "Kept."),
        ("```\n::: {.draft}\nAn example.\n:::\n## Notes {.draft}\n```", None),
        ("```\n::: {.draft}\n```\n\nAfter.", None),
        ("One.\n\n:::\n\nAfter a stray closer.", None),
    ],
)
def test_what_is_not_draft_content_is_kept(tmp_path, source, expected):
    assert _render(tmp_path, source) == (expected or source)


def test_a_code_fence_that_never_closes_hides_no_draft_block(tmp_path):
    # Pandoc reads such a fence as text and the block after it as a div; CommonMark would call it all code.
    assert _render(tmp_path, "```\ncode\n\n::: {.draft}\nSECRET\n:::\n\nAfter.") == "```\ncode\n\nAfter."
    assert _render(tmp_path, "```\ncode\n\nKept[ SECRET]{.draft}.") == "```\ncode\n\nKept."


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("::: {.draft} :::\n\nAfter.", "After."),
        ("::: {.draft} :::\n\nAfter.\n\n::: {.draft} :::\nSECRET\n:::", "After."),
        ("::: {.draft} :::\n\n::: {.final}\nOne.\n:::\n\n::: {.final} Two. :::", "One.\n\nTwo."),
    ],
)
def test_a_fence_with_colons_at_both_ends_is_empty_when_nothing_closes_it(tmp_path, source, expected):
    assert _render(tmp_path, source) == expected


def test_an_identifier_that_ends_in_draft_is_not_a_class(tmp_path):
    assert "Kept." in _render(tmp_path, "::: {#notes.draft .note}\nKept.\n:::")


def test_fences_of_more_than_three_colons_nest(tmp_path):
    rendered = _render(tmp_path, ":::: {.sidebar}\nOne.\n\n::: {.note}\nTwo.\n:::\n\nThree.\n::::\n\nFour.")
    assert re.sub(r"<div.*>", "<div>", rendered) == (
        "<div>\n<div>\n\nOne.\n\n<div>\n<div>\n\nTwo.\n\n</div>\n\nThree.\n\n</div>\n\nFour."
    )


def test_an_unclosed_draft_block_is_reported(tmp_path, capsys):
    assert _render(tmp_path, "Before.\n\n::: {.draft}\nSECRET\n\nAfter.") == "Before."
    assert "no closing ':::'" in capsys.readouterr().err
