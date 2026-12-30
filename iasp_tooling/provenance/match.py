"""Shared provenance matching rules (Python port, build-time subset).

Normative source: provenance-mcp ``conformance/README.md`` ("Rules") and the
fixtures next to it. Function names follow the fixture areas:

- ``resolve(contributor)``: matchSystem, resolveModel, kind
- ``infer_collaboration(contributors, mixed_default)``, ``validate(provenance, authors)``: collaboration
- ``render_credit_line(provenance, ...)``: creditLine
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, Iterable

COLLABORATION_VALUES = ("human", "humanPrimary", "aiPrimary", "ai")
REASONING_VALUES = frozenset(
    {"default", "light", "medium", "high", "extra", "extraHigh", "ultra", "max", "noThinking"}
)
KIND_VALUES = frozenset({"human", "generative"})
UNNAMED_GENERATIVE = "generative assistance"
REVIEWED_BY_MAX = 80

_WS = re.compile(r"\s+")
_TAIL = re.compile(r"^(.+?)\s+\((.+)\)$", re.DOTALL)


def normalize(value: Any) -> str:
    """N(s): trim, collapse whitespace runs to one space, lowercase."""

    return _WS.sub(" ", str(value)).strip().lower()


def _collapse(value: str) -> str:
    """Trim and collapse whitespace, keeping case."""

    return _WS.sub(" ", value).strip()


# ---------------------------------------------------------------------------
# Match table
# ---------------------------------------------------------------------------


@dataclass
class MatchTable:
    raw: dict[str, Any]
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    provider_keys: set[str] = field(default_factory=set)
    system_by_label: dict[str, dict[str, Any]] = field(default_factory=dict)
    system_by_alt: dict[str, dict[str, Any]] = field(default_factory=dict)
    makers: dict[str, str] = field(default_factory=dict)
    maker_by_provider: dict[str, str] = field(default_factory=dict)
    models: list[dict[str, Any]] = field(default_factory=list)
    model_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    overlay: list[dict[str, Any]] = field(default_factory=list)
    #: System slug -> labels of its family (Claude, Claude Code), root first.
    family_labels: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "MatchTable":
        table = cls(raw=raw)
        for provider in raw.get("providers", []):
            table.providers[provider["slug"]] = provider
            table.provider_keys.add(normalize(provider["slug"]))
            table.provider_keys.add(normalize(provider.get("label", "")))
            # A provider's alt labels are provider names too: never a system.
            for alt in provider.get("altLabels", []) or []:
                table.provider_keys.add(normalize(alt))
        # A label wins over another system's alt label: index labels first,
        # alt labels separately, and consult labels before alt labels.
        for system in raw.get("systems", []):
            table.system_by_label.setdefault(normalize(system["label"]), system)
        for system in raw.get("systems", []):
            for alt in system.get("altLabels", []) or []:
                table.system_by_alt.setdefault(normalize(alt), system)
        table.makers = {maker["id"]: maker.get("label") for maker in raw.get("makers", [])}
        # The crosswalk is the only join between a generative-systems provider
        # slug and a models.dev maker id (fixture set 4). One maker per provider.
        seen_makers: set[str] = set()
        for row in raw.get("crosswalk", []) or []:
            provider, maker = row["provider"], row["maker"]
            if maker not in table.makers:
                raise ValueError(f"crosswalk {provider} -> {maker}: unknown maker")
            if provider in table.maker_by_provider or maker in seen_makers:
                raise ValueError(f"crosswalk repeats {provider} or {maker}")
            table.maker_by_provider[provider] = maker
            seen_makers.add(maker)
        table.models = list(raw.get("models", []))
        for row in table.models:
            table.model_by_id.setdefault(normalize(row["id"]), row)
        table.overlay = list(raw.get("overlay", []))
        # A client credited as another system is of that system's family.
        labels = {system["slug"]: system["label"] for system in raw.get("systems", [])}
        families: dict[str, list[str]] = {}
        for rule in raw.get("clients", []) or []:
            root, member = rule.get("creditAs"), rule.get("system")
            if root in labels and member in labels and root != member:
                family = families.setdefault(root, [root])
                if member not in family:
                    family.append(member)
        for family in families.values():
            for slug in family:
                table.family_labels[slug] = [labels[member] for member in family]
        return table

    @property
    def sources(self) -> dict[str, Any]:
        return self.raw.get("sources", {})

    @property
    def credit(self) -> dict[str, Any]:
        return self.raw.get("credit", {})

    def find_system(self, name: str) -> tuple[dict[str, Any] | None, str | None]:
        key = normalize(name)
        if key in self.system_by_label:
            return self.system_by_label[key], "label"
        if key in self.system_by_alt:
            return self.system_by_alt[key], "altLabel"
        return None, None

    def maker_of(self, row: dict[str, Any]) -> str | None:
        """The maker of a models.dev row, or None for a reseller's copy.

        A copy counts only when the lab it names is a maker with no row of its
        own for the model, as with Microsoft's MAI models (GitHub Copilot rows).
        """

        if row.get("provider") in self.makers:
            return row["provider"]
        canonical = row.get("canonical") or ""
        lab, slash, _model = canonical.partition("/")
        if not slash or lab not in self.makers:
            return None
        origin = self.model_by_id.get(normalize(canonical))
        return None if origin is not None and origin.get("provider") == lab else lab

    def picker_label(self, model_id: str | None) -> str | None:
        if not model_id:
            return None
        key = normalize(model_id)
        for entry in self.overlay:
            if entry.get("model") and normalize(entry["model"]) == key:
                return entry.get("label")
        return None


def load_table(path: str | Path | None = None) -> MatchTable:
    """Load a match table; by default the one vendored with iasp-build."""

    if path is None:
        vendored = resources.files(__package__).joinpath("data", "match-table.json")
        if not vendored.is_file():
            raise FileNotFoundError(
                "No match table is vendored yet: provenance-mcp has not published one. "
                "Pass a path explicitly."
            )
        text = vendored.read_text(encoding="utf-8")
    else:
        text = Path(path).read_text(encoding="utf-8")
    return MatchTable.from_dict(json.loads(text))


# ---------------------------------------------------------------------------
# resolve()
# ---------------------------------------------------------------------------


def _null_system(match: str) -> dict[str, Any]:
    return {
        "slug": None,
        "label": None,
        "status": None,
        "provider": None,
        "providerLabel": None,
        "match": match,
    }


def _null_model(match: str, written: str | None) -> dict[str, Any]:
    return {
        "id": None,
        "name": None,
        "maker": None,
        "makerLabel": None,
        "pickerLabel": None,
        "local": False,
        "written": written,
        "match": match,
    }


def _contributor_fields(contributor: Any) -> dict[str, Any]:
    if isinstance(contributor, dict):
        return contributor
    return {"name": contributor}


def _split_tail(name: str) -> tuple[str | None, str | None]:
    found = _TAIL.match(name.strip())
    if not found:
        return None, None
    return found.group(1), found.group(2)


def _family_labels(table: MatchTable, system: dict[str, Any]) -> list[str]:
    """A resolved system's label, then the others in its family; none when no system matched."""

    if not system.get("slug"):
        return []
    own = system["label"]
    return [own, *(label for label in table.family_labels.get(system["slug"], []) if label != own)]


