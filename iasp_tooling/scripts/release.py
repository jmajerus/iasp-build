"""Start a release of iasp-build with a current match table.

Usage, from an iasp-build checkout on a network with provenance-mcp:
    python3 -m iasp_tooling.scripts.release {patch,minor,major} [--dry-run] [--table-url URL]

People who don't run provenance-mcp use the match table saved in the package,
so it has to be current when a release is made. GitHub can't reach the
service, so this command does that part from here:

1. checks that main's copy of the provenance rules' test cases is the same as
   provenance-mcp's on GitHub, so an outdated copy of the rules isn't released;
2. downloads the table from provenance-mcp and checks it;
3. commits it to main on GitHub, if it changed;
4. starts the Release workflow, which tests, bumps the version and publishes.

Your checkout isn't touched: the commit is made in a temporary worktree of
origin/main. If a step fails, the later ones don't run, and the command can be
run again. Needs git, and the GitHub CLI (gh) signed in.

The Release workflow runs ``release check``, which fails when the saved table
is more than a week old, so a release started another way can't ship an old one
by accident. Needs only the standard library.
"""

from __future__ import annotations

import argparse
import http.client
import json
import subprocess
import tempfile
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .vendor_provenance_conformance import SKIP, TABLE_TARGET, TABLE_URL, TARGET, _check_table

ROOT = Path(__file__).resolve().parents[2]
TABLE_PATH = TABLE_TARGET.relative_to(ROOT)
CASES_PATH = TARGET.relative_to(ROOT)
OFFICIAL_CASES = "repos/jmajerus/provenance-mcp/contents/conformance"
MAX_AGE_DAYS = 7


def _synced(table: dict[str, Any]) -> str:
    """The day the table's models were last read from models.dev, as YYYY-MM-DD."""

    models = table["sources"].get("modelsDev", {})
    return str(models.get("syncedAt") or models.get("snapshot") or "")[:10]


def _revision(table: dict[str, Any]) -> int:
    revision = table["sources"].get("overlay", {}).get("revision") or 0
    if not isinstance(revision, int):
        raise SystemExit(f"The match table's overlay revision isn't a number: {revision!r}.")
    return revision


def _describe(table: dict[str, Any]) -> str:
    return f"models.dev {_synced(table)}, overlay rev {_revision(table)}"


def check_age(table: dict[str, Any], today: date | None = None) -> None:
    """Refuse a table whose models were last synced more than a week ago."""

    today = today or datetime.now(timezone.utc).date()
    try:
        days = (today - date.fromisoformat(_synced(table))).days
    except ValueError:
        raise SystemExit("The match table doesn't say when its models were synced.")
    if days > MAX_AGE_DAYS:
        raise SystemExit(f"The match table's models were last synced {days} days ago ({_synced(table)}).")


def _check_sections(new: dict[str, Any], saved: dict[str, Any], prefix: str = "") -> None:
    """Refuse a table in which a section of the saved one is missing, malformed or less than half the size."""

    for key, before in saved.items():
        if not isinstance(before, (list, dict)):
            continue
        name, after = f"{prefix}{key}", new.get(key)
        kinds = {type(row) for row in before} if isinstance(before, list) else set()
        if type(after) is not type(before) or (kinds and any(type(row) not in kinds for row in after)):
            raise SystemExit(f"The downloaded match table looks incomplete: its '{name}' section is missing or malformed.")
        if len(after) < len(before) / 2:
            raise SystemExit(f"The downloaded match table looks incomplete: {len(after)} {name}, down from {len(before)}.")
        if isinstance(before, dict):
            _check_sections(after, before, f"{name}.")


def check_successor(new: dict[str, Any], saved: dict[str, Any]) -> None:
    """Refuse a table that is older than the saved one, or has lost a section or much of one."""

    _check_sections(new, saved)
    if _synced(new) < _synced(saved) or _revision(new) < _revision(saved):
        raise SystemExit(
            f"The downloaded match table is older than the saved one: {_describe(new)}, against {_describe(saved)}."
        )


def download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read()
    except (OSError, http.client.HTTPException) as exc:
        raise SystemExit(f"Could not download the match table from {url}: {exc}")


