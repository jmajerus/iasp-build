"""Refreshing the saved match table for a release."""

from __future__ import annotations

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from iasp_tooling.scripts import refresh_match_table as refresh

SAVED = json.loads(refresh.TABLE_TARGET.read_bytes())


@pytest.fixture
def saved(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "match-table.json"
    path.write_text(json.dumps(SAVED), encoding="utf-8")
    monkeypatch.setattr(refresh, "TABLE_TARGET", path)
    return path


@pytest.fixture
def serve():
    """Serve one answer; returns its URL."""

    servers = []

    def start(body: bytes, status: int = 200, headers: dict[str, str] | None = None) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                agent = self.headers["user-agent"]
                self.send_response(403 if agent.startswith("Python-urllib") else status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}/match-table.json"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _newer(**changes) -> dict:
    table = copy.deepcopy(SAVED)
    table["sources"]["overlay"]["revision"] += 1
    table["sources"]["modelsDev"] = {"snapshot": "2999-01-02", "syncedAt": "2999-01-02T03:04:05.000Z", "followed": True}
    table.update(changes)
    return table


def test_a_newer_table_replaces_the_saved_one(saved, serve, capsys):
    body = json.dumps(_newer(overlay=[*SAVED["overlay"], {"label": "Imaginary Model 9", "model": None, "local": True}])).encode()
    before = saved.read_bytes()
    url = serve(body)
    refresh.main(["--url", url, "--check"])
    assert saved.read_bytes() == before
    assert "::warning::The saved match table is out of date: 1 new model (Imaginary Model 9)." in capsys.readouterr().out
    refresh.main(["--url", url])
    assert saved.read_bytes() == body, "stored as served"
    assert "2999-01-02" in capsys.readouterr().out


def test_only_a_later_sync_date_is_no_change(saved, serve, capsys):
    before = saved.read_bytes()
    refresh.main(["--url", serve(json.dumps(_newer()).encode())])
    assert saved.read_bytes() == before
    assert "is current" in capsys.readouterr().out


def _older_revision() -> dict:
    table = _newer()
    table["sources"]["overlay"]["revision"] = 1
    return table


def _older_date() -> dict:
    table = _newer()
    table["sources"]["modelsDev"] = {"snapshot": "2026-01-01"}
    return table


@pytest.mark.parametrize("body, status, headers, message", [
    (b"<html>Just a moment...</html>", 403, {"cf-mitigated": "challenge"}, "bot protection"),
    (b"", 503, {}, "Could not download"),
    (b"<html>", 200, {}, "not JSON"),
    (json.dumps(_newer(schema=2)).encode(), 200, {}, "schema-1"),
    (json.dumps(_newer(overlay=SAVED["overlay"][:5])).encode(), 200, {}, "incomplete: 5 overlay"),
    (json.dumps(_older_revision()).encode(), 200, {}, "older"),
    (json.dumps(_older_date()).encode(), 200, {}, "older"),
])
def test_a_bad_download_fails_and_changes_nothing(saved, serve, body, status, headers, message):
    before = saved.read_bytes()
    with pytest.raises(SystemExit, match=message):
        refresh.main(["--url", serve(body, status, headers)])
    assert saved.read_bytes() == before