def _model_row_result(table: MatchTable, row: dict[str, Any], written: str, match: str) -> dict[str, Any]:
    maker = table.maker_of(row)
    return {
        "id": row["id"],
        "name": row.get("name"),
        "maker": maker,
        "makerLabel": table.makers.get(maker) if maker else None,
        "pickerLabel": table.picker_label(row["id"]),
        "local": False,
        "written": written,
        "match": match,
    }


def _resolve_model(
    table: MatchTable,
    written: str | None,
    system_labels: list[str],
    unlisted: bool,
) -> tuple[dict[str, Any], list[str]]:
    if not written:
        return _null_model("none", None), []

    key = normalize(written)

    # Qualified id: must exist exactly; never falls through.
    if "/" in written:
        row = table.model_by_id.get(key)
        if row is not None:
            return _model_row_result(table, row, written, "providerId"), []
        if unlisted:
            return _null_model("unlisted", written), []
        return _null_model("unresolved", written), ["unknownModel"]

    # Bare id against the id part of every row.
    maker_rows = []
    other_rows = []
    for row in table.models:
        if normalize(row["id"].split("/", 1)[-1]) == key:
            (maker_rows if row.get("provider") in table.makers else other_rows).append(row)
    if len(maker_rows) == 1:
        return _model_row_result(table, maker_rows[0], written, "modelId"), []
    if len(maker_rows) > 1:
        return _null_model("unresolved", written), ["bareIdAmbiguous"]
    if other_rows:
        adopted = [row for row in other_rows if table.maker_of(row)]
        if len(adopted) == 1:
            return _model_row_result(table, adopted[0], written, "modelId"), []
        return _null_model("unresolved", written), ["bareIdAmbiguous" if adopted else "bareIdNoMaker"]

    # As written, then with the label of the system or of another in its family.
    forms = [key, *(normalize(f"{label} {written}") for label in system_labels)]

    # Display name, maker rows only. A name shared by two or more maker rows
    # does not match here; resolution falls through to the overlay.
    for form in forms:
        named = [
            row
            for row in table.models
            if normalize(row.get("name") or "") == form and table.maker_of(row)
        ]
        if len(named) == 1:
            return _model_row_result(table, named[0], written, "modelName"), []

    # Overlay label.
    for form in forms:
        for entry in table.overlay:
            if normalize(entry.get("label") or "") != form:
                continue
            if entry.get("local") or not entry.get("model"):
                result = _null_model("overlayLabel", written)
                result["local"] = True
                result["pickerLabel"] = entry.get("label")
                return result, []
            row = table.model_by_id.get(normalize(entry["model"]))
            if row is not None:
                return _model_row_result(table, row, written, "overlayLabel"), []
            result = _null_model("overlayLabel", written)
            result["id"] = entry["model"]
            result["pickerLabel"] = entry.get("label")
            return result, []

    if unlisted:
        return _null_model("unlisted", written), []
    return _null_model("unresolved", written), ["unknownModel"]