def _run(*command: str, cwd: Path | None = None) -> str:
    try:
        result = subprocess.run(command, cwd=cwd or ROOT, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise SystemExit(f"{command[0]} isn't installed.")
    if result.returncode != 0:
        raise SystemExit(f"{' '.join(command[:3])} failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip()


def check_cases() -> None:
    """Refuse to release when the rules' test cases on origin/main differ from provenance-mcp's.

    The test suite runs the saved cases against iasp-build's copy of the rules,
    so it can't notice that the official ones have changed. Both sides are
    compared by git's hash of each file.
    """

    listing = _run("gh", "api", OFFICIAL_CASES, "--jq", '.[] | select(.type == "file") | .sha + " " + .name')
    official = {name: sha for sha, name in (line.split(" ", 1) for line in listing.splitlines()) if name not in SKIP}
    if not official:
        raise SystemExit("provenance-mcp lists no test cases for the provenance rules on GitHub.")
    saved = {}
    for line in _run("git", "ls-tree", "origin/main", f"{CASES_PATH.as_posix()}/").splitlines():
        details, path = line.split("\t", 1)
        saved[Path(path).name] = details.split()[2]
    saved.pop("MANIFEST.json", None)
    changed = sorted(name for name in official.keys() | saved.keys() if official.get(name) != saved.get(name))
    if changed:
        raise SystemExit(
            f"The provenance rules' test cases on main differ from provenance-mcp's: {', '.join(changed)}.\n"
            "Run 'python3 -m iasp_tooling.scripts.vendor_provenance_conformance /path/to/provenance-mcp' and the tests, "
            "fix iasp_tooling/provenance/match.py if any fail, and push that to main first."
        )
    print("Provenance rules: the test cases are the same as provenance-mcp's.")


def _commit_table(data: bytes, new: dict[str, Any], url_checked: str, dry_run: bool) -> None:
    """Check ``data`` against the table on origin/main and, unless it's a dry run, commit it there."""

    with tempfile.TemporaryDirectory(prefix="iasp-release-") as parent:
        tree = Path(parent) / "main"
        _run("git", "worktree", "add", "--detach", str(tree), "origin/main")
        try:
            target = tree / TABLE_PATH
            before = target.read_bytes()
            saved = json.loads(before)
            check_successor(new, saved)
            check_age(new)
            known = {entry.get("label") for entry in saved.get("overlay", [])}
            added = [str(entry.get("label")) for entry in new["overlay"] if entry.get("label") not in known]
            print(f"Match table from {url_checked}: {_describe(new)}. New models: {', '.join(added) or 'none'}.")
            if dry_run or data == before:
                return
            target.write_bytes(data)
            _run("git", "commit", "-m", f"Refresh the saved match table ({_describe(new)})", "--", str(TABLE_PATH), cwd=tree)
            _run("git", "push", "origin", "HEAD:refs/heads/main", cwd=tree)
            print("Committed it to main.")
        finally:
            # --force: a failed commit leaves the table modified in this temporary tree.
            _run("git", "worktree", "remove", "--force", str(tree))


def start_release(bump: str, table_url: str, dry_run: bool = False) -> None:
    if not (ROOT / ".git").exists():
        raise SystemExit("Run this from an iasp-build checkout, not an installed package.")
    _run("gh", "auth", "status")
    _run("git", "fetch", "origin", "main")
    check_cases()
    data = download(table_url)
    _commit_table(data, _check_table(data, table_url), table_url, dry_run)
    if dry_run:
        print(f"Dry run: nothing was committed, and no {bump} release was started.")
        return
    _run("gh", "workflow", "run", "release.yml", "--ref", "main", "-f", f"bump={bump}")
    print(f"Started the {bump} release. Follow it under Actions on GitHub.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["patch", "minor", "major", "check"],
                        help="the version part to increase, or 'check' to test only the saved table's age")
    parser.add_argument("--dry-run", action="store_true", help="check the test cases and the table, but commit and start nothing")
    parser.add_argument("--table-url", default=TABLE_URL, help=f"match table to download (default: {TABLE_URL})")
    args = parser.parse_args(argv)

    if args.action == "check":
        table = json.loads(TABLE_TARGET.read_bytes())
        check_age(table)
        print(f"The saved match table is recent: {_describe(table)}.")
    else:
        start_release(args.action, args.table_url, args.dry_run)


if __name__ == "__main__":
    main()
