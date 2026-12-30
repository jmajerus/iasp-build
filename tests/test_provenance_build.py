"""Build integration of `provenance` metadata (warnings, credit line, precedence)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from zipfile import ZipFile

import pytest

from iasp_tooling.provenance import fetch_table, load_table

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


@contextmanager
def _service(body: bytes, status: int = 200):
    """A provenance-mcp stand-in; yields its base URL and the paths asked for."""

    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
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


def _table_with(label: str) -> bytes:
    raw = json.loads(json.dumps(load_table().raw))
    raw["overlay"].append({"label": label, "model": None, "local": True, "systems": ["codex"]})
    return json.dumps(raw).encode("utf-8")


@requires_pandoc
def test_a_model_just_added_to_the_service_is_known_without_a_release(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE + "ai-disclosure:\n  placement: titlepage\n")
    with _service(_table_with("Imaginary Model 9")) as (base, asked):
        log = _build(root, PROVENANCE_BASE=base + "/")
    assert asked == ["/api/match-table"]
    assert f"[live from {base}/]" in log
    assert "[unknownModel]" not in log and "saved with iasp-build" not in log


@requires_pandoc
def test_a_pinned_table_is_used_without_asking_the_service(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE)
    (root / "pinned.json").write_bytes(_table_with("Imaginary Model 9"))
    with (root / "iasp-config.yaml").open("a", encoding="utf-8") as config:
        config.write("provenance:\n  table: pinned.json\n")
    with _service(b"{}") as (base, asked):
        log = _build(root, PROVENANCE_BASE=base)
    assert asked == []
    assert "[table: pinned.json]" in log and "[unknownModel]" not in log


@requires_pandoc
def test_an_unreachable_service_falls_back_to_the_saved_copy_and_says_so(tmp_path):
    root = tmp_path / "p"
    _project(root, PROVENANCE)
    with _service(b"") as (base, _asked):
        pass  # closed again: nothing listens there now
    log = _build(root, PROVENANCE_BASE=base)
    saved = load_table().sources["modelsDev"]["snapshot"]
    assert f"using the copy saved with iasp-build ({saved}" in log and "[saved copy]" in log
    assert "-- Provenance credit line: By Claude (Opus 5.5)" in log


@pytest.mark.parametrize("body, status", [
    (b"<html>", 200), (b"[]", 200), (b'{"schema": 2}', 200), (b"{}", 503), (b"\xff\xfe\x00", 200),
    (json.dumps({"schema": 1, "sources": {}, **{k: [{}] for k in ("providers", "systems", "makers", "models", "overlay")}}).encode(), 200),
    (json.dumps({"schema": 1, "sources": {}, "providers": [], "systems": [], "makers": [], "models": [], "overlay": []}).encode(), 200),
])
def test_an_unusable_answer_is_refused(body, status):
    with _service(body, status) as (base, _asked):
        with pytest.raises((OSError, ValueError)):
            fetch_table(base)
