"""Compare a bibliography with the Zotero collection it is exported from.

Better BibTeX can keep a .bib file up to date by itself, but says nothing when
it has not: the export is paused, failed, or was never set up again. This asks
the running Zotero for the collection and compares. It never writes the file.
A direct export follows Better BibTeX's general settings rather than those of
the automatic export, so it can lack fields the file is meant to have.

Settings, in iasp-config.yaml:

    bibliography:
      zotero:
        collection: "Manuscripts/My Book"   # name, path or key
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .bibtex import Entry, parse_entries

DEFAULT_URL = "http://127.0.0.1:23119"
DEFAULT_WAIT = 15
SKIP_ENV = "SKIP_ZOTERO_CHECK"
SETTINGS = {"collection", "library", "file", "format", "wait", "when_stale", "url"}

# Fields that depend on the export's settings (web addresses, DOIs, journal
# abbreviations, notes, files), so a difference does not mean the file is old.
SETTINGS_FIELDS = {
    "annotation", "annote", "doi", "file", "howpublished", "journal", "journaltitle",
    "note", "shortjournal", "url", "urldate",
}


class Unavailable(Exception):
    """Zotero can't be asked right now."""


class SettingsError(Exception):
    """The settings can't be right, whatever Zotero says."""


@dataclass
class Differences:
    only_zotero: list[str]
    only_file: list[str]
    changed: dict[str, list[str]]

    def __bool__(self) -> bool:
        return bool(self.only_zotero or self.only_file or self.changed)


