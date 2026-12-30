"""Build-time port of the shared provenance rules.

The rules are canonical in provenance-mcp (``docs/DESIGN.md``); its
``conformance/`` fixtures are normative and are vendored under
``iasp_tooling/provenance/conformance/``. This module implements only the
build-time subset: system matching, model resolution, kind, collaboration
inference and validation, and the credit line. Stamping and client identity
stay JavaScript-only in provenance-mcp.

Builds use this port only when provenance-mcp itself can't be asked for the
credit line (``service.py``), or when the project pins a match table.

If a fixture and this code disagree, fix this code. If a fixture looks wrong,
report it to provenance-mcp: fixtures are corrected there, never here.
"""

from __future__ import annotations

from .match import (
    COLLABORATION_VALUES,
    MatchTable,
    infer_collaboration,
    load_table,
    render_credit_line,
    resolve,
    validate,
)
from .service import SERVICE_URL, host_not_found, request_credit

__all__ = [
    "COLLABORATION_VALUES",
    "MatchTable",
    "SERVICE_URL",
    "host_not_found",
    "infer_collaboration",
    "load_table",
    "render_credit_line",
    "request_credit",
    "resolve",
    "validate",
]
