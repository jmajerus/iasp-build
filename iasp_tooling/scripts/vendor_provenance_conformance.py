"""Re-vendor provenance-mcp's conformance fixtures into iasp-build.

Usage:
    python3 -m iasp_tooling.scripts.vendor_provenance_conformance /path/to/provenance-mcp [--commit SHA]

Copies every fixture except stamp.json (JS-only), plus README.md, into
iasp_tooling/provenance/conformance/ and rewrites MANIFEST.json. Run the test
suite afterwards: a new fixture set may need port changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "provenance" / "conformance"
SKIP = {"stamp.json"}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("provenance_mcp", type=Path, help="path to a provenance-mcp checkout")
    parser.add_argument("--commit", help="source commit to record (default: the checkout's HEAD)")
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


if __name__ == "__main__":
    main()
