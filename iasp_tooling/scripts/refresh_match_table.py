"""Bring the saved match table up to date from provenance-mcp's public copy.

Usage:
    python3 -m iasp_tooling.scripts.refresh_match_table [--url URL] [--check]

People who don't run provenance-mcp use the table saved in the package, so
each release refreshes it (.github/workflows/release.yml). GitHub can't reach
the service itself, so this reads the file it publishes. Needs only the
standard library.

The saved table is left alone, and the command fails, when the download
fails, isn't a complete match table, or is older than the saved one.
--check changes nothing and says whether the saved table is out of date.
"""

from __future__ import annotations

import argparse
import http.client
import json
import urllib.request
from pathlib import Path
from typing import Any

from .vendor_provenance_conformance import TABLE_TARGET, _check_table

PUBLIC_URL = "https://provenance.majerus.us/match-table.json"
#: Everything a build reads. ``sources`` also changes when nothing else does.
SECTIONS = ("providers", "systems", "makers", "crosswalk", "models", "overlay", "credit", "clients")


def download(url: str) -> bytes:
    # Named, because Cloudflare refuses Python's default user agent.
    request = urllib.request.Request(url, headers={"user-agent": "iasp-build-release", "accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read()
    except (OSError, http.client.HTTPException) as exc:
        headers = getattr(exc, "headers", None)
        hint = " Cloudflare's bot protection stopped the request." if headers and headers.get("cf-mitigated") else ""
        raise SystemExit(f"Could not download the match table from {url}: {exc}.{hint}")


def _age(table: dict[str, Any]) -> tuple[str, int]:
    sources = table["sources"]
    models = sources.get("modelsDev", {})
    return str(models.get("syncedAt") or models.get("snapshot") or ""), int(sources.get("overlay", {}).get("revision") or 0)


def check_successor(new: dict[str, Any], saved: dict[str, Any]) -> None:
    """Refuse a table that is older than the saved one, or has lost much of a section."""

    (new_date, new_revision), (saved_date, saved_revision) = _age(new), _age(saved)
    if new_date[:10] < saved_date[:10] or new_revision < saved_revision:
        raise SystemExit(
            f"The downloaded match table is older than the saved one: models.dev {new_date[:10]}, overlay rev {new_revision}, "
            f"against {saved_date[:10]}, rev {saved_revision}."
        )
    for key in ("providers", "systems", "makers", "models", "overlay"):
        before, after = len(saved.get(key) or []), len(new.get(key) or [])
        if after < before / 2:
            raise SystemExit(f"The downloaded match table looks incomplete: {after} {key}, down from {before}.")


def summary(new: dict[str, Any], saved: dict[str, Any]) -> str:
    """What changed for a build, or "" when nothing did."""

    if all(new.get(key) == saved.get(key) for key in SECTIONS):
        return ""
    known = {entry.get("label") for entry in saved.get("overlay", [])}
    added = [str(entry.get("label")) for entry in new.get("overlay", []) if entry.get("label") not in known]
    if not added:
        return "no new models, but other entries changed"
    return f"{len(added)} new model{'' if len(added) == 1 else 's'} ({', '.join(added)})"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=PUBLIC_URL, help=f"match table to download (default: {PUBLIC_URL})")
    parser.add_argument("--check", action="store_true", help="change nothing; say whether the saved table is out of date")
    args = parser.parse_args(argv)

    data = download(args.url)
    new = _check_table(data, args.url)
    saved = json.loads(TABLE_TARGET.read_bytes())
    check_successor(new, saved)
    changes = summary(new, saved)
    if not changes:
        print(f"The saved match table is current (models.dev {_age(saved)[0][:10]}, overlay rev {_age(saved)[1]}).")
    elif args.check:
        print(f"::warning::The saved match table is out of date: {changes}.")
    else:
        TABLE_TARGET.write_bytes(data)
        print(f"Refreshed the saved match table to models.dev {_age(new)[0][:10]}, overlay rev {_age(new)[1]}: {changes}.")


if __name__ == "__main__":
    main()