def _request(url: str, body: dict[str, Any] | None = None) -> str:
    """Zotero's answer.

    Requests that overlap, as from two builds at once, all get an empty one.
    Ask again after a random delay, or they would only meet again.
    """

    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(url, data, {"Content-Type": "application/json"} if data else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for attempt in range(8):
        if attempt:
            time.sleep(random.uniform(0.1, 0.5 * attempt))
        try:
            with opener.open(request, timeout=30) as response:
                text = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise Unavailable("Zotero is running, but Better BibTeX did not answer") from exc
            raise Unavailable(f"Zotero answered with error {exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise Unavailable("Zotero is not running") from exc
        if text.strip():
            return text
    raise Unavailable("Zotero returned an empty export")


def _find_collection(url: str, library: Any, wanted: str) -> tuple[int, str, str]:
    """``(library id, collection key, name)`` for a name, a path or a key."""

    answer = _request(f"{url}/better-bibtex/json-rpc", {"jsonrpc": "2.0", "method": "user.groups", "params": [True], "id": 1})
    try:
        libraries = json.loads(answer)["result"]
        # The first is the user's own library; the others are groups.
        chosen = [lib for lib in libraries if str(library) in (str(lib["id"]), lib["name"])] if library else libraries[:1]
        if not chosen:
            names = ", ".join(lib["name"] for lib in libraries)
            raise SettingsError(f"Zotero has no library '{library}'. It has: {names}")
        collections = {item["key"]: item for item in chosen[0].get("collections") or []}
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise Unavailable("Better BibTeX gave an unexpected answer") from exc

    def path(key: str) -> str:
        names: list[str] = []
        while key in collections and len(names) <= len(collections):
            names.insert(0, collections[key]["name"])
            key = collections[key].get("parentCollection") or ""
        return "/".join(names)

    wanted = wanted.strip("/")
    paths = {key: path(key) for key in collections}
    found = (
        [key for key in paths if key == wanted]
        or [key for key, full in paths.items() if full == wanted]
        or [key for key, full in paths.items() if full.endswith("/" + wanted)]
    )
    if not found:
        raise SettingsError(f"Zotero has no collection '{wanted}' in {chosen[0]['name']}")
    if len(found) > 1:
        raise SettingsError(f"several Zotero collections match '{wanted}': {', '.join(sorted(paths[k] for k in found))}. "
                            "Give the full path")
    return chosen[0]["id"], found[0], paths[found[0]]


def compare(file_text: str, zotero_text: str) -> Differences:
    ours, theirs = ({entry.key: entry for entry in parse_entries(text)} for text in (file_text, zotero_text))

    def content(entry: Entry) -> dict[str, str]:
        fields = {name: re.sub(r"\s+", " ", value).strip() for name, value in entry.fields.items()}
        return {"type": entry.type, **{name: value for name, value in fields.items() if name not in SETTINGS_FIELDS}}

    changed = {}
    for key in sorted(ours.keys() & theirs.keys()):
        a, b = content(ours[key]), content(theirs[key])
        if a != b:
            changed[key] = sorted(name for name in a.keys() | b.keys() if a.get(name) != b.get(name))
    return Differences(sorted(theirs.keys() - ours.keys()), sorted(ours.keys() - theirs.keys()), changed)


def _shorten(items: list[str], limit: int = 10) -> str:
    return ", ".join(items[:limit]) + (f" and {len(items) - limit} more" if len(items) > limit else "")


def _settings(config: dict[str, Any]) -> list[dict[str, Any]]:
    section = config.get("bibliography")
    value = section.get("zotero") if isinstance(section, dict) else None
    if not value:
        return []
    entries = value if isinstance(value, list) else [value]
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("collection"):
            raise SettingsError("bibliography.zotero needs a collection")
        if unknown := entry.keys() - SETTINGS:
            raise SettingsError(f"bibliography.zotero has unknown settings: {', '.join(sorted(map(str, unknown)))}")
        if entry.get("format", "bibtex") not in ("bibtex", "biblatex"):
            raise SettingsError("bibliography.zotero.format must be bibtex or biblatex")
        if entry.get("when_stale", "stop") not in ("stop", "warn"):
            raise SettingsError("bibliography.zotero.when_stale must be stop or warn")
        wait = entry.get("wait", DEFAULT_WAIT)
        if isinstance(wait, bool) or not isinstance(wait, (int, float)) or not 0 <= wait < math.inf:
            raise SettingsError("bibliography.zotero.wait must be a number of seconds")
    return entries


def _check_one(root: Path, entry: dict[str, Any], sleep: Callable[[float], None]) -> bool:
    name = str(entry.get("file") or "references.bib")
    url = str(entry.get("url") or DEFAULT_URL).rstrip("/")
    library, key, collection = _find_collection(url, entry.get("library"), str(entry["collection"]))
    export = _request(f"{url}/better-bibtex/export/collection?/{library}/{quote(key)}.{entry.get('format', 'bibtex')}")
    total = sum(1 for _ in parse_entries(export))
    if not total:
        raise Unavailable("Zotero's export had no entries")

    def differences() -> Differences:
        path = root / name
        return compare(path.read_text(encoding="utf-8") if path.is_file() else "", export)

    found = differences()
    deadline = float(entry.get("wait", DEFAULT_WAIT))
    if found and deadline:
        print(f"-- {name} differs from Zotero. Waiting up to {deadline:g} seconds for the automatic export.", flush=True)
        while found and deadline > 0:
            sleep(min(1, deadline))
            deadline -= 1
            found = differences()
    if not found:
        print(f"-- {name} matches the Zotero collection {collection} ({total} entries).")
        return True

    warn = entry.get("when_stale", "stop") == "warn"
    print(f"{'-- Warning:' if warn else '!!'} {name} does not match the Zotero collection {collection}:")
    if found.only_zotero:
        print(f"   - only in Zotero: {_shorten(found.only_zotero)}")
    if found.only_file:
        print(f"   - only in {name}: {_shorten(found.only_file)}")
    if found.changed:
        print(f"   - different: {_shorten([f'{k} ({chr(44).join(v)})' for k, v in found.changed.items()])}")
    print(f"   Export the collection to {name} again, or check its automatic export in Zotero's Better BibTeX settings.")
    if not warn:
        print(f"   To build without this check: {SKIP_ENV}=1")
    return warn


def check(root: Path, config: dict[str, Any], *, required: bool = False, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Whether the build can go on. ``required`` is for running only this check."""

    if not required and os.environ.get(SKIP_ENV) == "1":
        return True
    try:
        entries = _settings(config)
        if not entries and required:
            print("!! No Zotero collection is set. Add bibliography.zotero.collection to iasp-config.yaml.")
            return False
        ok = True
        for entry in entries:
            try:
                ok = _check_one(root, entry, sleep) and ok
            except Unavailable as exc:
                name = entry.get("file") or "references.bib"
                print(f"{'!!' if required else '-- Warning:'} {name} was not compared with Zotero: {exc}.")
                ok = ok and not required
        return ok
    except SettingsError as exc:
        print(f"!! iasp-config.yaml: {exc}.")
        return False
