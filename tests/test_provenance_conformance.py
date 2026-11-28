"""Run provenance-mcp's conformance fixtures against the Python port.

The fixtures are vendored in iasp_tooling/provenance/conformance/ and are
normative (see that directory's README.md). A failing case means the port is
wrong, or the fixture is: fixtures are corrected only in provenance-mcp.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from iasp_tooling.provenance import match as prov

CONFORMANCE = Path(prov.__file__).parent / "conformance"
UPSTREAM = Path(__file__).resolve().parents[2] / "provenance-mcp" / "conformance"
CASE_FILES = ["match-system", "resolve-model", "kind", "collaboration", "credit-line"]
UNORDERED = {"warnings", "errors"}

TABLE = prov.MatchTable.from_dict(json.loads((CONFORMANCE / "table.json").read_text(encoding="utf-8")))


def _cases():
    for stem in CASE_FILES:
        data = json.loads((CONFORMANCE / f"{stem}.json").read_text(encoding="utf-8"))
        for case in data["cases"]:
            yield pytest.param(data["area"], case, id=f"{stem}:{case['id']}")


def _subset(expected, actual, path="expect"):
    if isinstance(expected, dict):
        assert isinstance(actual, dict), f"{path}: expected object, got {actual!r}"
        for key, value in expected.items():
            assert key in actual, f"{path}.{key}: missing"
            if key in UNORDERED:
                assert sorted(set(actual[key])) == sorted(set(value)), f"{path}.{key}: {actual[key]!r} != {value!r}"
                assert len(actual[key]) == len(set(actual[key])), f"{path}.{key}: duplicate codes {actual[key]!r}"
            else:
                _subset(value, actual[key], f"{path}.{key}")
    else:
        assert actual == expected, f"{path}: {actual!r} != {expected!r}"


def _run(area: str, case: dict):
    inp = case["input"]
    params = case.get("params", {})
    if area in {"matchSystem", "resolveModel", "kind"}:
        return prov.resolve(inp["contributor"], TABLE)
    if area == "collaboration":
        if "contributors" in inp:
            return {
                "collaboration": prov.infer_collaboration(
                    inp["contributors"], TABLE, params.get("mixedDefault", "humanPrimary")
                )
            }
        return {"errors": prov.validate(inp["provenance"], TABLE, params.get("authors"))}
    if area == "creditLine":
        return {
            "line": prov.render_credit_line(
                inp["provenance"],
                TABLE,
                mixed_default=params.get("mixedDefault", "humanPrimary"),
                preferred=params.get("preferred"),
                max_length=params.get("maxLength"),
                templates=params.get("templates"),
            )
        }
    raise AssertionError(f"unknown area {area}")


@pytest.mark.parametrize(("area", "case"), list(_cases()))
def test_conformance(area, case):
    _subset(case["expect"], _run(area, case))


def test_vendored_fixtures_match_manifest():
    manifest = json.loads((CONFORMANCE / "MANIFEST.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        assert hashlib.sha256((CONFORMANCE / name).read_bytes()).hexdigest() == digest, name
    vendored = {p.name for p in CONFORMANCE.iterdir()} - {"MANIFEST.json"}
    assert vendored == set(manifest["files"]), "vendored files differ from MANIFEST.json"


@pytest.mark.skipif(not UPSTREAM.is_dir(), reason="provenance-mcp checkout not found beside iasp-build")
def test_vendored_fixtures_match_upstream_checkout():
    """Drift check against a sibling provenance-mcp checkout, when present."""

    manifest = json.loads((CONFORMANCE / "MANIFEST.json").read_text(encoding="utf-8"))
    upstream = {p.name for p in UPSTREAM.iterdir() if p.is_file() and p.name != "stamp.json"}
    assert upstream == set(manifest["files"]), "upstream conformance files added or removed; re-vendor"
    for name in manifest["files"]:
        assert (UPSTREAM / name).read_bytes() == (CONFORMANCE / name).read_bytes(), f"{name} drifted; re-vendor"
