"""The bibliography is compared with a Zotero collection, never written."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from iasp_tooling.lib import zotero_check

EXPORT = """\
@book{smith2001,
  title = {One},
  year = 2001,
  journal = {J. Long Name}
}

@book{jones2002,
  title = {Two},
  ids = {oldjones}
}
"""
# The same entries as an automatic export with its own settings writes them.
FILE = EXPORT.replace("journal = {J. Long Name}", "journal = {J. L. N.},\n  url = {https://x.org}")
COLLECTIONS = [
    {"key": "AAAA1111", "name": "Books", "parentCollection": False},
    {"key": "BBBB2222", "name": "Mine", "parentCollection": "AAAA1111"},
    {"key": "CCCC3333", "name": "Drafts", "parentCollection": "AAAA1111"},
    {"key": "DDDD4444", "name": "Drafts", "parentCollection": "BBBB2222"},
]


@pytest.fixture
def zotero(monkeypatch):
    """A stand-in for Zotero with Better BibTeX. ``empty`` answers come first."""

    class Handler(BaseHTTPRequestHandler):
        def answer(self, text):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(text.encode())

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.answer(json.dumps({"result": [{"id": 1, "name": "My Library", "collections": COLLECTIONS},
                                               {"id": 7, "name": "Team", "collections": []}]}))

        def do_GET(self):
            server.requests.append(self.path)
            if server.drop:
                return self.connection.close()
            if server.status != 200:
                return self.send_error(server.status)
            if server.empty:
                server.empty -= 1
                return self.answer("")
            self.answer(server.export)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.empty, server.export, server.status, server.drop = [], 0, EXPORT, 200, False
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(zotero_check.time, "sleep", lambda seconds: None)
    monkeypatch.delenv(zotero_check.SKIP_ENV, raising=False)
    yield server
    server.shutdown()
    server.server_close()


def run_build(root, *args):
    env = {k: v for k, v in os.environ.items() if k not in {"IASP_CONFIG_PATH", "BUILD_PROFILE", zotero_check.SKIP_ENV}}
    return subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(root), *args],
        env=env | {"PYTHONPATH": str(Path(__file__).resolve().parents[1])}, capture_output=True, text=True,
    )


def config(server, **settings):
    return {"bibliography": {"zotero": {"collection": "Books/Mine", "url": server.url, **settings}}}


def check(root, settings, **kwargs):
    return zotero_check.check(root, settings, sleep=kwargs.pop("sleep", lambda seconds: None), **kwargs)


def test_export_settings_are_not_differences(zotero, tmp_path, capsys):
    (tmp_path / "references.bib").write_text(FILE, encoding="utf-8")
    assert check(tmp_path, config(zotero))
    assert "matches the Zotero collection Books/Mine (2 entries)" in capsys.readouterr().out
    assert zotero.requests == ["/better-bibtex/export/collection?/1/BBBB2222.bibtex"]


def test_an_old_file_stops_the_build_and_is_not_changed(zotero, tmp_path, capsys):
    path = tmp_path / "references.bib"
    old = "@book{smith2001, title = {Old}, year = 2001}\n@book{gone1999, title = {G}}\n"
    path.write_text(old, encoding="utf-8")
    assert not check(tmp_path, config(zotero))
    output = capsys.readouterr().out
    assert "only in Zotero: jones2002" in output
    assert "only in references.bib: gone1999" in output
    assert "different: smith2001 (title)" in output
    assert path.read_text(encoding="utf-8") == old


def test_waits_for_the_automatic_export(zotero, tmp_path):
    path = tmp_path / "references.bib"
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            path.write_text(FILE, encoding="utf-8")

    assert check(tmp_path, config(zotero), sleep=sleep)
    assert len(waits) == 3


def test_when_stale_can_be_a_warning(zotero, tmp_path, capsys):
    warnings: list[str] = []
    assert check(tmp_path, config(zotero, when_stale="warn", wait=0), warnings=warnings)
    assert "-- Warning: references.bib does not match" in capsys.readouterr().out
    assert warnings == ["references.bib does not match the Zotero collection Books/Mine."]


def test_an_empty_answer_is_asked_again(zotero, tmp_path):
    (tmp_path / "references.bib").write_text(FILE, encoding="utf-8")
    zotero.empty = 2
    assert check(tmp_path, config(zotero), required=True)


@pytest.mark.parametrize(("fault", "message"), [
    ({"empty": 99}, "Zotero kept returning an empty answer"),
    ({"status": 404}, "Better BibTeX did not answer"),
    ({"status": 500}, "error 500"),
    ({"drop": True}, "Zotero stopped answering"),
    ({"export": "% nothing here"}, "had no entries"),
])
def test_a_running_zotero_that_fails_always_stops_the_build(zotero, tmp_path, capsys, fault, message):
    (tmp_path / "references.bib").write_text(FILE, encoding="utf-8")
    vars(zotero).update(fault)
    assert not check(tmp_path, config(zotero, when_unavailable="warn", when_stale="warn"))
    output = capsys.readouterr().out
    assert "!! references.bib could not be compared with Zotero" in output and message in output
    assert "SKIP_ZOTERO_CHECK=1" in output


def test_zotero_not_running_stops_unless_set_to_warn(tmp_path, capsys):
    entry = {"collection": "Mine", "url": "http://127.0.0.1:9"}
    assert not check(tmp_path, {"bibliography": {"zotero": entry}})
    output = capsys.readouterr().out
    assert "!! references.bib could not be compared with Zotero: Zotero is not running" in output
    assert "Start Zotero and build again" in output and "when_unavailable" in output

    warnings: list[str] = []
    lenient = {"bibliography": {"zotero": entry | {"when_unavailable": "warn"}}}
    assert check(tmp_path, lenient, warnings=warnings)
    assert "-- Warning: references.bib was not compared with Zotero: Zotero is not running" in capsys.readouterr().out
    assert len(warnings) == 1
    assert not check(tmp_path, lenient, required=True)


@pytest.mark.parametrize("name", ["Mine", "Books/Mine", "BBBB2222"])
def test_a_collection_can_be_a_name_path_or_key(zotero, name):
    assert zotero_check._find_collection(zotero.url, None, name) == (1, "BBBB2222", "Books/Mine")


@pytest.mark.parametrize(("settings", "message"), [
    ({"collection": "Drafts"}, "several Zotero collections match"),
    ({"collection": "Nope"}, "no collection 'Nope'"),
    ({"library": "Other"}, "no library 'Other'"),
    ({"colection": "x"}, "unknown settings: colection"),
    ({"when_stale": "maybe"}, "when_stale must be"),
    ({"when_unavailable": "maybe"}, "when_unavailable must be"),
    ({"wait": "soon"}, "wait must be"),
    ({"wait": float("inf")}, "wait must be"),
    ({"wait": float("nan")}, "wait must be"),
])
def test_wrong_settings_stop_the_build(zotero, tmp_path, capsys, settings, message):
    assert not check(tmp_path, config(zotero, **settings))
    assert message in capsys.readouterr().out


def test_off_unless_set_and_can_be_skipped(tmp_path, monkeypatch, capsys):
    settings = {"bibliography": {"zotero": {"collection": "Mine", "url": "http://127.0.0.1:9"}}}
    assert check(tmp_path, {})
    assert capsys.readouterr().out == ""
    assert not check(tmp_path, {}, required=True)

    monkeypatch.setenv(zotero_check.SKIP_ENV, "1")
    assert check(tmp_path, {}) and check(tmp_path, settings)
    assert capsys.readouterr().out.count("was not compared with Zotero (SKIP_ZOTERO_CHECK=1)") == 1


@pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")
@pytest.mark.parametrize("text", ["Text.", "[@nosuch2000]"])
def test_a_warning_is_repeated_at_the_end_of_the_build(tmp_path, text):
    (tmp_path / "iasp-config.yaml").write_text(json.dumps({
        "toc": {"enabled": False},
        "bibliography": {"zotero": {"collection": "Mine", "url": "http://127.0.0.1:9", "when_unavailable": "warn"}},
    }), encoding="utf-8")
    (tmp_path / "metadata.yaml").write_text("title: T\nlang: en-US\n", encoding="utf-8")
    (tmp_path / "book-order.txt").write_text("a.md\n", encoding="utf-8")
    (tmp_path / "a.md").write_text(f"# A\n\n{text}\n", encoding="utf-8")
    result = run_build(tmp_path, "docx")
    assert result.returncode == (text != "Text.")  # The second build fails, and still says it.
    assert result.stdout.count("references.bib was not compared with Zotero") == 2
    assert "was not compared with Zotero" in result.stdout.rstrip().splitlines()[-1]


def test_a_stopped_build_has_not_run_hooks_or_generated_files(zotero, tmp_path):
    hook = tmp_path / "scripts" / "pre_build_hooks" / "hook.py"
    hook.parent.mkdir(parents=True)
    hook.write_text("open('hook-ran', 'w')\n", encoding="utf-8")
    settings = config(zotero, wait=0) | {"layout": {"running_headers": {"body": True}}}
    (tmp_path / "iasp-config.yaml").write_text(json.dumps(settings), encoding="utf-8")
    (tmp_path / "build-profiles.json").write_text(
        '{"default": {"metadata": ["metadata.yaml"]}, "annex": {"extends": "default", "metadata": []}}', encoding="utf-8"
    )
    (tmp_path / "metadata.yaml").write_text("title: T\nlang: en-US\n", encoding="utf-8")
    before = sorted(tmp_path.rglob("*"))
    result = run_build(tmp_path, "--profile", "annex", "epub")
    assert result.returncode == 1
    assert "does not match the Zotero collection" in result.stdout
    assert sorted(tmp_path.rglob("*")) == before
