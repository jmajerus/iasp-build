"""Re-vendor provenance-mcp's conformance fixtures into iasp-build.

Usage:
    python3 -m iasp_tooling.scripts.vendor_provenance_conformance /path/to/provenance-mcp [--commit SHA]
        [--table-url URL | --table-from-repo]

Copies every fixture except stamp.json (JS-only), plus README.md, into
iasp_tooling/provenance/conformance/ and rewrites MANIFEST.json.

Also refreshes iasp_tooling/provenance/data/match-table.json. The authoritative
table is the one provenance-mcp serves (its committed table plus live
generative-systems systems and the service-owned model overlay), fetched from
--table-url. --table-from-repo copies tables/match-table.json from the checkout
instead; that file only changes on provenance-mcp deploys, so it can lag the
overlay edited on the service's admin page.

Run the test suite afterwards: a new fixture set may need port changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import urllib.request
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "provenance" / "conformance"
TABLE_TARGET = Path(__file__).resolve().parents[1] / "provenance" / "data" / "match-table.json"
TABLE_URL = "http://provenance-mcp.localdomain:8000/api/match-table"
SKIP = {"stamp.json"}


def _check_table(data: bytes, origin: str) -> dict:
    try:
        table = json.loads(data)
    except ValueError as exc:
        raise SystemExit(f"{origin}: not JSON ({exc})")
    if not isinstance(table, dict) or table.get("schema") != 1:
        raise SystemExit(f"{origin}: expected a schema-1 match table, got schema {table.get('schema') if isinstance(table, dict) else '?'}")
    for key in ("sources", "providers", "systems", "models"):
        if key not in table:
            raise SystemExit(f"{origin}: match table has no '{key}'")
    return table


def load_table(provenance_mcp: Path, url: str | None) -> tuple[bytes, str, dict]:
    """Fetch or read the match table and check it is a schema-1 table."""
    if url:
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                data = response.read()
        except OSError as exc:
            raise SystemExit(f"Could not fetch the match table from {url}: {exc}\n"
                             "Use --table-from-repo to copy the checkout's tables/match-table.json instead.")
        origin = url
    else:
        path = provenance_mcp / "tables" / "match-table.json"
        data = path.read_bytes()
        origin = str(path)
    return data, origin, _check_table(data, origin)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("provenance_mcp", type=Path, help="path to a provenance-mcp checkout")
    parser.add_argument("--commit", help="source commit to record (default: the checkout's HEAD)")
    tables = parser.add_mutually_exclusive_group()
    tables.add_argument("--table-url", default=TABLE_URL, help=f"served match table to vendor (default: {TABLE_URL})")
    tables.add_argument("--table-from-repo", action="store_true", help="copy tables/match-table.json from the checkout instead")
    args = parser.parse_args(argv)

    source = args.provenance_mcp / "conformance"
    if not source.is_dir():
        raise SystemExit(f"No conformance/ directory in {args.provenance_mcp}")

    commit = args.commit
    if not commit:
        result = subprocess.run(
            ["git", "-C", str(args.provenance_mcp), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, check=False,
        )
        commit = result.stdout.strip() or "unknown"

    # Get the table before touching anything, so a failed fetch changes nothing.
    table_bytes, table_origin, table = load_table(args.provenance_mcp, None if args.table_from_repo else args.table_url)

    names = sorted(p.name for p in source.iterdir() if p.is_file() and p.suffix in {".json", ".md"} and p.name not in SKIP)
    for old in TARGET.glob("*"):
        if old.name != "MANIFEST.json" and old.name not in names:
            old.unlink()
    TARGET.mkdir(parents=True, exist_ok=True)
    for name in names:
        shutil.copyfile(source / name, TARGET / name)

    fixture_set = None
    readme = (source / "README.md").read_text(encoding="utf-8") if (source / "README.md").exists() else ""
    for line in readme.splitlines():
        if line.startswith("Fixture set version:"):
            fixture_set = line.split("**")[1] if "**" in line else line.split(":", 1)[1].strip()
            break

    manifest = {
        "source": "provenance-mcp/conformance",
        "commit": commit,
        "fixtureSet": int(fixture_set) if fixture_set and fixture_set.isdigit() else fixture_set,
        "files": {name: hashlib.sha256((TARGET / name).read_bytes()).hexdigest() for name in names},
    }
    (TARGET / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Vendored {len(names)} files from {source} at {commit}")

    TABLE_TARGET.write_bytes(table_bytes)
    print(f"Vendored match table from {table_origin}: sources {json.dumps(table['sources'], sort_keys=True)}")


if __name__ == "__main__":
    main()
