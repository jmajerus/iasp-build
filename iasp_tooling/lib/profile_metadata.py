"""Metadata inheritance between build profiles (``"extends"``).

A profile's metadata files describe one output. Settings that should be the
same in every output of a project (citation style, bibliography, AI
disclosure) otherwise have to be repeated in each of them, and one that is
forgotten goes missing without any error. A profile that extends another
gets the parent's metadata underneath its own.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

# Keys that describe one particular work. They are never inherited: a missing
# subtitle or abstract is better than another work's. ``nocite`` is here
# because ``nocite: '@*'`` lists the parent's whole bibliography.
WORK_KEYS = frozenset(
    {
        "abstract",
        "comment",
        "cover-image",
        "date",
        "description",
        "identifier",
        "keywords",
        "nocite",
        "revision",
        "subject",
        "subtitle",
        "title",
        "version",
    }
)

# Inherited field by field, so a profile can change where the disclosure is
# printed without repeating its text. Every other key is replaced whole, as
# Pandoc does. ``provenance`` must be: one work's contributor list combined
# with another's collaboration type would misstate both.
MERGED_KEYS = frozenset({"ai-disclosure"})


class MetadataError(ValueError):
    """A metadata file could not be read as a YAML/JSON mapping."""


class _PandocLikeLoader(yaml.SafeLoader):
    """Reads scalars as Pandoc does: only true/false and null are special.

    PyYAML's defaults would turn ``version: 0.10`` into 0.1 and dates into
    objects that cannot be written back as JSON.
    """


_PandocLikeLoader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag == "tag:yaml.org,2002:null"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_PandocLikeLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


def load_metadata(paths: Iterable[Path]) -> dict[str, Any]:
    """Combine metadata files; a later file replaces an earlier one's keys."""

    combined: dict[str, Any] = {}
    for path in paths:
        if not path.exists():
            continue
        try:
            # A file closed with `---` holds a second, empty document.
            documents = list(yaml.load_all(path.read_text(encoding="utf-8"), Loader=_PandocLikeLoader))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise MetadataError(f"unable to read metadata from {path}: {exc}") from exc
        for document in documents:
            if document is None:
                continue
            if not isinstance(document, dict):
                raise MetadataError(f"metadata in {path} is not a mapping")
            combined.update({str(key): value for key, value in document.items()})
    return combined


def document_metadata(path: Path) -> dict[str, Any]:
    """The YAML header at the top of a Markdown file; empty if it has none."""

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    match = re.match(r"---[ \t]*\n(?=\S)(.*?)^(?:---|\.\.\.)[ \t]*$", text, re.DOTALL | re.MULTILINE)
    if not match:
        return {}
    try:
        header = yaml.load(match.group(1), Loader=_PandocLikeLoader)
    except yaml.YAMLError as exc:
        raise MetadataError(f"unable to read the header of {path}: {exc}") from exc
    return header if isinstance(header, dict) else {}


def disclosure_fields(value: Any) -> dict[str, Any]:
    """``ai-disclosure`` as a mapping; a bare string is a statement."""

    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        return {"statement": value}
    return {}


def inherit(
    parent: dict[str, Any], own: dict[str, Any], exclude: Iterable[str] = ()
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Work out what a profile takes from its parent.

    Returns ``(inherited, merged, withheld)``: the keys that apply beneath the
    profile's own metadata, the MERGED_KEYS values that must apply above it,
    and the parent's keys that were not passed on and that the profile does
    not set itself.
    """

    blocked = WORK_KEYS | set(exclude)
    inherited: dict[str, Any] = {}
    merged: dict[str, Any] = {}
    withheld: list[str] = []
    for key, value in parent.items():
        if key in blocked:
            if key not in own:
                withheld.append(key)
        elif key not in own:
            inherited[key] = value
        elif key in MERGED_KEYS and isinstance(own[key], dict):
            merged[key] = {**disclosure_fields(value), **own[key]}
    return inherited, merged, withheld
