"""Read BibTeX and BibLaTeX files, for checking them rather than rendering them."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

ENTRY_START = re.compile(r'@\s*(\w+)\s*([{(])')
NON_ENTRY_TYPES = {"comment", "string", "preamble"}


@dataclass
class Entry:
    type: str
    key: str
    # Field names in lower case; values without their outer delimiters.
    fields: dict[str, str] = field(default_factory=dict)


def _split_top_level(body: str) -> list[str]:
    """Split an entry body at commas outside braces and quotes."""
    parts: list[str] = []
    depth = 0
    in_quotes = False
    start = 0
    for i, ch in enumerate(body):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == '"' and depth == 0:
            in_quotes = not in_quotes
        elif ch == "," and depth == 0 and not in_quotes:
            parts.append(body[start:i])
            start = i + 1
    parts.append(body[start:])
    return parts


def _entry_body_end(text: str, start: int, opener: str) -> int:
    """Index of the delimiter closing an entry whose body starts at ``start``.

    Braces nest everywhere, as BibTeX requires them balanced even inside
    quoted values. Quotes, and for ``@type(...)`` entries parentheses, count
    only at the body's top level, so `title = "A (draft)"` or a quoted `}`
    group does not end the entry. Returns len(text) when unterminated.
    """
    closer = "}" if opener == "{" else ")"
    depth = 0
    parens = 0
    in_quotes = False
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            if depth == 0 and closer == "}" and not in_quotes:
                return i
            depth = max(depth - 1, 0)
        elif depth == 0 and ch == '"':
            in_quotes = not in_quotes
        elif depth == 0 and not in_quotes and closer == ")":
            if ch == "(":
                parens += 1
            elif ch == ")":
                if parens == 0:
                    return i
                parens -= 1
    return len(text)


def parse_entries(text: str) -> Iterator[Entry]:
    """Yield the entries of a .bib file.

    Entries are parsed whole, so one-line entries work, and @comment, @string
    and @preamble blocks contribute nothing.
    """
    pos = 0
    while match := ENTRY_START.search(text, pos):
        end = _entry_body_end(text, match.end(), match.group(2))
        pos = end + 1
        entry_type = match.group(1).lower()
        if entry_type in NON_ENTRY_TYPES:
            continue
        key, *field_texts = _split_top_level(text[match.end():end])
        entry = Entry(entry_type, key.strip())
        for field_text in field_texts:
            name, sep, value = field_text.partition("=")
            if not sep:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] + value[-1] in ("{}", '""'):
                value = value[1:-1]
            entry.fields[name.strip().lower()] = value
        yield entry


def bibliography_keys_from_text(text: str) -> set[str]:
    """Citation keys a .bib text defines: each entry's key and its `ids` aliases.

    BibLaTeX `ids = {old1, old2}` lists an entry's earlier keys. Pandoc's
    citeproc resolves them, so a citekey renamed in Zotero (the old key kept in
    Extra as `tex.ids: oldkey`) still cites until the manuscript is updated.
    """
    keys: set[str] = set()
    for entry in parse_entries(text):
        keys.update(key for key in (entry.key, *map(str.strip, entry.fields.get("ids", "").split(","))) if key)
    return keys
