"""Build-time port of the shared provenance rules.

The rules are canonical in provenance-mcp (``docs/DESIGN.md``); its
``conformance/`` fixtures are normative and are vendored under
``iasp_tooling/provenance/conformance/``. This module implements only the
build-time subset: system matching, model resolution, kind, collaboration
inference and validation, and the credit line. Stamping and client identity
stay JavaScript-only in provenance-mcp.

If a fixture and this code disagree, fix this code. If a fixture looks wrong,
report it to provenance-mcp: fixtures are corrected there, never here.
"""

from __future__ import annotations

from .match import (
    COLLABORATION_VALUES,
    SERVICE_URL,
    MatchTable,
    check_table,
    fetch_table,
    infer_collaboration,
    load_table,
    render_credit_line,
    resolve,
    validate,
)

__all__ = [
    "COLLABORATION_VALUES",
    "MatchTable",
    "SERVICE_URL",
    "check_table",
    "fetch_table",
    "infer_collaboration",
    "load_table",
    "render_credit_line",
    "resolve",
    "validate",
]
