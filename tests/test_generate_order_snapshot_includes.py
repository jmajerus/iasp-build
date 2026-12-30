"""Tests for include parsing helpers in generate_order_snapshot."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from iasp_tooling.scripts import generate_order_snapshot as gos


@pytest.fixture
def temp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(gos, "ROOT", tmp_path)
    gos.FILE_INCLUDE_CACHE.clear()
    return tmp_path


def test_parse_attr_tokens_supports_ids_classes_and_attrs():
    attr_string = "#main .include .code dir=appendices glyph=note"
    identifier, classes, attrs = gos._parse_attr_tokens(attr_string)

    assert identifier == "main"
    assert classes == ["include", "code"]
    assert attrs["dir"] == "appendices"
    assert attrs["glyph"] == "note"


def test_discover_include_blocks_returns_only_include_sections(temp_root):
    source_file = temp_root / "chapters" / "test.md"
    source_file.parent.mkdir(parents=True, exist_ok=True)
    source_file.write_text(
        """
Intro paragraph
::: {#first .include dir=appendices}
:::

::: {.note}
:::
""".strip()
    )

    blocks = gos._discover_include_blocks("chapters/test.md")
    assert len(blocks) == 1

    block = blocks[0]
    assert block.identifier == "first"
    assert "include" in block.classes
    assert block.attrs["dir"] == "appendices"
    assert block.source == "chapters/test.md"


def test_build_include_node_expands_directory_targets(temp_root):
    extras_dir = temp_root / "appendices"
    extras_dir.mkdir(parents=True, exist_ok=True)
    (extras_dir / "b.md").write_text("Body B", encoding="utf-8")
    (extras_dir / "a.md").write_text("Body A", encoding="utf-8")

    include = gos.IncludeBlock(
        identifier="dir-include",
        classes=["include"],
        attrs={"dir": "appendices"},
        source="chapters/test.md",
        line_number=3,
    )

    class DummyOrder:
        def label_for(self, rel_path: str) -> str:
            return f"Label for {rel_path}"

    parent_dir = temp_root / "chapters"
    parent_dir.mkdir(parents=True, exist_ok=True)

    node = gos._build_include_node(
        include,
        parent_dir=parent_dir,
        depth=1,
        max_depth=2,
        order_data=DummyOrder(),
        visited=set(),
    )

    assert node is not None
    assert node.kind == "include"
    assert node.note is None
    assert [child.label for child in node.children] == [
        "Label for appendices/a.md",
        "Label for appendices/b.md",
    ]
    assert all(child.kind == "include-file" for child in node.children)
    assert all(child.children == [] for child in node.children)


@pytest.mark.parametrize("attrs", [
    {"path": "parts", "mode": "dir"},
    {"path": "parts", "data-mode": "dir"},
    {"path": "parts/"},
    {"src": "parts"},
])
def test_path_naming_a_folder_is_expanded_like_dir(temp_root, attrs):
    (temp_root / "parts").mkdir()
    for name in ("b.md", "a.md", "notes.txt"):
        (temp_root / "parts" / name).write_text("Body\n", encoding="utf-8")

    class DummyOrder:
        def label_for(self, rel_path: str) -> str:
            return rel_path

    def build(attributes):
        block = gos.IncludeBlock(None, ["include"], attributes, "a.md", 1)
        return gos._build_include_node(block, temp_root, 1, 2, DummyOrder(), set())

    node = build(attrs)
    assert node.note is None
    assert "(directory" in node.label
    assert [child.path for child in node.children] == ["parts/a.md", "parts/b.md"]
    assert node.children == build({"dir": "parts"}).children


@pytest.mark.parametrize("attrs", [{"path": "gone", "mode": "dir"}, {"path": "gone/"}, {"src": "gone/"}])
def test_missing_folder_in_path_is_noted(temp_root, attrs):
    block = gos.IncludeBlock(None, ["include"], attrs, "a.md", 1)
    node = gos._build_include_node(block, temp_root, 1, 2, None, set())
    assert node.note == f"Directory not found: {attrs.get('path') or attrs['src']}"
    assert "(directory" in node.label
    assert node.children == []


@pytest.mark.skipif(shutil.which("pandoc") is None, reason="Pandoc is required")
def test_build_succeeds_with_a_folder_in_path(tmp_path):
    (tmp_path / "parts").mkdir()
    for name, text in {
        "book-order.txt": "a.md\n",
        "metadata.yaml": "title: T\nlang: en-US\n",
        "iasp-config.yaml": "toc:\n  enabled: false\n",
        "a.md": '# A\n\n::: {.include path="parts" mode="dir"}\n:::\n',
        "parts/p.md": "Text from the folder.\n",
    }.items():
        (tmp_path / name).write_text(text, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(tmp_path), "docx"],
        cwd=PROJECT_ROOT, env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "parts/p.md" in (tmp_path / "build" / "book-order.generated.md").read_text(encoding="utf-8")
    docx = next((tmp_path / "build").rglob("*.docx"))
    plain = subprocess.run(["pandoc", str(docx), "-t", "plain"], check=True, capture_output=True, text=True).stdout
    assert "Text from the folder." in plain