def resolve(contributor: Any, table: MatchTable) -> dict[str, Any]:
    """Resolve one contributor (a name or an entry) against ``table``."""

    fields = _contributor_fields(contributor)
    name = str(fields.get("name") or "")
    explicit_kind = fields.get("kind") if fields.get("kind") in KIND_VALUES else None
    warnings: list[str] = []

    system, match = table.find_system(name)
    base, tail = _split_tail(name)
    if system is None and base is not None:
        system, match = table.find_system(base)

    if system is not None:
        provider = table.providers.get(system.get("provider"), {})
        system_result = {
            "slug": system["slug"],
            "label": system["label"],
            "status": system.get("status"),
            "provider": system.get("provider"),
            "providerLabel": provider.get("label"),
            "match": match,
        }
        if system.get("status") == "retired":
            warnings.append("retiredSystem")
    else:
        system_result = _null_system("unresolved")
        probe = base if base is not None else name
        if normalize(probe) in table.provider_keys:
            warnings.append("providerNotContributor")
        elif tail is not None and explicit_kind is None:
            warnings.append("generativeTailUnknownName")

    if explicit_kind == "human":
        kind = "human"
        system_result = _null_system("kindOverride")
        warnings = [code for code in warnings if code != "retiredSystem"]
    elif explicit_kind == "generative":
        kind = "generative"
        if system is None:
            system_result = _null_system("kindOverride")
    else:
        kind = "generative" if system is not None else "human"

    raw_model = fields.get("model")
    if isinstance(raw_model, str) and raw_model.strip():
        written = raw_model.strip()
    elif tail is not None:
        written = tail.strip()
    else:
        written = None

    system_labels = _family_labels(table, system_result)
    model, model_warnings = _resolve_model(table, written, system_labels, bool(fields.get("unlisted")))
    warnings.extend(model_warnings)

    # A provider-bound system officially runs only its provider's models: warn
    # (never reject) on another maker's model. The provider joins a maker only
    # through the crosswalk; an unmapped provider, or an unknown model maker,
    # is not judged.
    bound = system if system_result.get("slug") is not None else None
    bound_maker = (
        table.maker_by_provider.get(bound.get("provider"))
        if bound is not None and "provider-bound" in (bound.get("sets") or [])
        else None
    )
    if bound_maker and model.get("maker") and model["maker"] != bound_maker:
        warnings.append("modelMakerMismatch")

    return {
        "input": fields,
        "kind": kind,
        "system": system_result,
        "model": model,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Collaboration
# ---------------------------------------------------------------------------


def _valid_entry(entry: Any) -> bool:
    if isinstance(entry, str):
        return bool(entry.strip())
    if isinstance(entry, dict):
        name = entry.get("name")
        return isinstance(name, str) and bool(name.strip())
    return False


def infer_collaboration(contributors: Iterable[Any], table: MatchTable, mixed_default: str = "humanPrimary") -> str | None:
    kinds = {resolve(entry, table)["kind"] for entry in contributors if _valid_entry(entry)}
    if not kinds:
        return None
    if kinds == {"human"}:
        return "human"
    if kinds == {"generative"}:
        return "ai"
    return mixed_default


def validate(provenance: Any, table: MatchTable, authors: Iterable[str] | None = None) -> list[str]:
    """Return the validation error codes for ``provenance`` (order not significant)."""

    if not isinstance(provenance, dict):
        return ["provenanceNotObject"]

    errors: list[str] = []

    def add(code: str) -> None:
        if code not in errors:
            errors.append(code)

    contributors = provenance.get("contributors")
    valid_entries: list[Any] = []
    if not isinstance(contributors, list) or not contributors:
        add("contributorsEmpty")
    else:
        seen: set[str] = set()
        for entry in contributors:
            if not _valid_entry(entry):
                add("contributorInvalid")
                continue
            valid_entries.append(entry)
            if isinstance(entry, dict):
                if "kind" in entry and entry["kind"] not in KIND_VALUES:
                    add("kindInvalid")
                if "reasoning" in entry and entry["reasoning"] not in REASONING_VALUES:
                    add("reasoningInvalid")
            key = normalize(entry if isinstance(entry, str) else entry["name"])
            if key in seen:
                add("duplicateName")
            seen.add(key)

    resolved = [resolve(entry, table) for entry in valid_entries]
    kinds = {item["kind"] for item in resolved}

    if "collaboration" in provenance:
        collaboration = provenance["collaboration"]
        if collaboration not in COLLABORATION_VALUES:
            add("collaborationInvalid")
        elif kinds:
            if collaboration == "human" and "generative" in kinds:
                add("humanWithGenerative")
            elif collaboration == "ai" and "human" in kinds:
                add("aiWithHuman")
            elif collaboration in ("humanPrimary", "aiPrimary") and kinds != {"human", "generative"}:
                add("primaryNeedsBoth")

    if "reviewedBy" in provenance:
        reviewed = provenance["reviewedBy"]
        if not isinstance(reviewed, str) or not reviewed.strip():
            add("reviewedByInvalid")
        elif len(_collapse(reviewed)) > REVIEWED_BY_MAX:
            add("reviewedByTooLong")

    if authors:
        human_names = {
            normalize(item["input"].get("name", "")) for item in resolved if item["kind"] == "human"
        }
        for author in authors:
            if normalize(author) not in human_names:
                add("authorNotContributor")

    return errors


# ---------------------------------------------------------------------------
# Credit line
# ---------------------------------------------------------------------------


def _join(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _byline(item: dict[str, Any], table: MatchTable) -> str:
    name = str(item["input"].get("name") or "").strip()
    label = item["system"].get("label")
    if not label:
        base, _tail = _split_tail(name)
        label = (base if base is not None else name).strip()
    model = item["model"]
    display = model.get("pickerLabel") or model.get("name") or model.get("written")
    if display:
        display = display.strip()
        # A Claude Code row's "Claude Opus 5" shows as "Opus 5".
        labels = sorted({label, *_family_labels(table, item["system"])}, key=len, reverse=True)
        for prefix in labels:
            if normalize(display).startswith(normalize(prefix) + " ") and len(display) > len(prefix):
                display = display[len(prefix):].strip()
                break
        if normalize(display) in {normalize(own) for own in labels}:
            display = None
    return f"{label} ({display})" if display else label


def render_credit_line(
    provenance: dict[str, Any],
    table: MatchTable,
    *,
    mixed_default: str = "humanPrimary",
    preferred: str | None = None,
    max_length: int | None = None,
    templates: dict[str, str] | None = None,
) -> str | None:
    """Render the credit line, or None when there is no line."""

    credit = table.credit
    all_templates = dict(credit.get("templates", {}))
    if templates:
        all_templates.update(templates)
    preferred = preferred or credit.get("preferred", "directed")
    limit = max_length if max_length is not None else credit.get("maxLength", 160)

    contributors = [entry for entry in provenance.get("contributors") or [] if _valid_entry(entry)]
    resolved = [resolve(entry, table) for entry in contributors]

    collaboration = provenance.get("collaboration")
    if collaboration is None:
        collaboration = infer_collaboration(contributors, table, mixed_default)
    if collaboration not in COLLABORATION_VALUES:
        return None

    authors = [str(item["input"]["name"]).strip() for item in resolved if item["kind"] == "human"]
    generative = [item for item in resolved if item["kind"] == "generative"]
    named = [item for item in generative if normalize(item["input"]["name"]) != UNNAMED_GENERATIVE]
    if named:
        generative = named
    hosts = [_byline(item, table) for item in generative]

    if collaboration == "human":
        hosts = []
    elif collaboration == "ai":
        authors = []

    if authors and hosts:
        template_id = {"humanPrimary": preferred, "aiPrimary": "aiPrimary"}.get(collaboration)
    elif hosts:
        template_id = "draftedOnly" if collaboration in ("ai", "humanPrimary", "aiPrimary") else None
    elif authors:
        template_id = "humanOnly" if collaboration in ("human", "humanPrimary", "aiPrimary") else None
    else:
        template_id = None
    if not template_id or template_id not in all_templates:
        return None

    line = all_templates[template_id].replace("{hosts}", _join(hosts) if hosts else "").replace(
        "{author}", _join(authors) if authors else ""
    )

    reviewed = provenance.get("reviewedBy")
    full = line
    if isinstance(reviewed, str) and reviewed.strip() and len(_collapse(reviewed)) <= REVIEWED_BY_MAX:
        full = f"{line}; reviewed by {_collapse(reviewed)}"

    if len(full) <= limit:
        return full
    if len(line) <= limit:
        return line
    return None
