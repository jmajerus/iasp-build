"""Ask provenance-mcp for a document's credit line (``POST /api/credit``).

The service owns the rules and the model list, so its answer is used whenever
it can be reached. Without it, builds use this package's port of the rules.
"""

from __future__ import annotations

import http.client
import json
import socket
import urllib.error
import urllib.request
from typing import Any

SERVICE_URL = "http://provenance-mcp.localdomain:8000"


def _checked(answer: Any) -> dict[str, Any]:
    """The parts of the answer a build reads, or ValueError when they aren't as documented."""

    def is_list_of(value: Any, *types: type) -> bool:
        return isinstance(value, list) and all(isinstance(item, types) for item in value)

    if not (
        isinstance(answer, dict)
        and "creditLine" in answer
        and isinstance(answer["creditLine"], (str, type(None)))
        and is_list_of(answer.get("contributors"), dict)
        and is_list_of(answer.get("warnings"), dict)
        and is_list_of(answer.get("errors"), str)
        and all(isinstance(item.get("model"), (dict, type(None))) for item in answer["contributors"])
        and isinstance(answer.get("matchTable"), dict)
        and all(isinstance(source, dict) for source in answer["matchTable"].values())
    ):
        raise ValueError("not a credit answer")
    contributors = answer["contributors"]
    for warning in answer["warnings"]:
        index = warning.get("index")
        if not (isinstance(warning.get("code"), str) and type(index) is int and 0 <= index < len(contributors)):
            raise ValueError("not a credit answer")
    return answer


def request_credit(
    base: str,
    provenance: Any,
    *,
    authors: list[str] | None = None,
    templates: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """provenance-mcp's answer for ``provenance``. Raises OSError or ValueError when there is none to use."""

    params: dict[str, Any] = {"mixedDefault": "humanPrimary"}
    if authors:
        params["authors"] = authors
    if templates:
        params["templates"] = templates
    request = urllib.request.Request(
        base.rstrip("/") + "/api/credit",
        data=json.dumps({"provenance": provenance, "params": params}).encode("utf-8"),
        headers={"content-type": "application/json", "accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return _checked(json.loads(response.read()))
    except urllib.error.HTTPError as exc:
        detail = " ".join(exc.read(200).decode("utf-8", "replace").split())
        raise OSError(f"it answered {exc.code}" + (f": {detail}" if detail else "")) from exc
    except http.client.HTTPException as exc:
        raise OSError(repr(exc)) from exc


def host_not_found(error: BaseException) -> bool:
    """True when the service's host name doesn't exist, as on a network without provenance-mcp."""

    return isinstance(getattr(error, "reason", None), socket.gaierror)
