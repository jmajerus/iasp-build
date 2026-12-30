"""Build integration of `provenance` metadata (warnings, credit line, precedence)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from zipfile import ZipFile

import pytest

from iasp_tooling import build_book, provenance as prov
from iasp_tooling.provenance import load_table, render_credit_line, request_credit, resolve

CHECKOUT = Path(__file__).resolve().parents[1]
requires_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")

PROVENANCE = """\
author: ["John Majerus"]
provenance:
  collaboration: humanPrimary
  contributors:
    - "John Majerus"
    - { name: "Claude", model: "Claude Opus 5.5" }
    - "Codex (gpt-6-sol)"
    - { name: "Muse", model: "Muse Spark 2.0" }
    - { name: "Codex", model: "Imaginary Model 9" }
"""


def _project(root: Path, metadata: str) -> None:
    (root / "chapters").mkdir(parents=True)
    (root / "iasp-config.yaml").write_text("toc:\n  enabled: false\n", encoding="utf-8")
    (root / "metadata.yaml").write_text('title: "T"\nlang: en-US\n' + metadata, encoding="utf-8")
    (root / "chapters" / "ch1.md").write_text(
        '# Chapter\n\nBody.\n\n::: {.include path="build/ai-disclosure.md"}\n:::\n', encoding="utf-8"
    )
    (root / "book-order.txt").write_text("chapters/ch1.md\n", encoding="utf-8")


def _build(root: Path, **extra: str) -> str:
    env = {**os.environ, **extra}
    env["PYTHONPATH"] = str(CHECKOUT)
    env["SKIP_EPUBCHECK"] = "1"
    env.pop("IASP_CONFIG_PATH", None)
    env.pop("BUILD_PROFILE", None)
    result = subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(root), "epub"],
        cwd=root, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def _epub(root: Path) -> tuple[str, str]:
    with ZipFile(root / "build" / "manuscript.epub") as zf:
        names = zf.namelist()
        title = zf.read(next(n for n in names if n.endswith("title_page.xhtml"))).decode("utf-8")
        body = "".join(
            zf.read(n).decode("utf-8") for n in names if n.endswith(".xhtml") and "title_page" not in n
        )
    return title, body


@requires_pandoc
def test_credit_line_fills_titlepage_and_warnings_are_logged(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE + "ai-disclosure:\n  placement: titlepage\n")
    log = _build(root)

    assert "-- Provenance vocabulary: generative-systems v" in log
    assert '[unknownModel] contributor "Codex" model "Imaginary Model 9"' in log
    assert '"Muse Spark 2.0"' not in log  # a local overlay exception since overlay rev 2
    title, _body = _epub(root)
    assert '<div class="ai-disclosure">' in title
    assert "By Claude (Opus 5.5), Codex (GPT-6 Sol), Muse (Spark 2.0), and Codex (Imaginary Model 9), with editorial direction by John Majerus" in title


@requires_pandoc
def test_statement_wins_over_credit_line(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE + "ai-disclosure:\n  placement: copyright\n  statement: \"HAND-WRITTEN STATEMENT\"\n")
    _build(root)
    _title, body = _epub(root)
    assert "HAND-WRITTEN STATEMENT" in body
    assert "editorial direction" not in body


@requires_pandoc
def test_unlisted_silences_warning_and_validation_errors_are_logged(tmp_path):
    root = tmp_path / "p"
    metadata = PROVENANCE.replace('model: "Imaginary Model 9" }', 'model: "Imaginary Model 9", unlisted: true }')
    metadata = metadata.replace("humanPrimary", "ai")
    _project(root, metadata)
    log = _build(root)
    assert "[unknownModel]" not in log
    assert "[aiWithHuman]" in log


@requires_pandoc
def test_no_provenance_means_no_provenance_output(tmp_path):
    root = tmp_path / "p"
    _project(root, "author: [\"John Majerus\"]\n")
    log = _build(root)
    assert "-- Provenance" not in log and "provenance [" not in log
    title, body = _epub(root)
    assert "ai-disclosure" not in title and "ai-disclosure" not in body


ANSWER = {
    "creditLine": "A line only the service would write",
    "contributors": [{"index": 0, "name": "John Majerus", "model": None},
                     {"index": 1, "name": "Codex", "model": {"written": "Imaginary Model 9"}}],
    "warnings": [{"index": 1, "code": "someNewCode"}],
    "errors": ["authorNotContributor"],
    "matchTable": {"modelsDev": {"snapshot": "2027-01-02"}, "overlay": {"revision": 99}},
}


@contextmanager
def _service(body: bytes, status: int = 200):
    """A provenance-mcp stand-in; yields its base URL and the requests it got."""

    asked: list[tuple[str, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append((self.path, json.loads(self.rfile.read(int(self.headers["content-length"])))))
            self.send_response(status)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", asked
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@requires_pandoc
def test_the_services_line_and_warnings_are_used_as_they_are(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE + "ai-disclosure:\n  placement: titlepage\n")
    with (root / "iasp-config.yaml").open("a", encoding="utf-8") as config:
        config.write('provenance:\n  templates:\n    directed: "By {hosts}, guided by {author}"\n')
    with _service(json.dumps(ANSWER).encode()) as (base, asked):
        log = _build(root, PROVENANCE_BASE=base + "/")
    [(path, body)] = asked
    assert path == "/api/credit"
    assert body["provenance"]["contributors"][1] == {"name": "Claude", "model": "Claude Opus 5.5"}
    assert body["params"] == {"mixedDefault": "humanPrimary", "authors": ["John Majerus"],
                              "templates": {"directed": "By {hosts}, guided by {author}"}}
    assert '[someNewCode] contributor "Codex" model "Imaginary Model 9"' in log
    assert "[authorNotContributor]" in log and "[unknownModel]" not in log
    assert f"models.dev 2027-01-02, overlay rev 99 [{base}/]" in log
    title, _body = _epub(root)
    assert ANSWER["creditLine"] in title


@requires_pandoc
def test_a_pinned_table_is_used_without_asking_the_service(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE)
    raw = json.loads(json.dumps(load_table().raw))
    raw["overlay"].append({"label": "Imaginary Model 9", "model": None, "local": True, "systems": ["codex"]})
    (root / "pinned.json").write_text(json.dumps(raw), encoding="utf-8")
    with (root / "iasp-config.yaml").open("a", encoding="utf-8") as config:
        config.write("provenance:\n  table: pinned.json\n")
    with _service(json.dumps(ANSWER).encode()) as (base, asked):
        log = _build(root, PROVENANCE_BASE=base)
    assert asked == []
    assert "[table: pinned.json]" in log and "[unknownModel]" not in log


@requires_pandoc
def test_an_unreachable_service_falls_back_with_a_warning(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE)
    with _service(b"") as (base, _asked):
        pass  # closed again: nothing listens there now
    log = _build(root, PROVENANCE_BASE=base)
    assert f"-- Warning: Provenance: provenance-mcp at {base} gave no usable credit line" in log
    assert f"model list ({load_table().sources['modelsDev']['snapshot']}" in log and "[built in]" in log
    assert "a newer iasp-build may know it" in log
    assert "-- Provenance credit line: By Claude (Opus 5.5)" in log


@pytest.mark.parametrize("configured, expected", [
    ("", "-- Provenance: no provenance-mcp service on this network; using"),
    ("http://typo.example", "-- Warning: Provenance: provenance-mcp at http://typo.example gave no"),
])
def test_only_a_configured_service_that_is_missing_is_a_warning(monkeypatch, capsys, configured, expected):
    """People who install iasp-build without provenance-mcp get a note and a generated line."""

    def missing(*_args, **_kwargs):
        raise urllib.error.URLError(socket.gaierror(-2, "Name or service not known"))

    monkeypatch.setattr(prov, "request_credit", missing)
    monkeypatch.setenv("PROVENANCE_BASE", configured)
    credit, origin = build_book._provenance_credit({"contributors": ["Claude (Opus 5.5)"]}, [], None)
    assert (credit["creditLine"], origin) == ("Drafted with Claude (Opus 5.5)", "built in")
    assert capsys.readouterr().out.startswith(expected)


def _broken(**changes) -> bytes:
    return json.dumps({**ANSWER, **changes}).encode()


@pytest.mark.parametrize("body, status", [
    (b"<html>", 200), (b"[]", 200), (b"{}", 200), (b"\xff\xfe\x00", 200), (_broken(), 503), (_broken(), 400),
    (_broken(creditLine=5), 200), (_broken(contributors=[None]), 200), (_broken(contributors=[{"model": "x"}] * 2), 200),
    (_broken(warnings=[{"index": 2, "code": "x"}]), 200), (_broken(warnings=["x"]), 200), (_broken(errors=None), 200),
    (_broken(matchTable={"overlay": None}), 200),
])
def test_an_unusable_answer_is_refused(body, status):
    with _service(body, status) as (base, _asked):
        with pytest.raises((OSError, ValueError)):
            request_credit(base, {"contributors": ["Claude"]})


@pytest.mark.parametrize("contributor, line", [
    ({"name": "Claude Code", "model": "anthropic/claude-opus-5"}, "Drafted with Claude Code (Opus 5)"),
    ("Claude Code (Opus 5)", "Drafted with Claude Code (Opus 5)"),
    ("GitHub Copilot (mai-code-2)", "Drafted with GitHub Copilot (MAI Code 2)"),
])
def test_built_in_rules_print_what_the_service_prints(contributor, line):
    """Rules the conformance fixtures don't cover: families, and models only a reseller lists."""

    table = load_table()
    assert resolve(contributor, table)["warnings"] == []
    assert render_credit_line({"contributors": [contributor]}, table) == line
