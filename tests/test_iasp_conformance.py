"""IASP's shared conformance cases, run through iasp-build's reading of the markup.

The cases (tests/conformance/blocks.json) are a copy of conformance/blocks.json in the iasp repository
(https://github.com/jmajerus/iasp/tree/main/conformance). Refresh the copy with:

    curl -fsSo tests/conformance/blocks.json \
        https://raw.githubusercontent.com/jmajerus/iasp/main/conformance/blocks.json

iasp-build has no separate step that reads classes as terms: the Lua filter normalizes each element's classes
(splitting the dotted shorthand, for one) and renders from them. So this test runs the filter, takes the classes it
leaves on each div and heading, and reads them against the bundled vocabulary (iasp_tooling/vocab/iasp.ttl): a class
is a term if it is one of the term's notations.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from iasp_tooling.paths import TOOLING_ROOT

HERE = Path(__file__).parent / "conformance"
CASES = json.loads((HERE / "blocks.json").read_text(encoding="utf-8"))["cases"]
VOCAB = TOOLING_ROOT / "vocab" / "iasp.ttl"
FILTER = TOOLING_ROOT / "lua" / "iasp-semantics.lua"

# Under-review cases iasp-build knowingly reads differently: why, and the result it gives now. A listed case must give
# exactly that result, so a fix (or any other change) means updating its entry, and a settled case can't be listed.
KNOWN_DIFFERENCES = {
    "note-bridge": {
        "reason": "No class-order rule: a block with both note and bridge renders as a bridge block.",
        "result": [{"element": "div", "delivery_roles": ["bridge", "note"], "modifiers": [], "other_classes": []}],
    },
}


def load_terms(path=VOCAB):
    """Each class notation in the vocabulary, mapped to (slug, axis), where axis is 'delivery-role' or 'modifier'."""
    concepts = {}
    subject = re.compile(r"\n(?=(?:<[^>]+>|iasp:[\w-]+) a skos:Concept)")
    for chunk in subject.split(path.read_text(encoding="utf-8")):
        slug = re.search(r'term:slug "([^"]+)"', chunk)
        if not slug:
            continue
        broader = re.search(r"skos:broader (?:<[^>]*/|iasp:)([\w-]+)>?", chunk)
        concepts[slug.group(1)] = {
            "broader": broader.group(1) if broader else None,
            "notations": re.findall(r'skos:notation "([^"]+)"\^\^', chunk)
            + re.findall(r',\s*"([^"]+)"\^\^(?:<[^>]*class-token>|cls:pandoc-class)', chunk),
        }

    def axis(slug):
        seen = set()
        while slug and slug not in ("delivery-role", "modifier") and slug not in seen:
            seen.add(slug)
            slug = concepts[slug]["broader"]
        return slug

    terms = {}
    for slug, concept in concepts.items():
        for notation in concept["notations"]:
            terms[notation] = (slug, axis(slug))
    return terms


TERMS = load_terms()


def classify(classes):
    """Reads an element's classes as the cases describe them: delivery roles, modifiers and other classes."""
    remaining = list(classes)
    roles, modifiers = [], []
    # A dotted notation (insight.major) is one term when all its parts are present, as note_variant() reads it.
    for notation, (slug, axis) in TERMS.items():
        parts = notation.split(".")
        if len(parts) > 1 and all(p in remaining for p in parts):
            remaining = [c for c in remaining if c not in parts]
            (roles if axis == "delivery-role" else modifiers).append(slug)
    other = []
    for cls in remaining:
        slug, axis = TERMS.get(cls, (None, None))
        if axis == "delivery-role":
            roles.append(slug)
        elif axis == "modifier":
            modifiers.append(slug)
        else:
            other.append(cls)
    return roles, modifiers, other


def read(markdown):
    """Every marked div and heading the filter leaves, outer before inner."""
    result = subprocess.run(
        [
            "pandoc", "-f", "markdown", "-t", "html5",
            "--lua-filter", str(FILTER),
            "--lua-filter", str(HERE / "dump-classes.lua"),
        ],
        input=markdown,
        text=True,
        capture_output=True,
        check=True,
    )
    elements = []
    for line in result.stderr.splitlines():
        if not line.startswith("{"):
            continue
        found = json.loads(line)
        if not found["classes"]:
            continue
        roles, modifiers, other = classify(found["classes"])
        elements.append(
            {"element": found["element"], "delivery_roles": roles, "modifiers": modifiers, "other_classes": other}
        )
    return elements


def normalize(elements):
    """Lists compare as sets: class order carries no meaning."""
    return [
        {
            "element": e["element"],
            "delivery_roles": sorted(e["delivery_roles"]),
            "modifiers": sorted(e["modifiers"]),
            "other_classes": sorted(e["other_classes"]),
        }
        for e in elements
    ]


def test_known_differences_are_under_review_cases():
    by_id = {case["id"]: case for case in CASES}
    for case_id, known in KNOWN_DIFFERENCES.items():
        assert case_id in by_id and by_id[case_id]["status"] == "under-review", f"{case_id} must be an under-review case"
        assert normalize(known["result"]) != normalize(by_id[case_id]["expect"])


@pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required for the Lua filter")
@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_conformance_case(case):
    got = normalize(read(case["markdown"]))
    known = KNOWN_DIFFERENCES.get(case["id"])
    if known:
        assert got == normalize(known["result"]), f"{case['id']} changed; update or remove its KNOWN_DIFFERENCES entry"
    else:
        assert got == normalize(case["expect"])
