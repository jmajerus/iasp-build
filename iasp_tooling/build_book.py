#!/usr/bin/env python3
"""
build_book.py

Cross-platform build script for long-form Markdown/EPUB/PDF projects.

Usage:
    python build_book.py epub
    python build_book.py pdf
    python build_book.py all         # epub + pdf

    python build_book.py draft-epub  # EPUB without Lua filter (faster)
    python build_book.py draft-pdf   # PDF without Lua filter (faster)
    python build_book.py draft-all   # both, without Lua filter

    python build_book.py docx        # DOCX (Word) build
    python build_book.py rtf         # RTF build for proofreaders

    python build_book.py pdf-chapters    # build every entry in book-order.txt individually
    python build_book.py chapter path/to/file.md  # build a single Markdown file
    python build_book.py article path/or-slug [output] [--with-bibliography]
        # build a standalone article PDF (bibliography suppressed by default)
    python build_book.py article-md path/or-slug [output]
        # build a fully expanded Markdown article for Ghost or similar platforms
    python build_book.py articles   # build every single-source article (incremental)
    python build_book.py articles-md # build expanded Markdown for every article

    python build_book.py quote-playground  # tiny fixture for quote styling

    python build_book.py check-citations [--json]  # citations missing from the bibliography
    python build_book.py check-commit   # the same, for what is about to be committed
    python build_book.py install-hook   # run check-commit before every commit
    python build_book.py check-zotero   # compare the bibliography with Zotero

Environment Variables:
    OPTIMIZE_PDF=0          Disable post-processing PDF optimization (enabled by
                            default). Linearization is required for Adobe Document
                            Cloud (Google Drive viewer). Only disable for debugging
                            or when build speed is critical.
    
    BUILD_PROFILE=name      Select a named build profile from build-profiles.json
    
    SKIP_EPUBCHECK=1        Skip EPUB validation after building

    SKIP_ZOTERO_CHECK=1     Build without comparing the bibliography with Zotero
"""

import contextlib
import copy
import itertools
import json
import os
import re
import sys
import shutil
import subprocess
import tempfile
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from . import __version__
from .lib import config as iasp_config
from .lib import commit_check, layout_overrides, profile_metadata, vscode_tasks, zotero_check
from .lib.background_palettes import select_luma_offset
from .lib.bibtex import bibliography_keys_from_text
from .lib.order_sources import BookOrderData, load_book_order, normalize_path
from .lib.container_walker import flatten_nodes, walk_order_entries, write_wrapper_metadata
from .paths import TOOLING_ROOT, project_environment, project_root
from .preprocess import config as preprocess_config
from .scripts.ghost_export import GhostExporter

ROOT = project_root()
BUILD_DIR = ROOT / "build"
ANNEX_OUTPUT_DIR = BUILD_DIR / "annexes"
ARTICLE_OUTPUT_DIR = BUILD_DIR / "articles"
GHOST_OUTPUT_DIR = BUILD_DIR / "ghost"
ARTICLES_DIR = ROOT / "articles"
ARTICLE_SUFFIXES = {".md", ".markdown"}

DEBUG_TEX = BUILD_DIR / "debug.tex"
TITLEPAGE_NOTICE_TEX = BUILD_DIR / "titlepage-notice.tex"
BOOK_ORDER = ROOT / "book-order.txt"
STYLES_DIR = TOOLING_ROOT / "styles"
CSS_SHARED = STYLES_DIR / "styles-shared.css"
CSS_EPUB = STYLES_DIR / "styles-epub.css"
CSS_OVERRIDE = BUILD_DIR / layout_overrides.CSS_OVERRIDE_NAME
PDF_LAYOUT_OVERRIDES = BUILD_DIR / layout_overrides.PDF_OVERRIDE_NAME
BASE_CSS_FILES = [CSS_SHARED, CSS_EPUB]
IASP_FILTER = TOOLING_ROOT / "lua" / "iasp-semantics.lua"
CATALOG_COLLECTIONS_FILTER = TOOLING_ROOT / "lua" / "catalog_collections.lua"
CHAPTER_FILTER = TOOLING_ROOT / "lua" / "chapter_headings.lua"
TITLE_FROM_HEADING_FILTER = TOOLING_ROOT / "lua" / "title_from_first_heading.lua"
RUNNING_HEAD_FILTER = TOOLING_ROOT / "lua" / "running_headers.lua"
REFERENCES_RUNNING_HEAD_FILTER = TOOLING_ROOT / "lua" / "references_running_head.lua"
PROFILE_VISIBILITY_FILTER = TOOLING_ROOT / "lua" / "profile_visibility.lua"
TITLEPAGE_NOTICE_FILTER = TOOLING_ROOT / "lua" / "titlepage_notice.lua"
METADATA_JSON = ROOT / "metadata.json"
METADATA_YAML = ROOT / "metadata.yaml"
BUILD_PROFILES_FILE = ROOT / "build-profiles.json"
METADATA_GENERATOR = TOOLING_ROOT / "scripts" / "generate_metadata_json.py"
BUILD_METADATA_JSON = BUILD_DIR / "build-metadata.json"
INHERITED_METADATA_JSON = BUILD_DIR / "inherited-metadata.json"
MERGED_METADATA_JSON = BUILD_DIR / "merged-metadata.json"
BUILD_STATE_FILE = ROOT / ".build-info.json"
TAGGER    = TOOLING_ROOT / "tag_by_dir.py"   # our semantic-tagging helper
LATEX_DIR = TOOLING_ROOT / "latex"
PDF_HEADER = LATEX_DIR / "pdf-header.tex"
BLOCKQUOTE_STYLE = LATEX_DIR / "box-blockquote.tex"
SENTINEL_HEADER = LATEX_DIR / "sentinel-logging.tex"
TOC_GENERATOR = TOOLING_ROOT / "scripts" / "generate_toc.py"
ORDER_SNAPSHOT_GENERATOR = TOOLING_ROOT / "scripts" / "generate_order_snapshot.py"
COVER_IMAGE = ROOT / "cover.jpg"
QUOTE_FIXTURE = ROOT / "tests" / "quote-playground.md"
CHAPTER_OUTPUT_DIR = BUILD_DIR / "chapters"
CONTAINER_WRAPPERS_JSON = BUILD_DIR / "container-wrappers.json"
PRE_BUILD_HOOKS_DIR = ROOT / "scripts" / "pre_build_hooks"

DEFAULT_OUTPUT_BASENAME = "manuscript"

EPUB_OUT = BUILD_DIR / f"{DEFAULT_OUTPUT_BASENAME}.epub"
PDF_OUT_SCREEN = BUILD_DIR / f"{DEFAULT_OUTPUT_BASENAME}.pdf"
PDF_OUT_PRINT  = BUILD_DIR / f"{DEFAULT_OUTPUT_BASENAME}-print.pdf"
DOCX_OUT = BUILD_DIR / f"{DEFAULT_OUTPUT_BASENAME}.docx"
RTF_OUT = BUILD_DIR / f"{DEFAULT_OUTPUT_BASENAME}.rtf"
QUOTE_PLAYGROUND_PDF = BUILD_DIR / "quote-playground.pdf"
QUOTE_PLAYGROUND_TEX = BUILD_DIR / "quote-playground.tex"
EPUBCHECK_PROFILE = "EPUB_3.3"
PDF_PAGE_COUNT_CACHE = BUILD_DIR / "pdf-page-counts.json"

PANDOC_MARKDOWN_INPUT = "markdown+fancy_lists+fenced_divs+header_attributes+link_attributes+smart"

CONFIG = iasp_config.load_config()


def _config_section(name: str) -> dict[str, Any]:
    value = CONFIG.get(name)
    return value if isinstance(value, dict) else {}


def _config_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, bool):
        return value
    return default


def _config_int(value: Any, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def _config_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        items = [str(item).strip() for item in value]
        return [item for item in items if item]
    if isinstance(value, str):
        stripped = value.strip()
        return [stripped] if stripped else []
    return []


def _config_float(
    value: Any,
    default: float,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


PREPROCESS_SETTINGS = _config_section("preprocessor")
TOC_SETTINGS = _config_section("toc")
LAYOUT_SETTINGS = _config_section("layout")
TASK_SETTINGS = _config_section("tasks")
PREPROCESS_ACTIVE = preprocess_config.is_enabled()
TOC_ENABLED = _config_bool(TOC_SETTINGS.get("enabled"), True)
TOC_INCLUDE_APPENDICES = _config_bool(TOC_SETTINGS.get("include_appendices"), True)
TOC_MAX_DEPTH = _config_int(TOC_SETTINGS.get("max_depth"), 3, minimum=1, maximum=6)


def _resolve_annex_settings() -> dict[str, Any]:
    layout_annex = LAYOUT_SETTINGS.get("annexes")
    layout_annex = layout_annex if isinstance(layout_annex, dict) else {}
    top_level = _config_section("annexes")
    settings = dict(layout_annex)
    settings.update(top_level)
    return settings


ANNEX_SETTINGS = _resolve_annex_settings()
ANNEX_IDS = _config_list(ANNEX_SETTINGS.get("annex_ids"))


def _discover_annex_orders() -> list[Path]:
    annex_root = ROOT / "annexes"
    if not annex_root.exists():
        return []
    candidates = sorted(annex_root.glob("*/book-order.txt"))
    return [path.resolve() for path in candidates if path.is_file()]


@dataclass
class BuildProfile:
    name: str
    order_file: Path
    metadata_files: list[Path]
    cover_image: Path | None
    output_basename: str
    # Page for digital (non-print) PDFs. Print builds always use KDP trim.
    pdf_page: str = "letter"
    # From "extends": the parent's metadata that applies beneath this
    # profile's own files, and merged values that apply above them.
    extends: str | None = None
    inherited_metadata: dict[str, Any] = field(default_factory=dict)
    merged_metadata: dict[str, Any] = field(default_factory=dict)
    withheld_keys: list[str] = field(default_factory=list)


# Page size and margins for digital PDFs, by the profile's pdf_page.
# Named for the page, not a device: a portrait page this size suits a
# desktop monitor at fit-width.
PDF_PAGES = {
    "letter": "paperwidth=8.5in,paperheight=11in,margin=1in",
    "a4": "paperwidth=210mm,paperheight=297mm,margin=1in",
    # Trade paperback shape, for proofing against the printed book.
    "6x9": "paperwidth=6in,paperheight=9in,margin=1.1in",
}

PROFILE: BuildProfile | None = None
PROFILE_METADATA_FILES: list[Path] = [METADATA_JSON, METADATA_YAML]


def _resolve_profile_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = (ROOT / path).resolve()
    return path


def _read_profile_definitions() -> dict[str, dict[str, Any]]:
    if not BUILD_PROFILES_FILE.exists():
        return {}

    try:
        raw = json.loads(BUILD_PROFILES_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"-- Warning: Unable to load build profiles from {BUILD_PROFILES_FILE}: {exc}")
        return {}

    if not isinstance(raw, dict):
        print(f"-- Warning: build profiles file must contain a JSON object (found {type(raw).__name__})")
        return {}

    profiles: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(value, dict):
            profiles[key] = value
    return profiles


def _profile_metadata_files(entry: dict[str, Any]) -> list[Path]:
    value = entry.get("metadata")
    if value is None:
        # A profile that extends another gets the project's metadata from it.
        return [] if entry.get("extends") else [METADATA_JSON, METADATA_YAML]
    if isinstance(value, list):
        return [_resolve_profile_path(str(item)) for item in value]
    return [_resolve_profile_path(str(value))]


def _profile_chain(name: str, definitions: dict[str, dict[str, Any]]) -> list[str]:
    """``name`` followed by the profiles it extends, nearest first."""

    chain = [name]
    while parent := definitions[chain[-1]].get("extends"):
        parent = str(parent)
        if parent not in definitions:
            raise profile_metadata.MetadataError(f"'{chain[-1]}' extends unknown profile '{parent}'")
        if parent in chain:
            raise profile_metadata.MetadataError(f"profiles extend each other in a loop: {' -> '.join([*chain, parent])}")
        chain.append(parent)
    return chain


def _load_source_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    """The metadata a profile sets itself.

    metadata.json is generated from metadata.yaml, but only later in the
    build (ensure_metadata_json), so here it can be missing or out of date.
    Read its source instead.
    """

    files = _profile_metadata_files(entry)
    if METADATA_YAML.exists():
        files = [METADATA_YAML if path == METADATA_JSON else path for path in files]
    return profile_metadata.load_metadata(files)


@dataclass
class _ResolvedMetadata:
    effective: dict[str, Any] = field(default_factory=dict)
    inherited: dict[str, Any] = field(default_factory=dict)
    merged: dict[str, Any] = field(default_factory=dict)
    withheld: list[str] = field(default_factory=list)


def _resolve_metadata(chain: list[str], definitions: dict[str, dict[str, Any]]) -> _ResolvedMetadata:
    """The first profile's metadata, and what it takes from the rest of ``chain``."""

    resolved = _ResolvedMetadata()
    for name in reversed(chain):
        entry = definitions[name]
        own = _load_source_metadata(entry)
        exclude = entry.get("inherit_except") or []
        if isinstance(exclude, str):
            exclude = [exclude]
        inherited, merged, withheld = profile_metadata.inherit(resolved.effective, own, map(str, exclude))
        resolved = _ResolvedMetadata({**inherited, **own, **merged}, inherited, merged, withheld)
    return resolved


def load_build_profile(profile_name: str | None) -> BuildProfile:
    definitions = _read_profile_definitions()
    resolved_name = profile_name or None

    if not definitions:
        if profile_name:
            print(f"!! Requested build profile '{profile_name}' but {BUILD_PROFILES_FILE} was not found or is empty.")
            sys.exit(1)
        return BuildProfile(
            name=profile_name or "default",
            order_file=BOOK_ORDER,
            metadata_files=[METADATA_JSON, METADATA_YAML],
            cover_image=COVER_IMAGE,
            output_basename=DEFAULT_OUTPUT_BASENAME,
        )

    if resolved_name is None:
        if "default" in definitions:
            resolved_name = "default"
        else:
            resolved_name = next(iter(definitions.keys()))

    entry = definitions.get(resolved_name)
    if entry is None:
        available = ", ".join(sorted(definitions.keys())) or "<none>"
        print(f"!! Unknown build profile '{resolved_name}'. Available profiles: {available}")
        sys.exit(1)

    try:
        chain = _profile_chain(resolved_name, definitions)
        # Without a parent there is nothing to work out; Pandoc reads the files.
        resolved = _resolve_metadata(chain, definitions) if len(chain) > 1 else _ResolvedMetadata()
    except profile_metadata.MetadataError as exc:
        print(f"!! Build profile '{resolved_name}' cannot inherit metadata: {exc}")
        sys.exit(1)

    order_value = entry.get("order_file") or entry.get("order") or "book-order.txt"
    order_path = _resolve_profile_path(str(order_value))

    cover_value = entry.get("cover") or entry.get("cover_image")
    cover_path = _resolve_profile_path(str(cover_value)) if cover_value else None

    basename = str(entry.get("output_basename") or entry.get("output") or DEFAULT_OUTPUT_BASENAME)

    pdf_page = str(next((definitions[n]["pdf_page"] for n in chain if definitions[n].get("pdf_page")), "letter"))
    if pdf_page not in PDF_PAGES:
        allowed = ", ".join(f'"{page}"' for page in PDF_PAGES)
        print(f"!! Build profile '{resolved_name}' has pdf_page {pdf_page!r}; use one of {allowed}.")
        sys.exit(1)

    return BuildProfile(
        name=resolved_name,
        order_file=order_path,
        metadata_files=_profile_metadata_files(entry),
        cover_image=cover_path,
        output_basename=basename,
        pdf_page=pdf_page,
        extends=chain[1] if len(chain) > 1 else None,
        inherited_metadata=resolved.inherited,
        merged_metadata=resolved.merged,
        withheld_keys=resolved.withheld,
    )


def _write_inherited_metadata(profile: BuildProfile) -> list[Path]:
    """Write what ``profile`` inherits; return its metadata files in order.

    Pandoc lets a later metadata file replace an earlier one's keys, so
    inherited values go before the profile's own files and merged values after.
    """

    files = list(profile.metadata_files)
    for path, values, position in (
        (INHERITED_METADATA_JSON, profile.inherited_metadata, 0),
        (MERGED_METADATA_JSON, profile.merged_metadata, len(files) + 1),
    ):
        if not values:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(values, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        files.insert(position, path)
    return files


def report_inheritance(profile: BuildProfile) -> None:
    if not profile.extends:
        return
    taken = sorted({*profile.inherited_metadata, *profile.merged_metadata})
    print(f"-- Profile '{profile.name}' extends '{profile.extends}'")
    print(f"--   inherited: {', '.join(taken) or 'nothing'}")
    if profile.withheld_keys:
        print(f"--   not inherited: {', '.join(sorted(profile.withheld_keys))}")


def digital_pdf_geometry() -> str:
    """Geometry for digital PDFs from the active profile's pdf_page."""

    page = PROFILE.pdf_page if PROFILE is not None else "letter"
    return f"{PDF_PAGES[page]},twoside=false"


def apply_profile(profile: BuildProfile) -> None:
    global PROFILE, BOOK_ORDER, PROFILE_METADATA_FILES
    global COVER_IMAGE, EPUB_OUT, PDF_OUT_SCREEN, PDF_OUT_PRINT, DOCX_OUT, RTF_OUT

    PROFILE = profile
    BOOK_ORDER = profile.order_file
    PROFILE_METADATA_FILES = _write_inherited_metadata(profile)
    COVER_IMAGE = profile.cover_image

    output_root = BUILD_DIR
    if profile.name and profile.name != "default":
        output_root = ANNEX_OUTPUT_DIR

    output_root.mkdir(parents=True, exist_ok=True)

    basename = profile.output_basename or DEFAULT_OUTPUT_BASENAME
    EPUB_OUT = output_root / f"{basename}.epub"
    PDF_OUT_SCREEN = output_root / f"{basename}.pdf"
    PDF_OUT_PRINT = output_root / f"{basename}-print.pdf"
    DOCX_OUT = output_root / f"{basename}.docx"
    RTF_OUT = output_root / f"{basename}.rtf"

NAV_LINK_PATTERN = re.compile(r'(?P<prefix>href=")text/#(?P<ident>[^"#]+)(?P<suffix>")')
NCX_LINK_PATTERN = re.compile(r'(?P<prefix>content src=")text/#(?P<ident>[^"#]+)(?P<suffix>")')
ID_ATTR_PATTERN = re.compile(r'id="([^"\s]+)"')
# As Pandoc reads keys: punctuation counts only singly and inside the key, so
# the full stop in "says @smith2004." is not part of it.
CITATION_PATTERN = re.compile(r'(?<![\w\\])@(\w+(?:[:.#$%&\-+?<>~/]\w+)*)')
INCLUDE_PATTERN = re.compile(r"\{([^{}]*\.include(?![\w-])[^{}]*)\}")
FENCE_PATTERN = re.compile(r"\s*(`{3,}|~{3,})(.*)")
ATTRIBUTE_PATTERN = re.compile(r"""([\w-]+)=(?:"([^"]*)"|'([^']*)'|([^\s"']+))""")
# Text in which an @ does not start a citation: inline code and link targets.
# Pandoc does read one in a bare web address, such as https://x.org/@name.
NOT_CITATION_TEXT = re.compile(
    r'(`+)(?!`).+?(?<!`)\1(?!`)|<\w+:[^\s<>]*>|(?<=\])\([^()\s]*(?:\([^()\s]*\)[^()\s]*)*|^\s*\[(?!\^)[^\]]+\]:\s*\S+'
)

XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
NCX_NS = "http://www.daisy.org/z3986/2005/ncx/"
XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>'
NAV_DOCTYPE = "<!DOCTYPE html>"
XHTML = f"{{{XHTML_NS}}}"
EPUB = f"{{{EPUB_NS}}}"
NCX = f"{{{NCX_NS}}}"


@dataclass
class NavHeading:
    level: int
    identifier: str
    lead_text: str
    children: list[ET.Element]
    plain_text: str
    subsections: list["NavHeading"]


@dataclass
class HeadingContent:
    lead_text: str
    children: list[ET.Element]
    plain_text: str
    subheadings: list[NavHeading]

BIBLIOGRAPHY_FILES = [ROOT / "references.bib"]
SPECIAL_CITATION_KEYS = {"*", "-"}
CITEPROC_MISSING_PATTERN = re.compile(r"Citeproc: citation\s+([^\s]+)\s+not found")


def stage_cover_image() -> None:
    """Copy cover.jpg into build/ so XeLaTeX can resolve it."""
    if COVER_IMAGE is None:
        print("-- No cover image configured for this profile; skipping staging.")
        return

    if not COVER_IMAGE.exists():
        print(f"-- Cover image not found at {COVER_IMAGE}; skipping staging.")
        return

    target = BUILD_DIR / COVER_IMAGE.name
    try:
        shutil.copy2(COVER_IMAGE, target)
    except OSError as exc:
        print(f"!! Failed to copy cover.jpg into build/: {exc}")
        sys.exit(1)


def _report_missing_citations_from_stderr(stderr: str) -> None:
    if not stderr:
        return
    missing = sorted({match.group(1) for match in CITEPROC_MISSING_PATTERN.finditer(stderr)})
    if not missing:
        return
    preview = ", ".join(missing[:12])
    if len(missing) > 12:
        preview = f"{preview}, ..."
    print(
        "\n!! Citeproc reported missing citation keys:\n"
        f"   {preview}\n"
        "\nPlease add these keys to references.bib (or fix typos) before rebuilding."
    )
    sys.exit(1)


def run(cmd: list[str]) -> None:
    print("\n>> Running:", " ".join(str(c) for c in cmd))
    if cmd and cmd[0] == "pandoc":
        env = project_environment(ROOT)
        # The LaTeX header includes partials relative to the tooling package.
        env["TEXINPUTS"] = str(TOOLING_ROOT.parent) + os.pathsep + env.get("TEXINPUTS", "")
        result = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, env=env)
        if result.stdout:
            print(result.stdout, end="")
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr)
        _report_missing_citations_from_stderr(result.stderr or "")
    else:
        result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print(f"\n!! Command failed with exit code {result.returncode}")
        sys.exit(result.returncode)


def probe_pdf_page_count(pdf_path: Path) -> int | None:
    if not pdf_path.exists():
        return None
    try:
        result = subprocess.run(
            ["pdfinfo", str(pdf_path)],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return None

    if result.returncode != 0:
        return None

    for line in result.stdout.splitlines():
        if line.lower().startswith("pages:"):
            try:
                return int(line.split(":", 1)[1].strip())
            except (ValueError, IndexError):
                return None
    return None


def update_page_count_cache(pdf_path: Path, pdfmode: str | None) -> None:
    pages = probe_pdf_page_count(pdf_path)
    if pages is None:
        return

    key = (pdfmode or "screen").strip().lower() or "screen"

    cache: dict[str, Any]
    if PDF_PAGE_COUNT_CACHE.exists():
        try:
            cache = json.loads(PDF_PAGE_COUNT_CACHE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cache = {}
    else:
        cache = {}

    if not isinstance(cache, dict):
        cache = {}

    try:
        relative = pdf_path.relative_to(ROOT)
        source = str(relative)
    except ValueError:
        source = str(pdf_path)

    cache[key] = {
        "pages": pages,
        "source": source,
        "captured": datetime.now(timezone.utc).isoformat(),
    }

    try:
        PDF_PAGE_COUNT_CACHE.write_text(json.dumps(cache, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def optimize_pdf(pdf_path: Path) -> None:
    """
    Optimize a PDF for better compatibility using qpdf.
    
    Creates a linearized PDF compatible version required for Adobe Document
    Cloud (used by Google Drive) and other online PDF viewers. Enabled by default.
    
    Uses qpdf which preserves PDF metadata unlike Ghostscript.
    
    Set OPTIMIZE_PDF=0 to disable (e.g., for debugging or faster builds).
    
    The optimized version replaces the original file.
    """
    optimize_enabled = _config_bool(os.environ.get("OPTIMIZE_PDF"), default=True)
    
    if not optimize_enabled:
        return
    
    if not pdf_path.exists():
        print(f"-- PDF not found at {pdf_path}; skipping optimization.")
        return
    
    # Check if qpdf is available
    try:
        subprocess.run(
            ["qpdf", "--version"],
            capture_output=True,
            check=True,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        print("!! qpdf not found or not working; skipping PDF optimization.")
        print("   Install with: sudo apt install qpdf")
        return
    
    temp_path = pdf_path.with_suffix(".optimized.pdf")
    
    print(f"\n>> Optimizing PDF for compatibility: {pdf_path.name}")
    
    qpdf_cmd = [
        "qpdf",
        "--linearize",  # Create linearized (web-optimized) PDF
        "--compress-streams=y",
        "--object-streams=generate",
        str(pdf_path),
        str(temp_path),
    ]
    
    result = subprocess.run(qpdf_cmd, capture_output=True, text=True)
    
    if result.returncode != 0:
        print(f"!! PDF optimization failed with exit code {result.returncode}")
        if result.stderr:
            print(result.stderr)
        if temp_path.exists():
            temp_path.unlink()
        return
    
    # Replace original with optimized version
    try:
        shutil.move(str(temp_path), str(pdf_path))
        print(f"   ✓ PDF optimized successfully")
    except OSError as exc:
        print(f"!! Failed to replace PDF with optimized version: {exc}")
        if temp_path.exists():
            temp_path.unlink()


def run_pre_build_hooks() -> None:
    """Execute optional Python scripts before each build to refresh assets."""

    if not PRE_BUILD_HOOKS_DIR.exists():
        return

    hooks = sorted(path for path in PRE_BUILD_HOOKS_DIR.glob("*.py") if path.is_file())
    if not hooks:
        return

    print("\n== Running pre-build hooks ==")
    for hook in hooks:
        run([sys.executable, str(hook)])


def ensure_build_dir() -> None:
    """Create the build/ directory if the user removed it."""
    BUILD_DIR.mkdir(parents=True, exist_ok=True)


def run_tag_by_dir() -> None:
    """
    Run tag_by_dir.py to ensure directory-based semantic wrappers
    are up to date before building.

    Safe to call on every build: tag_by_dir.py is idempotent.
    """
    if not TAGGER.exists():
        print("-- tag_by_dir.py not found; skipping semantic tagging step.")
        return

    print("\n== Ensuring directory-based semantic tags (tag_by_dir.py) ==")
    run([sys.executable, str(TAGGER)])


def run_generate_toc() -> None:
    """Ensure the front-matter TOC file is (re)generated.

    This is safe and idempotent; if the generator script is
    not present we simply skip the step.
    """
    if not TOC_GENERATOR.exists():
        print("-- generate_toc.py not found; skipping TOC generation.")
        return
    if not TOC_ENABLED:
        print("-- TOC generation disabled via config; skipping generate_toc.py")
        return

    cmd = [sys.executable, str(TOC_GENERATOR)]
    if PROFILE and PROFILE.name:
        cmd += ["--profile", PROFILE.name]

    print("\n== Regenerating front-matter Table of Contents (generate_toc.py) ==")
    run(cmd)


def run_generate_order_snapshot() -> None:
    """Emit a Markdown snapshot of the active book order for quick review."""

    if not ORDER_SNAPSHOT_GENERATOR.exists():
        print("-- generate_order_snapshot.py not found; skipping order snapshot.")
        return

    cmd = [sys.executable, str(ORDER_SNAPSHOT_GENERATOR), "--order", str(BOOK_ORDER)]
    if PROFILE and PROFILE.name:
        cmd += ["--profile", PROFILE.name]

    print("\n== Writing canonical book-order snapshot (generate_order_snapshot.py) ==")
    run(cmd)


def ensure_metadata_json() -> None:
    """Regenerate metadata.json from the canonical generator script."""

    if not METADATA_GENERATOR.exists():
        return

    print("\n== Refreshing metadata.json (generate_metadata_json.py) ==")
    run([sys.executable, str(METADATA_GENERATOR)])


def apply_layout_overrides_from_config() -> None:
    ensure_build_dir()
    try:
        layout_overrides.apply(BUILD_DIR)
    except Exception as exc:
        print(f"-- Warning: Unable to write layout overrides: {exc}")


def maybe_sync_vscode_tasks() -> None:
    try:
        vscode_tasks.sync()
    except Exception as exc:
        print(f"-- Warning: Unable to refresh VS Code tasks: {exc}")


def slugify_article_basename(label: str | None) -> str:
    """Produce a filesystem-friendly slug for standalone article outputs."""

    if not label:
        return "article"

    candidate = re.sub(r"\.(pdf|md|markdown)$", "", label.strip(), flags=re.IGNORECASE)
    candidate = candidate.replace(os.sep, "-").replace("\\", "-")
    candidate = re.sub(r"[^A-Za-z0-9._-]+", "-", candidate)
    candidate = candidate.strip("-_.")
    return candidate or "article"


def canonicalize_slug(label: str | None) -> str:
    return slugify_article_basename(label).lower() if label else ""


def detect_article_slug(source_path: Path) -> tuple[str | None, str]:
    try:
        rel = source_path.relative_to(ARTICLES_DIR)
    except ValueError:
        slug = canonicalize_slug(source_path.stem)
        return slug or None, "external"

    parts = rel.parts
    if not parts:
        slug = canonicalize_slug(source_path.stem)
        return slug or None, "external"

    if len(parts) == 1 and source_path.is_file():
        slug = canonicalize_slug(source_path.stem)
        return slug or None, "flat"

    slug = canonicalize_slug(parts[0])
    return slug or None, "nested"


def list_flat_article_sources() -> list[Path]:
    if not ARTICLES_DIR.exists():
        return []

    entries = [
        path
        for path in ARTICLES_DIR.rglob("*")
        if path.is_file()
        and path.suffix.lower() in ARTICLE_SUFFIXES
        and path.name.lower() != "readme.md"
    ]
    return sorted(entries, key=lambda path: str(path.relative_to(ARTICLES_DIR)).lower())


def flat_article_output_path(source_path: Path) -> Path:
    try:
        rel_parent = source_path.relative_to(ARTICLES_DIR).parent
    except ValueError:
        rel_parent = Path(".")
    return ARTICLE_OUTPUT_DIR / rel_parent / f"{slugify_article_basename(source_path.stem)}.pdf"


def flat_article_markdown_output_path(source_path: Path) -> Path:
    try:
        rel_parent = source_path.relative_to(ARTICLES_DIR).parent
    except ValueError:
        rel_parent = Path(".")
    return GHOST_OUTPUT_DIR / rel_parent / f"{source_path.stem}-ghost.md"


def find_article_source(spec: str) -> Path:
    candidate_path = ROOT / spec
    if candidate_path.exists():
        return candidate_path.resolve()

    slug = canonicalize_slug(spec)
    if not slug:
        print(f"!! Article source '{spec}' not found. Provide a path or slug under {ARTICLES_DIR}.")
        sys.exit(1)

    slug_dir = ARTICLES_DIR / slug

    if slug_dir.is_dir():
        print(
            "!! Articles must be single Markdown files in the top-level 'articles/' directory. "
            "Move multi-file content into an annex."
        )
        sys.exit(1)

    flat_candidates: list[Path] = []
    if ARTICLES_DIR.exists():
        for entry in ARTICLES_DIR.iterdir():
            if entry.is_file() and entry.suffix.lower() in {".md", ".markdown"}:
                if canonicalize_slug(entry.stem) == slug:
                    flat_candidates.append(entry)

    if len(flat_candidates) == 1:
        return flat_candidates[0].resolve()

    if len(flat_candidates) > 1:
        choices = "\n  - ".join(str(p.name) for p in flat_candidates)
        print(f"!! Multiple Markdown files matching slug '{slug}' found in {ARTICLES_DIR}:\n  - {choices}")
        sys.exit(1)

    print(f"!! Article source '{spec}' not found. Provide a path or slug under {ARTICLES_DIR}.")
    sys.exit(1)


def normalize_build_stage(stage: str | None) -> str:
    """Collapse arbitrary stage labels to 'draft' or 'final'."""

    if not stage:
        return "final"

    lowered = stage.strip().lower()
    return "draft" if lowered == "draft" else "final"

def _load_build_state() -> dict[str, object]:
    if not BUILD_STATE_FILE.exists():
        return {}

    try:
        raw = BUILD_STATE_FILE.read_text(encoding="utf-8")
        return json.loads(raw)
    except (OSError, json.JSONDecodeError):
        return {}

def _read_declared_version() -> str | None:
    if not METADATA_YAML.exists():
        return None

    try:
        for line in METADATA_YAML.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("version:"):
                value = stripped.split(":", 1)[1].strip()
                if (value.startswith("\"") and value.endswith("\"")) or (
                    value.startswith("'") and value.endswith("'")
                ):
                    value = value[1:-1]
                return value
    except OSError:
        return None

    return None

def _read_git_metadata() -> dict[str, str] | None:
    git_exe = shutil.which("git")
    if not git_exe:
        return None

    try:
        result = subprocess.run(
            [git_exe, "log", "-1", "--pretty=%cI%n%s"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None

    output = result.stdout.strip()
    if not output:
        return None

    lines = output.splitlines()
    if not lines:
        return None

    commit_date = lines[0].strip()
    commit_subject = "".join(lines[1:]).strip() if len(lines) > 1 else ""

    info: dict[str, str] = {}
    if commit_date:
        info["last_commit_date"] = commit_date
    if commit_subject:
        info["last_commit_comment"] = commit_subject
    return info or None

def update_build_metadata(build_stage: str | None = None) -> None:
    """Increment the build counter and emit dynamic metadata for Pandoc."""

    ensure_build_dir()

    state = _load_build_state()
    try:
        last_number = int(state.get("build_number", 0))
    except (TypeError, ValueError):
        last_number = 0

    build_number = last_number + 1
    now_utc = datetime.now(timezone.utc)
    iso_utc = now_utc.isoformat().replace("+00:00", "Z")
    local_now = now_utc.astimezone()
    iso_local = local_now.isoformat()
    local_date = local_now.strftime("%Y-%m-%d")
    local_time = local_now.strftime("%H:%M:%S %Z")

    new_state = {
        "build_number": build_number,
        "build_timestamp": iso_utc,
    }

    try:
        BUILD_STATE_FILE.write_text(json.dumps(new_state, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"-- Warning: Unable to persist build state at {BUILD_STATE_FILE}: {exc}")

    normalized_stage = normalize_build_stage(build_stage)

    glyph_palette_choice = LAYOUT_SETTINGS.get("glyph_background_palette")
    badge_palette_choice = LAYOUT_SETTINGS.get("badge_background_palette")
    glyph_luma_raw = _config_float(
        LAYOUT_SETTINGS.get("glyph_background_luma_offset"), 0.0, minimum=-0.5, maximum=0.5
    )
    badge_luma_raw = _config_float(
        LAYOUT_SETTINGS.get("badge_background_luma_offset"), 0.0, minimum=-0.5, maximum=0.5
    )
    glyph_luma_offset, glyph_palette_name = select_luma_offset("glyph", glyph_palette_choice, glyph_luma_raw)
    badge_luma_offset, badge_palette_name = select_luma_offset("badge", badge_palette_choice, badge_luma_raw)

    dynamic_metadata: dict[str, object] = {
        "build-number": build_number,
        "build-timestamp": iso_utc,
        "build-timestamp-local": iso_local,
        "build-date": local_date,
        "build-time": local_time,
        "build-stage": normalized_stage,
        "draft-build": normalized_stage == "draft",
        "final-build": normalized_stage != "draft",
        "layout-named-block-badges": _config_bool(LAYOUT_SETTINGS.get("named_block_badges"), False),
        "layout-named-note-badges": _config_bool(LAYOUT_SETTINGS.get("named_note_badges"), False),
        "layout-glyph-background-luma-offset": glyph_luma_offset,
        "layout-badge-background-luma-offset": badge_luma_offset,
        "layout-glyph-background-force-white": _config_bool(
            LAYOUT_SETTINGS.get("glyph_background_force_white"), False
        ),
        "layout-table-fullpage-min-rows": _config_int(
            LAYOUT_SETTINGS.get("table_fullpage_min_rows"), 0, minimum=0, maximum=100
        ),
        "layout-table-compact-min-cols": _config_int(
            LAYOUT_SETTINGS.get("table_compact_min_cols"), 0, minimum=0, maximum=50
        ),
    }

    if glyph_palette_name:
        dynamic_metadata["layout-glyph-background-palette"] = glyph_palette_name
    if badge_palette_name:
        dynamic_metadata["layout-badge-background-palette"] = badge_palette_name

    if PROFILE:
        dynamic_metadata["build-profile"] = PROFILE.name

    dynamic_metadata["iasp-build-version"] = __version__

    declared_version = _read_declared_version()
    if declared_version:
        dynamic_metadata["version-with-build"] = f"{declared_version} (build {build_number})"

    git_info = _read_git_metadata()
    if git_info:
        if "last_commit_date" in git_info:
            dynamic_metadata["last-commit-date"] = git_info["last_commit_date"]
        if "last_commit_comment" in git_info:
            dynamic_metadata["last-commit-comment"] = git_info["last_commit_comment"]

    try:
        BUILD_METADATA_JSON.write_text(
            json.dumps(dynamic_metadata, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"-- Warning: Unable to write build metadata file {BUILD_METADATA_JSON}: {exc}")


def append_metadata_files(cmd: list[str]) -> None:
    """Attach any available metadata files to a Pandoc command."""

    sources: list[Path | None] = [BUILD_METADATA_JSON, CONTAINER_WRAPPERS_JSON]
    sources.extend(PROFILE_METADATA_FILES)

    def _metadata_has_bibliography(paths: list[Path]) -> bool:
        for path in paths:
            if not path.exists():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if re.search(r'\bbibliography"?\s*[:=]', text, re.IGNORECASE):
                return True
        return False

    seen: set[Path] = set()
    for meta in sources:
        if meta is None:
            continue
        try:
            resolved = meta.resolve()
        except OSError:
            resolved = meta
        if resolved in seen:
            continue
        seen.add(resolved)
        if meta.exists():
            cmd += ["--metadata-file", str(meta)]

    if PROFILE and PROFILE.name and PROFILE.name != "default":
        if not _metadata_has_bibliography(PROFILE_METADATA_FILES):
            if BIBLIOGRAPHY_FILES:
                cmd += ["--metadata", f"bibliography:{BIBLIOGRAPHY_FILES[0]}"]


def iter_css_files() -> list[Path]:
    files = list(BASE_CSS_FILES)
    if CSS_OVERRIDE.exists():
        files.append(CSS_OVERRIDE)
    return files


def append_profile_filter(cmd: list[str]) -> None:
    """Attach the build-profile visibility filter (.profile-only / .standalone-only).

    It runs before every other filter, and also in builds without the semantic
    filters, so content hidden for the active profile never reaches later
    stages. Documents without that markup pass through unchanged.
    """

    if PROFILE_VISIBILITY_FILTER.exists():
        cmd += ["--lua-filter", str(PROFILE_VISIBILITY_FILTER)]


def render_metadata_fragment(writer: str, extra_metadata: list[str]) -> str | None:
    """Render one metadata value (chosen via ``extra_metadata``) with ``writer``.

    Runs pandoc on an empty document with the build's metadata files and
    titlepage_notice.lua, which replaces the body with the selected value.
    Returns ``None`` when the value is absent or renders empty.
    """

    if not TITLEPAGE_NOTICE_FILTER.exists():
        return None

    cmd = ["pandoc", "--from=markdown", f"--to={writer}", "--wrap=none"]
    append_metadata_files(cmd)
    for item in extra_metadata:
        cmd += ["--metadata", item]
    cmd += ["--lua-filter", str(TITLEPAGE_NOTICE_FILTER)]

    try:
        result = subprocess.run(cmd, input="", capture_output=True, text=True, check=False, cwd=ROOT)
    except OSError as exc:
        print(f"-- Warning: Unable to render title-page metadata: {exc}")
        return None
    if result.stderr.strip():
        print(result.stderr.strip(), file=sys.stderr)
    if result.returncode != 0:
        print("-- Warning: Unable to render title-page metadata (see pandoc error above)")
        return None

    fragment = result.stdout.strip()
    return fragment or None


def render_titlepage_notice(target: str) -> str | None:
    """Render the ``titlepage-notice`` metadata value as a fragment.

    ``target`` is ``"latex"`` (PDF) or ``"epub"`` (XHTML for title_page.xhtml).
    Returns ``None`` when no notice is configured, so projects that do not use
    the key get no change. For EPUB, a notice that only reuses ``rights``
    renders as ``None`` because pandoc's EPUB title page already prints it.
    """

    writer = "latex" if target == "latex" else "html5"
    return render_metadata_fragment(writer, [f"iasp-titlepage-notice-target={target}"])


AI_DISCLOSURE_INCLUDE = BUILD_DIR / "ai-disclosure.md"


PROVENANCE_SETTINGS = _config_section("provenance")
PROVENANCE_CREDIT_LINE: str | None = None


def _inline_text(nodes: list[Any]) -> str:
    """Plain text of a pandoc JSON inline list (like pandoc.utils.stringify)."""

    parts: list[str] = []

    def walk(items: list[Any]) -> None:
        for node in items:
            kind = node.get("t")
            content = node.get("c")
            if kind == "Str":
                parts.append(content)
            elif kind in {"Space", "SoftBreak", "LineBreak"}:
                parts.append(" ")
            elif kind in {"Emph", "Strong", "Underline", "Strikeout", "Superscript", "Subscript", "SmallCaps"}:
                walk(content)
            elif kind == "Quoted":
                walk(content[1])
            elif kind in {"Span", "Cite"}:
                walk(content[1])
            elif kind in {"Link", "Image"}:
                walk(content[1])
            elif kind == "Code":
                parts.append(content[1])

    walk(nodes)
    return "".join(parts).strip()


def _meta_to_python(node: Any) -> Any:
    """Convert a pandoc JSON metadata value to plain Python."""

    kind = node.get("t")
    content = node.get("c")
    if kind == "MetaMap":
        return {key: _meta_to_python(value) for key, value in content.items()}
    if kind == "MetaList":
        return [_meta_to_python(value) for value in content]
    if kind == "MetaBool":
        return bool(content)
    if kind == "MetaString":
        return content
    if kind == "MetaInlines":
        return _inline_text(content)
    if kind == "MetaBlocks":
        texts = []
        for block in content:
            inner = block.get("c")
            if block.get("t") in {"Para", "Plain"} and isinstance(inner, list):
                texts.append(_inline_text(inner))
        return "\n\n".join(text for text in texts if text)
    return None


def read_build_metadata(keys: tuple[str, ...]) -> dict[str, Any]:
    """Read ``keys`` from the build's merged metadata, as plain Python values."""

    cmd = ["pandoc", "--from=markdown", "--to=json"]
    append_metadata_files(cmd)
    try:
        result = subprocess.run(cmd, input="", capture_output=True, text=True, check=False, cwd=ROOT)
    except OSError as exc:
        print(f"-- Warning: Unable to read build metadata: {exc}")
        return {}
    if result.returncode != 0:
        print(f"-- Warning: Unable to read build metadata: {result.stderr.strip()}")
        return {}
    meta = json.loads(result.stdout).get("meta", {})
    return {key: _meta_to_python(meta[key]) for key in keys if key in meta}


def _provenance_warning(code: str, detail: str) -> None:
    print(f"-- Warning: provenance [{code}] {detail}")


def _saved_table_age(table: Any) -> str:
    """The saved model list's date and age, such as "2026-12-30, 12 days old"."""

    saved = str(table.sources.get("modelsDev", {}).get("snapshot", "?"))
    try:
        days = (date.today() - date.fromisoformat(saved)).days
    except ValueError:
        return saved
    return f"{saved}, {days} day{'' if days == 1 else 's'} old" if days > 0 else saved


def _builtin_credit(table: Any, provenance: Any, authors: list[str], templates: dict[str, str] | None) -> dict[str, Any]:
    """What provenance-mcp's ``/api/credit`` answers, from iasp-build's own port of the rules."""

    from .provenance import render_credit_line, resolve, validate

    entries = provenance.get("contributors") if isinstance(provenance, dict) else None
    contributors, warnings = [], []
    for index, entry in enumerate(entries if isinstance(entries, list) else []):
        if not entry or not isinstance(entry, (str, dict)):
            contributors.append({})
            continue
        result = resolve(entry, table)
        contributors.append({"name": result["input"].get("name"), "model": result["model"]})
        warnings.extend({"index": index, "code": code} for code in result["warnings"])
    line = None
    if isinstance(provenance, dict):
        line = render_credit_line(provenance, table, mixed_default="humanPrimary", templates=templates)
    return {
        "creditLine": line,
        "contributors": contributors,
        "warnings": warnings,
        "errors": validate(provenance, table, authors or None),
        "matchTable": table.sources,
    }


def _provenance_credit(provenance: Any, authors: list[str], templates: dict[str, str] | None) -> tuple[dict[str, Any], str]:
    """The credit line and checks for ``provenance``, and where they came from.

    provenance-mcp answers when it can be reached. Otherwise iasp-build's own
    rules and saved model list do, so a build needs no service. A project that
    pins a list (``provenance.table`` in iasp-config) always uses its own rules.
    """

    from .provenance import SERVICE_URL, host_not_found, load_table, request_credit

    table_setting = PROVENANCE_SETTINGS.get("table")
    if table_setting:
        table = load_table(_resolve_profile_path(str(table_setting)))
        return _builtin_credit(table, provenance, authors, templates), f"table: {table_setting}"

    configured = os.environ.get("PROVENANCE_BASE", "").strip()
    base = configured or SERVICE_URL
    label = "--"
    if base.lower() == "off":
        reason = "PROVENANCE_BASE=off"
    else:
        try:
            return request_credit(base, provenance, authors=authors, templates=templates), base
        except (OSError, ValueError) as exc:
            if not configured and host_not_found(exc):
                # Most users of the published package don't run the service: nothing is wrong.
                reason = "no provenance-mcp service on this network"
            else:
                label = "-- Warning:"
                reason = f"provenance-mcp at {base} gave no usable credit line ({exc})"
    table = load_table()
    print(f"{label} Provenance: {reason}; using iasp-build's own rules and model list ({_saved_table_age(table)})")
    return _builtin_credit(table, provenance, authors, templates), "built in"


def prepare_provenance() -> str | None:
    """Check ``provenance`` metadata and get its credit line.

    Logs the vocabulary it was matched against, prints every resolve warning
    and validation error as a build warning with its stable code (never
    failing the build), and returns the credit line, or None.
    """

    global PROVENANCE_CREDIT_LINE
    PROVENANCE_CREDIT_LINE = None

    values = read_build_metadata(("provenance", "author"))
    provenance = values.get("provenance")
    if provenance is None:
        return None

    authors = values.get("author")
    if isinstance(authors, str):
        authors = [authors]
    authors = [a for a in authors or [] if isinstance(a, str) and a.strip()]

    overrides = PROVENANCE_SETTINGS.get("templates")
    if isinstance(overrides, dict) and overrides:
        print(f"-- Provenance: local credit template override in iasp-config: {', '.join(sorted(overrides))}")
    else:
        overrides = None

    try:
        credit, origin = _provenance_credit(provenance, authors, overrides)
    except (OSError, ValueError) as exc:
        print(f"-- Warning: provenance: unable to load the match table ({exc}); skipping checks")
        return None

    sources = credit["matchTable"]
    systems = sources.get("generativeSystems", {})
    overlay = sources.get("overlay", {})
    print(
        "-- Provenance vocabulary: generative-systems v{v} ({log}), models.dev {md}, overlay rev {ov}{ovsrc} [{origin}]".format(
            v=systems.get("version", "?"),
            log=str(systems.get("log", "?"))[:8],
            md=sources.get("modelsDev", {}).get("snapshot", "?"),
            ov=overlay.get("revision", "?"),
            ovsrc=f" ({overlay['source']})" if overlay.get("source") else "",
            origin=origin,
        )
    )

    for code in credit["errors"]:
        _provenance_warning(code, "in provenance metadata")

    for warning in credit["warnings"]:
        code = warning["code"]
        contributor = credit["contributors"][warning["index"]]
        written = (contributor.get("model") or {}).get("written")
        detail = f'contributor "{contributor.get("name")}"' + (f' model "{written}"' if written else "")
        if code == "unknownModel":
            hint = "set unlisted: true if models.dev doesn't list it"
            if origin == "built in":
                hint += "; a newer iasp-build may know it"
            detail += f" ({hint})"
        _provenance_warning(code, detail)

    line = credit["creditLine"]
    if line:
        print(f"-- Provenance credit line: {line}")
    PROVENANCE_CREDIT_LINE = line
    return line


def render_ai_disclosure(writer: str, placement: str = "any") -> str | None:
    """Render ``ai-disclosure.statement`` with ``writer``.

    Without a statement, the provenance credit line (if any) is rendered
    instead. With a ``placement`` other than ``"any"``, it renders only if
    the configured placement matches.
    """

    extra = ["iasp-fragment-source=ai-disclosure", f"iasp-fragment-placement={placement}"]
    if PROVENANCE_CREDIT_LINE:
        extra.append(f"iasp-ai-credit-line={PROVENANCE_CREDIT_LINE}")
    return render_metadata_fragment(writer, extra)


def titlepage_notice_latex_header(fragment: str) -> str:
    """Wrap LaTeX so it prints below title/author/date on \\maketitle.

    The text is appended to ``\\@date`` at ``\\begin{document}`` (after
    pandoc's template has run ``\\date{...}``), so it lands inside the
    centered title block. Only the typeset title page changes; the document's
    date metadata is untouched. ``\\iasptitlepagenoticefont`` and
    ``\\iasptitlepagenoticeskip`` can be redefined in a custom header.
    """

    return (
        "% Generated by iasp-build from the titlepage-notice / ai-disclosure metadata keys.\n"
        "\\makeatletter\n"
        "\\providecommand{\\iasptitlepagenoticefont}{\\small}\n"
        "\\providecommand{\\iasptitlepagenoticeskip}{2\\baselineskip}\n"
        "\\long\\def\\iasptitlepagenotice{%\n"
        f"{fragment}%\n"
        "}\n"
        "\\AtBeginDocument{\\g@addto@macro\\@date{%\n"
        "  \\par\\vspace{\\iasptitlepagenoticeskip}%\n"
        "  {\\iasptitlepagenoticefont\\iasptitlepagenotice\\par}}}\n"
        "\\makeatother\n"
    )


def prepare_pdf_titlepage_notice() -> Path | None:
    """Write build/titlepage-notice.tex for the title-page notice and/or an
    AI disclosure placed on the title page.

    Removes a stale file otherwise and returns the path to include, or None.
    """

    notice = render_titlepage_notice("latex")
    disclosure = render_ai_disclosure("latex", "titlepage")
    parts = [part for part in (notice, disclosure) if part]
    if not parts:
        try:
            TITLEPAGE_NOTICE_TEX.unlink()
        except FileNotFoundError:
            pass
        return None

    ensure_build_dir()
    TITLEPAGE_NOTICE_TEX.write_text(
        titlepage_notice_latex_header("\n\n\\medskip\n".join(parts)), encoding="utf-8"
    )
    if notice:
        print("-- Adding titlepage-notice to the PDF title page")
    if disclosure:
        print("-- Adding ai-disclosure statement to the PDF title page")
    return TITLEPAGE_NOTICE_TEX


TITLEPAGE_SECTION_RE = re.compile(r'<section\b[^>]*epub:type="titlepage"[^>]*>', re.IGNORECASE)


def insert_titlepage_notice_xhtml(xhtml: str, fragment: str, css_class: str = "titlepage-notice") -> str | None:
    """Insert a div at the end of the EPUB title page section.

    Returns the new document, or None if no titlepage section was found.
    """

    start = TITLEPAGE_SECTION_RE.search(xhtml)
    if not start:
        return None
    close = xhtml.find("</section>", start.end())
    if close == -1:
        return None
    block = f'<div class="{css_class}">\n{fragment}\n</div>\n'
    return xhtml[:close] + block + xhtml[close:]


def apply_epub_titlepage_notice(epub_path: Path) -> None:
    """Add the title-page notice and/or a title-page AI disclosure to the
    EPUB's generated title_page.xhtml."""

    blocks: list[tuple[str, str, str]] = []
    for css_class, label, fragment in (
        ("titlepage-notice", "titlepage-notice", render_titlepage_notice("epub")),
        ("ai-disclosure", "ai-disclosure statement", render_ai_disclosure("html5", "titlepage")),
    ):
        if not fragment:
            continue
        try:
            ET.fromstring(f'<div xmlns="{XHTML_NS}">{fragment}</div>')
        except ET.ParseError as exc:
            print(f"-- Warning: {label} is not well-formed XHTML; skipping EPUB title page ({exc})")
            continue
        blocks.append((css_class, label, fragment))

    if not blocks or not epub_path.exists():
        return

    with zipfile.ZipFile(epub_path, "r") as zf:
        title_pages = [name for name in zf.namelist() if name.endswith("title_page.xhtml")]
        if not title_pages:
            print("-- Warning: EPUB has no title_page.xhtml; title-page additions not made")
            return
        name = title_pages[0]
        patched: str | None = zf.read(name).decode("utf-8")

    for css_class, _label, fragment in blocks:
        patched = insert_titlepage_notice_xhtml(patched, fragment, css_class) if patched else None
    if patched is None:
        print(f"-- Warning: No titlepage section in {name}; title-page additions not made")
        return

    _rewrite_epub_archive(epub_path, nav_text=None, toc_text=None, replacements={name: patched})
    for _css_class, label, _fragment in blocks:
        print(f"-- Added {label} to the EPUB title page")


def prepare_ai_disclosure_include() -> None:
    """Write build/ai-disclosure.md for ``placement: copyright``.

    A copyright (or any) page includes it with
    ``::: {.include path="build/ai-disclosure.md"}``. The file is always
    written: when there is no copyright-placed statement it is empty, so the
    include renders nothing instead of an error in builds (such as other
    profiles) that do not set one.
    """

    prepare_provenance()
    fragment = render_ai_disclosure("markdown", "copyright")
    ensure_build_dir()
    text = f"::: {{.ai-disclosure}}\n{fragment}\n:::\n" if fragment else ""
    try:
        current = AI_DISCLOSURE_INCLUDE.read_text(encoding="utf-8")
    except OSError:
        current = None
    if current != text:
        AI_DISCLOSURE_INCLUDE.write_text(text, encoding="utf-8")
    if fragment:
        print(f"-- Wrote ai-disclosure statement for inclusion: {AI_DISCLOSURE_INCLUDE.relative_to(ROOT)}")


def append_catalog_collections_filter(cmd: list[str]) -> None:
    """Attach the catalog collections Lua filter when available."""

    if not PREPROCESS_ACTIVE:
        return

    if not CATALOG_COLLECTIONS_FILTER.exists():
        return

    config_path = preprocess_config.resolve_config_path()
    if not config_path.exists():
        print(f"-- Warning: Preprocess config not found at {config_path}; skipping catalog filter.")
        return

    cmd += ["--lua-filter", str(CATALOG_COLLECTIONS_FILTER)]
    cmd += ["-M", f"catalog_collections.config={config_path}"]


def append_semantic_filters(cmd: list[str], *, enabled: bool) -> None:
    """Attach chapter-normalization + semantic filters when requested."""

    if not enabled:
        return

    for filter_path in (
        TITLE_FROM_HEADING_FILTER,
        CHAPTER_FILTER,
        IASP_FILTER,
        RUNNING_HEAD_FILTER,
    ):
        if filter_path.exists():
            cmd += ["--lua-filter", str(filter_path)]


def enable_citations(cmd: list[str]) -> None:
    """Ensure citeproc is enabled so bibliography data is rendered.

    Filters that act on the reference section citeproc generates must come
    after ``--citeproc``, because Pandoc runs filters in command-line order.
    """

    if "--citeproc" not in cmd:
        cmd.append("--citeproc")
    if REFERENCES_RUNNING_HEAD_FILTER.exists():
        cmd += ["--lua-filter", str(REFERENCES_RUNNING_HEAD_FILTER)]


def _csl_reference_keys(value: Any) -> set[str]:
    """Keys in a CSL list: CSL JSON, or ``references`` in YAML or metadata."""

    if isinstance(value, dict):
        value = value.get("references")
    if not isinstance(value, list):
        return set()
    return {str(item["id"]) for item in value if isinstance(item, dict) and item.get("id")}


def bibliography_file_keys(path: Path) -> set[str]:
    """Citation keys in one bibliography file; none if it can't be read."""

    try:
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            return _csl_reference_keys(json.loads(text))
        if path.suffix.lower() in {".yaml", ".yml"}:
            return _csl_reference_keys(profile_metadata.load_metadata([path]))
        return bibliography_keys_from_text(text)
    except (OSError, ValueError):
        return set()  # Pandoc reports a bibliography it cannot read.


def _bibliography_files(metadata: dict[str, Any], profile_name: str) -> list[str]:
    """The bibliography files Pandoc gets for a profile (see append_metadata_files).

    Only a profile other than the default gets references.bib without naming
    it, and an empty ``bibliography`` turns that off.
    """

    if "bibliography" not in metadata:
        return [] if profile_name == "default" else [path.name for path in BIBLIOGRAPHY_FILES]
    value = metadata["bibliography"] or []
    return [str(item) for item in (value if isinstance(value, list) else [value])]


def _metadata_bibliography_keys(metadata: dict[str, Any], profile_name: str) -> set[str]:
    """Citation keys that Pandoc can resolve for a profile with ``metadata``."""

    keys = _csl_reference_keys(metadata)
    for name in _bibliography_files(metadata, profile_name):
        keys |= bibliography_file_keys(ROOT / name)
    return keys


def _with_document_headers(metadata: dict[str, Any], profile_name: str, inputs: Iterable[Path]) -> dict[str, Any]:
    """``metadata`` with the bibliography that the inputs' own YAML headers give the build.

    Pandoc merges the inputs into one document, so the last header that names a
    bibliography replaces the profile's for all of them. Only references.bib,
    which the builder passes to a profile without one, outranks the headers
    (see append_metadata_files).
    """

    result = dict(metadata)
    for path in inputs:
        header = profile_metadata.document_metadata(path)
        result.update({field: header[field] for field in ("bibliography", "references") if field in header})
    if profile_name != "default" and "bibliography" not in metadata:
        result.pop("bibliography", None)
    return result


def _lines_outside_code(text: str) -> Iterator[tuple[int, str]]:
    """The numbered lines of ``text`` that are not in a fenced code block."""

    fence = ""
    for lineno, line in enumerate(text.splitlines(), start=1):
        marker = FENCE_PATTERN.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
        else:
            yield lineno, line


def iter_citations(input_paths: list[str]) -> Iterator[tuple[Path, int, str, str]]:
    """Yield ``(path, line number, key, line)`` for citations outside code and link targets."""

    for path_str in input_paths:
        path = Path(path_str)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue

        for lineno, line in _lines_outside_code(text):
            for match in CITATION_PATTERN.finditer(NOT_CITATION_TEXT.sub(" ", line)):
                key = match.group(1)
                if key not in SPECIAL_CITATION_KEYS:
                    yield path, lineno, key, line


def verify_citations(input_paths: list[str]) -> None:
    name = PROFILE.name if PROFILE else "default"
    try:
        metadata = profile_metadata.load_metadata(PROFILE_METADATA_FILES)
        metadata = _with_document_headers(metadata, name, map(Path, input_paths))
    except profile_metadata.MetadataError:
        return  # Pandoc reads the same files next and reports the problem.
    bib_keys = _metadata_bibliography_keys(metadata, name)
    if not bib_keys:
        print("-- Warning: No bibliography keys found; skipping citation validation.")
        return

    reported_keys: set[str] = set()
    errors: list[tuple[str, int, str, str]] = []

    for path, lineno, key, line in iter_citations(input_paths):
        if key in bib_keys or key in reported_keys:
            continue
        reported_keys.add(key)
        try:
            rel_path = str(path.relative_to(ROOT))
        except ValueError:
            rel_path = str(path)
        errors.append((rel_path, lineno, key, line.strip()))

    if errors:
        print("\n!! Missing citation keys detected:")
        for rel_path, lineno, key, context in errors:
            print(f"   - {key} → {rel_path}:{lineno} :: {context}")
        files = ", ".join(_bibliography_files(metadata, name)) or "the bibliography"
        print(f"\nPlease add these keys to {files} (or fix typos) before rebuilding.")
        sys.exit(1)


def _include_targets(text: str) -> Iterator[Path]:
    """The files that the .include directives in ``text`` name (see lua/iasp/include.lua).

    Paths start at the project root, wherever the including file is. A
    directory stands for its Markdown files. A directive that shows its file as
    code is left out, since nothing in that file is read as Markdown, and so is
    one that is itself in code, as an example.
    """

    text = "\n".join(NOT_CITATION_TEXT.sub(" ", line) for _lineno, line in _lines_outside_code(text))

    def split(value: str) -> list[str]:
        return [item.strip() for item in value.split(",") if item.strip()]

    for directive in INCLUDE_PATTERN.findall(text):
        attrs = {name.removeprefix("data-"): a or b or c for name, a, b, c in ATTRIBUTE_PATTERN.findall(directive)}
        classes = ATTRIBUTE_PATTERN.sub(" ", directive).split()
        if (
            attrs.get("mode") in {"code", "literal"}
            or {".code", ".literal"} & set(classes)
            or attrs.get("literal", "").lower() in {"1", "true", "yes", "on"}
        ):
            continue

        names = split(next((attrs[key] for key in ("sequence", "paths", "files", "targets") if attrs.get(key)), ""))
        lists = ("sequence-file", "paths-file", "files-file", "targets-file", "list-file")
        for item in split(next((attrs[key] for key in lists if attrs.get(key)), "")):
            try:
                lines = (ROOT / item).read_text(encoding="utf-8", errors="ignore").splitlines()
            except FileNotFoundError:
                yield ROOT / item
                continue
            except OSError:
                continue  # The build reports a list it cannot read.
            names += [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]
        if not names:
            names = [attrs[key] for key in ("path", "src", "file", "dir") if attrs.get(key)][:1]

        for target in (ROOT / name for name in names):
            if target.is_dir():
                yield from sorted(item for item in target.iterdir() if item.suffix in {".md", ".markdown"})
            else:
                yield target


def _with_includes(input_paths: list[str]) -> Iterator[Path]:
    """Yield the inputs and the files they include, directly or not, once each.

    Include paths that don't exist are yielded too.
    """

    pending = [Path(item) for item in input_paths]
    seen: set[Path] = set()
    while pending:
        path = pending.pop(0).resolve()
        if path in seen:
            continue
        seen.add(path)
        yield path
        if path.is_file():
            pending += _include_targets(path.read_text(encoding="utf-8", errors="ignore"))


def _includes_disclosure(input_paths: list[str]) -> bool:
    """Whether any input includes build/ai-disclosure.md, directly or not."""

    return AI_DISCLOSURE_INCLUDE.resolve() in _with_includes(input_paths)


@dataclass
class CitationReport:
    """What find_missing_citations found."""

    missing: list[dict[str, Any]] = field(default_factory=list)
    broken: dict[str, str] = field(default_factory=dict)  # Profiles that can't be read, and why.
    skipped: list[str] = field(default_factory=list)  # Profiles that this check can't cover.
    absent: list[str] = field(default_factory=list)  # Files that a profile uses and that don't exist.


def find_missing_citations(profile_name: str | None = None) -> CitationReport:
    """Citations that a profile's bibliography does not define, for every profile or one.

    Follows .include directives, which verify_citations does not: Pandoc finds
    those only while it builds. Each missing one has ``profile``, ``path``,
    ``line``, ``key``, ``text`` (the line itself) and ``bibliography``, a list
    of files. Reads files and writes none.

    When every profile is checked, so are drafts: Markdown that no profile uses
    yet, in a folder that holds files one does. Their ``profile`` is None, and a
    key in any profile's bibliography will do. Files at the project root and in
    other folders are not drafts, since READMEs and notes are kept there.
    """

    definitions = _read_profile_definitions() or {"default": {}}
    if profile_name and profile_name not in definitions:
        print(f"!! Unknown build profile '{profile_name}'. Available profiles: {', '.join(sorted(definitions))}")
        sys.exit(1)

    report = CitationReport()
    if BUILD_PROFILES_FILE.exists():
        try:
            readable = isinstance(json.loads(BUILD_PROFILES_FILE.read_text(encoding="utf-8")), dict)
        except (OSError, ValueError):
            readable = False
        if not readable:
            report.broken[""] = f"no profile in {BUILD_PROFILES_FILE.name} was checked: the file could not be read"
    used: set[Path] = set()
    all_known: set[str] = set()
    all_files: list[str] = []

    def add_missing(profile: str | None, paths: Iterable[Path], known: set[str], files: list[str]) -> None:
        seen: set[tuple[Path, str]] = set()
        for path, line, key, text in iter_citations([str(path) for path in paths]):
            if key in known or (path, key) in seen:
                continue
            seen.add((path, key))
            shown = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)
            report.missing.append(
                {"profile": profile, "path": shown, "line": line, "key": key, "text": text.strip(), "bibliography": files}
            )

    for name in [profile_name] if profile_name else definitions:
        entry = definitions[name]
        try:
            metadata = _resolve_metadata(_profile_chain(name, definitions), definitions).effective
            order = load_book_order(_resolve_profile_path(str(entry.get("order_file") or entry.get("order") or "book-order.txt")), root=ROOT)
            inputs = flatten_nodes(walk_order_entries(order, ROOT))
            metadata = _with_document_headers(metadata, name, map(Path, inputs))
        except (profile_metadata.MetadataError, FileNotFoundError) as exc:
            reason = f"there is no order file {exc}" if isinstance(exc, FileNotFoundError) else str(exc)
            report.broken[name] = f"profile '{name}' was not checked: {reason}".replace(f"{ROOT}{os.sep}", "")
            continue

        files = _bibliography_files(metadata, name)
        if any("://" in item for item in files):
            report.skipped.append(f"profile '{name}' was not checked: its bibliography is a web address")
            continue

        known = _metadata_bibliography_keys(metadata, name)
        paths = []
        for path in _with_includes(inputs):
            if path.is_file():
                paths.append(path)
            elif not path.exists() and not path.is_relative_to(BUILD_DIR.resolve()):  # Builds write that folder.
                shown = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)
                if shown not in report.absent:
                    report.absent.append(shown)
        add_missing(name, paths, known, files)
        used.update(paths)
        all_known |= known
        all_files += [item for item in files if item not in all_files]

    if not profile_name and all_files:
        folders = {path.parent for path in used if path.is_relative_to(ROOT)} - {ROOT, BUILD_DIR}
        drafts = (path for folder in sorted(folders) for path in sorted(folder.iterdir()))
        add_missing(None, [p for p in drafts if p.suffix.lower() in ARTICLE_SUFFIXES and p not in used], all_known, all_files)
    return report


def check_citations(profile_name: str | None, *, as_json: bool = False) -> bool:
    """Report missing citations without building. Drafts are listed but don't fail the check."""

    if as_json:
        with contextlib.redirect_stdout(sys.stderr):
            report = find_missing_citations(profile_name)
        print(json.dumps(asdict(report)))
        return not (report.missing or report.broken)

    report = find_missing_citations(profile_name)
    built = [item for item in report.missing if item["profile"]]
    drafts = [item for item in report.missing if not item["profile"]]
    for text in report.skipped:
        print(f"-- Warning: {text}")
    for name in report.absent:
        print(f"-- Warning: {name} was not checked: there is no such file")
    for text in report.broken.values():
        print(f"!! {text[0].upper()}{text[1:]}")
    if built:
        print("!! Citations that are not in the bibliography:")
        for text in commit_check.describe(built):
            print(f"   - {text}")
    elif report.skipped or report.broken or report.absent:
        print("-- Nothing is missing in what could be checked.")
    else:
        print("-- Every citation is in the bibliography.")
    if drafts:
        print("-- Drafts that no profile uses yet also cite sources that are not in it:")
        for text in commit_check.describe(drafts):
            print(f"   - {text}")
    return not (built or report.broken)


def warn_missing_metadata(input_paths: list[str]) -> None:
    """Warn about metadata whose absence changes the output without an error.

    - Citations but no ``csl``: Pandoc prints author-date citations.
    - The main book prints an AI disclosure and this profile sets none.
    - A ``copyright`` disclosure that no page in this build includes.
    """

    try:
        metadata = profile_metadata.load_metadata(PROFILE_METADATA_FILES)
    except profile_metadata.MetadataError:
        return  # Pandoc reads the same files next and reports the problem.

    name = PROFILE.name if PROFILE else "default"
    hint = "" if name == "default" or (PROFILE and PROFILE.extends) else ', or add "extends": "default" to the profile'

    if not metadata.get("csl"):
        bib_keys = _metadata_bibliography_keys(metadata, name)
        if any(key in bib_keys for _path, _line, key, _text in iter_citations(input_paths)):
            print(
                f"-- Warning: profile '{name}' has citations but no citation style, so Pandoc uses its "
                f"author-date default. Set csl in its metadata{hint}."
            )

    if "ai-disclosure" not in metadata:
        definitions = _read_profile_definitions()
        if name != "default" and "default" in definitions:
            try:
                book = _resolve_metadata(_profile_chain("default", definitions), definitions).effective
            except profile_metadata.MetadataError:
                return  # Building the default profile reports the problem.
            if _disclosure_placement(book) != "none":
                print(
                    f"-- Warning: the default profile prints an AI disclosure but profile '{name}' has none. "
                    f"Set ai-disclosure in its metadata (placement: none if that is intended){hint}."
                )
    elif _disclosure_placement(metadata) == "copyright" and not _includes_disclosure(input_paths):
        print(
            f"-- Warning: profile '{name}' has an AI disclosure with placement 'copyright', but no page in this "
            "build includes build/ai-disclosure.md, so it is not printed. Include it, or set placement: titlepage."
        )


def _disclosure_placement(metadata: dict[str, Any]) -> str:
    """Where ``metadata`` prints its disclosure; "none" if there is nothing to print."""

    fields = profile_metadata.disclosure_fields(metadata.get("ai-disclosure"))
    if not (str(fields.get("statement") or "").strip() or metadata.get("provenance")):
        return "none"
    return str(fields.get("placement") or "none").strip().lower()


def maybe_run_epubcheck(epub_path: Path) -> None:
    """Run epubcheck if the CLI or JAR is available."""

    if not epub_path.exists():
        return

    if os.environ.get("SKIP_EPUBCHECK") == "1":
        print("-- SKIP_EPUBCHECK=1; skipping epubcheck validation.")
        return

    profile = os.environ.get("EPUBCHECK_PROFILE", EPUBCHECK_PROFILE)
    cmd: list[str] | None = None

    exe = shutil.which("epubcheck")
    if exe:
        # Resolve symlinks and check if it's actually a JAR file
        resolved = Path(exe).resolve()
        if resolved.suffix.lower() == ".jar":
            # It's a JAR file (common on some distros) - need java -jar
            java = shutil.which("java")
            if java:
                cmd = [java, "-jar", str(resolved), str(epub_path)]
            else:
                print("-- epubcheck found but is a JAR file and java not available.")
        else:
            cmd = [exe, str(epub_path)]
    else:
        jar_hint = os.environ.get("EPUBCHECK_JAR")
        if jar_hint:
            jar_path = Path(jar_hint).expanduser()
            if not jar_path.exists():
                print(f"-- EPUBCHECK_JAR is set but not found at {jar_path}; skipping epubcheck.")
                return
            java = shutil.which("java")
            if not java:
                print("-- java executable not found; cannot run EPUBCHECK_JAR.")
                return
            cmd = [java, "-jar", str(jar_path), str(epub_path)]

    if not cmd:
        print("-- epubcheck not found; skipping EPUB validation.")
        return

    if profile:
        cmd += ["--profile", profile]

    print("\n== Validating EPUB with epubcheck ==")
    run(cmd)


# Pattern to match citation spans with nested anchors in nav.xhtml
CITATION_SPAN_PATTERN = re.compile(
    r'<span\s+class="citation"[^>]*>.*?</span>',
    re.DOTALL
)


def _strip_citation_spans_from_nav(text: str) -> tuple[str, int]:
    """Remove citation spans (which may contain nested anchors) from nav.xhtml.
    
    Citations in headings create nested <a> elements in navigation which are
    invalid in EPUB. This strips the entire citation span.
    """
    updated, count = CITATION_SPAN_PATTERN.subn('', text)
    return updated, count


def _collect_epub_id_targets(zf: zipfile.ZipFile) -> dict[str, str]:
    targets: dict[str, str] = {}
    for item in zf.infolist():
        if not item.filename.startswith("EPUB/text/"):
            continue
        if not item.filename.endswith(".xhtml"):
            continue

        try:
            data = zf.read(item.filename).decode("utf-8")
        except UnicodeDecodeError:
            continue

        rel_path = item.filename.replace("EPUB/", "", 1)
        for match in ID_ATTR_PATTERN.finditer(data):
            targets.setdefault(match.group(1), rel_path)
    return targets


def _rewrite_internal_refs(
    text: str,
    pattern: re.Pattern,
    id_targets: dict[str, str],
) -> tuple[str, int, set[str]]:
    missing: set[str] = set()

    def repl(match: re.Match) -> str:
        ident = match.group("ident")
        target = id_targets.get(ident)
        if not target:
            missing.add(ident)
            return match.group(0)
        return f"{match.group('prefix')}{target}#{ident}{match.group('suffix')}"

    updated, count = pattern.subn(repl, text)
    return updated, count, missing


def _rewrite_epub_archive(
    source: Path,
    *,
    nav_text: str | None,
    toc_text: str | None,
    replacements: dict[str, str] | None = None,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir) / "patched.epub"
        with zipfile.ZipFile(source, "r") as src, zipfile.ZipFile(tmp_path, "w") as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if nav_text is not None and item.filename == "EPUB/nav.xhtml":
                    data = nav_text.encode("utf-8")
                elif toc_text is not None and item.filename == "EPUB/toc.ncx":
                    data = toc_text.encode("utf-8")
                elif replacements and item.filename in replacements:
                    data = replacements[item.filename].encode("utf-8")

                info = zipfile.ZipInfo(item.filename, date_time=item.date_time)
                info.compress_type = item.compress_type
                info.comment = item.comment
                info.extra = item.extra
                info.internal_attr = item.internal_attr
                info.external_attr = item.external_attr
                info.create_system = item.create_system
                info.flag_bits = item.flag_bits
                dst.writestr(info, data)

        shutil.move(tmp_path, source)


def _extract_spine_hrefs(zf: zipfile.ZipFile) -> list[str]:
    try:
        data = zf.read("EPUB/content.opf").decode("utf-8")
    except KeyError:
        return []

    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []

    ns = {"opf": "http://www.idpf.org/2007/opf"}
    manifest: dict[str, str] = {}
    for item in root.findall(".//opf:manifest/opf:item", ns):
        item_id = item.attrib.get("id")
        href = item.attrib.get("href")
        if item_id and href:
            manifest[item_id] = href

    hrefs: list[str] = []
    for itemref in root.findall(".//opf:spine/opf:itemref", ns):
        idref = itemref.attrib.get("idref")
        if not idref:
            continue
        href = manifest.get(idref)
        if href:
            hrefs.append(href)
    return hrefs


def _is_chapter_href(href: str) -> bool:
    return href.startswith("text/ch")


def _insert_before(parent: ET.Element, new_node: ET.Element, ref_node: ET.Element) -> None:
    children = list(parent)
    try:
        index = children.index(ref_node)
    except ValueError:
        parent.append(new_node)
        return
    parent.insert(index, new_node)


def _heading_level_from_tag(tag: str) -> int | None:
    if not isinstance(tag, str):
        return None

    local = tag
    if tag.startswith(XHTML):
        local = tag[len(XHTML) :]
    if not local.startswith("h"):
        return None
    suffix = local[1:]
    if not suffix.isdigit():
        return None
    level = int(suffix)
    if 1 <= level <= 6:
        return level
    return None


def _resolve_heading_identifier(
    elem: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
) -> str | None:
    ident = elem.get("id")
    if ident:
        return ident

    parent = parent_map.get(elem)
    visited = 0
    while parent is not None and visited < 6:
        ident = parent.get("id")
        if ident:
            return ident
        parent = parent_map.get(parent)
        visited += 1
    return None


def _populate_anchor_from_heading(anchor: ET.Element, heading: HeadingContent | NavHeading) -> None:
    for child in list(anchor):
        anchor.remove(child)
    anchor.text = None

    lead_text = getattr(heading, "lead_text", "") or ""
    if lead_text:
        anchor.text = lead_text

    for child in getattr(heading, "children", []):
        anchor.append(copy.deepcopy(child))
    has_children = len(list(anchor)) > 0
    if (anchor.text is None or anchor.text.strip() == "") and not has_children and getattr(heading, "plain_text", ""):
        anchor.text = heading.plain_text


def _append_nav_children(parent_li: ET.Element, base_href: str, nodes: list[NavHeading]) -> None:
    if not nodes:
        return

    child_ol = ET.Element(f"{XHTML}ol", {"class": "toc"})
    for node in nodes:
        child_li = ET.Element(f"{XHTML}li")
        anchor = ET.SubElement(child_li, f"{XHTML}a", {"href": f"{base_href}#{node.identifier}"})
        _populate_anchor_from_heading(anchor, node)
        if node.subsections:
            _append_nav_children(child_li, base_href, node.subsections)
        child_ol.append(child_li)

    parent_li.append(child_ol)


def _append_ncx_children(
    parent_nav_point: ET.Element,
    base_href: str,
    nodes: list[NavHeading],
    id_counter: itertools.count,
) -> None:
    for node in nodes:
        child = ET.SubElement(parent_nav_point, f"{NCX}navPoint", {"id": f"navPoint-{next(id_counter)}"})
        nav_label = ET.SubElement(child, f"{NCX}navLabel")
        text_elem = ET.SubElement(nav_label, f"{NCX}text")
        text_elem.text = node.plain_text or node.lead_text or node.identifier
        ET.SubElement(child, f"{NCX}content", {"src": f"{base_href}#{node.identifier}"})
        if node.subsections:
            _append_ncx_children(child, base_href, node.subsections, id_counter)


REDUNDANT_NAV_TITLES = {"table of contents"}
NAV_TITLE_COMMENT_PREFIX = "nav-title:"


def _extract_nav_title_marker(root: ET.Element) -> str | None:
    for elem in root.iter():
        if elem.tag is ET.Comment:
            text = (elem.text or "").strip()
            if text.lower().startswith(NAV_TITLE_COMMENT_PREFIX):
                return text[len(NAV_TITLE_COMMENT_PREFIX):].strip()
        nav_attr = (elem.attrib.get("data-nav-title") or "").strip()
        if nav_attr:
            return nav_attr
    return None


def _serialize_nav_tree(root: ET.Element) -> str:
    return "\n".join([XML_DECL, NAV_DOCTYPE, ET.tostring(root, encoding="unicode", method="xml")])


def _serialize_xml_tree(root: ET.Element) -> str:
    return "\n".join([XML_DECL, ET.tostring(root, encoding="unicode", method="xml")])


def _load_heading_content(
    zf: zipfile.ZipFile,
    href: str,
    cache: dict[str, HeadingContent | None],
) -> HeadingContent | None:
    if href in cache:
        return cache[href]

    try:
        data = zf.read(f"EPUB/{href}").decode("utf-8")
    except KeyError:
        cache[href] = None
        return None

    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    try:
        root = ET.fromstring(data, parser=parser)
    except ET.ParseError:
        cache[href] = None
        return None

    ET.register_namespace("", XHTML_NS)
    ET.register_namespace("epub", EPUB_NS)
    parent_map: dict[ET.Element, ET.Element] = {
        child: parent
        for parent in root.iter()
        for child in list(parent)
    }
    nav_title = _extract_nav_title_marker(root)
    main_heading: HeadingContent | None = None
    subheadings: list[NavHeading] = []
    stack: list[tuple[int, list[NavHeading]]] = [(1, subheadings)]

    for elem in root.iter():
        level = _heading_level_from_tag(elem.tag)
        if level is None:
            continue

        identifier = _resolve_heading_identifier(elem, parent_map)
        lead_text = elem.text or ""
        child_nodes = [copy.deepcopy(child) for child in elem]
        plain_text = "".join(elem.itertext()).strip() or identifier or Path(href).stem

        if level == 1:
            if main_heading is None:
                main_heading = HeadingContent(
                    lead_text=lead_text,
                    children=child_nodes,
                    plain_text=plain_text,
                    subheadings=subheadings,
                )
            stack = [(1, subheadings)]
            continue

        if level < 2 or level > TOC_MAX_DEPTH:
            continue
        if not identifier:
            continue

        nav_heading = NavHeading(
            level=level,
            identifier=identifier,
            lead_text=lead_text,
            children=child_nodes,
            plain_text=plain_text,
            subsections=[],
        )

        while stack and level <= stack[-1][0]:
            stack.pop()
        if not stack:
            stack = [(1, subheadings)]

        stack[-1][1].append(nav_heading)
        stack.append((level, nav_heading.subsections))

    if main_heading is None and subheadings:
        promoted = subheadings.pop(0)
        merged_children = list(promoted.subsections)
        merged_children.extend(subheadings)
        main_heading = HeadingContent(
            lead_text=promoted.lead_text,
            children=promoted.children,
            plain_text=promoted.plain_text,
            subheadings=merged_children,
        )

    if main_heading is None and nav_title:
        main_heading = HeadingContent(
            lead_text=nav_title,
            children=[],
            plain_text=nav_title,
            subheadings=subheadings,
        )

    if main_heading is None:
        main_heading = HeadingContent(
            lead_text="",
            children=[],
            plain_text=Path(href).stem,
            subheadings=subheadings,
        )

    cache[href] = main_heading
    return main_heading


def _format_missing_targets(hrefs: list[str]) -> str:
    if len(hrefs) <= 3:
        return ", ".join(hrefs)
    preview = ", ".join(hrefs[:3])
    return f"{preview}..."


def _augment_nav_with_missing_chapters(
    nav_text: str,
    zf: zipfile.ZipFile,
    spine_hrefs: list[str],
    heading_cache: dict[str, HeadingContent | None],
) -> tuple[str, int]:
    if not nav_text:
        return nav_text, 0

    ET.register_namespace("", XHTML_NS)
    ET.register_namespace("epub", EPUB_NS)
    try:
        root = ET.fromstring(nav_text)
    except ET.ParseError:
        return nav_text, 0

    nav_elem = root.find(f".//{XHTML}nav[@{EPUB}type='toc']")
    if nav_elem is None:
        return nav_text, 0

    ol = nav_elem.find(f"{XHTML}ol")
    if ol is None:
        return nav_text, 0

    existing: dict[str, ET.Element] = {}
    original_children = [ET.tostring(li, encoding="unicode", method="xml") for li in list(ol)]
    max_id = 0
    for li in list(ol):
        anchor = li.find(f"{XHTML}a")
        if anchor is None:
            continue
        href = anchor.get("href") or ""
        base_href = href.split("#", 1)[0]
        if base_href:
            existing.setdefault(base_href, li)
        ident = li.get("id")
        if ident:
            match = re.search(r"(\d+)$", ident)
            if match:
                max_id = max(max_id, int(match.group(1)))

    present = set(existing.keys())
    chapter_hrefs = [href for href in spine_hrefs if _is_chapter_href(href)]
    id_counter = itertools.count(max_id + 1)
    new_children: list[ET.Element] = []
    missing_titles: list[str] = []

    for href in chapter_hrefs:
        heading = _load_heading_content(zf, href, heading_cache)
        next_id = next(id_counter)
        li: ET.Element
        if heading:
            li = ET.Element(f"{XHTML}li", {"id": f"toc-li-{next_id}"})
            anchor = ET.SubElement(li, f"{XHTML}a", {"href": href})
            _populate_anchor_from_heading(anchor, heading)
            heading_text = (heading.plain_text or "").strip().lower()
            if heading_text not in REDUNDANT_NAV_TITLES:
                _append_nav_children(li, href, heading.subheadings)
        else:
            missing_titles.append(href)
            source = existing.get(href)
            if source is not None:
                li = copy.deepcopy(source)
            else:
                li = ET.Element(f"{XHTML}li")
            li.set("id", f"toc-li-{next_id}")
            anchor = li.find(f"{XHTML}a")
            if anchor is None:
                anchor = ET.SubElement(li, f"{XHTML}a", {"href": href})
            if not anchor.get("href"):
                anchor.set("href", href)
            if "".join(anchor.itertext()).strip() == "":
                anchor.text = href
        new_children.append(li)

    if not new_children:
        return nav_text, 0

    new_serialized = [ET.tostring(li, encoding="unicode", method="xml") for li in new_children]
    if original_children == new_serialized:
        if missing_titles:
            print(
                f"-- Warning: unable to infer nav titles for {len(missing_titles)} chapters: {_format_missing_targets(missing_titles)}"
            )
        return nav_text, 0

    for child in list(ol):
        ol.remove(child)
    for li in new_children:
        ol.append(li)

    if missing_titles:
        print(
            f"-- Warning: unable to infer nav titles for {len(missing_titles)} chapters: {_format_missing_targets(missing_titles)}"
        )

    added = len([href for href in chapter_hrefs if href not in present])
    return _serialize_nav_tree(root), added


def _augment_ncx_with_missing_chapters(
    toc_text: str,
    zf: zipfile.ZipFile,
    spine_hrefs: list[str],
    heading_cache: dict[str, HeadingContent | None],
) -> tuple[str, int]:
    if not toc_text:
        return toc_text, 0

    ET.register_namespace("", NCX_NS)
    try:
        root = ET.fromstring(toc_text)
    except ET.ParseError:
        return toc_text, 0

    nav_map = root.find(f"{NCX}navMap")
    if nav_map is None:
        return toc_text, 0

    existing: dict[str, ET.Element] = {}
    original_children = [ET.tostring(nav_point, encoding="unicode", method="xml") for nav_point in list(nav_map)]
    max_id = 0
    for nav_point in list(nav_map):
        content = nav_point.find(f"{NCX}content")
        if content is None:
            continue
        src = content.get("src") or ""
        base_href = src.split("#", 1)[0]
        if base_href:
            existing.setdefault(base_href, nav_point)
        ident = nav_point.get("id")
        if ident:
            match = re.search(r"(\d+)$", ident)
            if match:
                max_id = max(max_id, int(match.group(1)))

    present = set(existing.keys())
    chapter_hrefs = [href for href in spine_hrefs if _is_chapter_href(href)]
    id_counter = itertools.count(max_id + 1)
    new_points: list[ET.Element] = []
    missing_titles: list[str] = []

    for href in chapter_hrefs:
        heading = _load_heading_content(zf, href, heading_cache)
        next_id = next(id_counter)
        if heading:
            nav_point = ET.Element(f"{NCX}navPoint", {"id": f"navPoint-{next_id}"})
            nav_label = ET.SubElement(nav_point, f"{NCX}navLabel")
            text_elem = ET.SubElement(nav_label, f"{NCX}text")
            text_elem.text = heading.plain_text or Path(href).stem
            ET.SubElement(nav_point, f"{NCX}content", {"src": href})
            heading_text = (heading.plain_text or "").strip().lower()
            if heading_text not in REDUNDANT_NAV_TITLES:
                _append_ncx_children(nav_point, href, heading.subheadings, id_counter)
        else:
            missing_titles.append(href)
            source = existing.get(href)
            if source is not None:
                nav_point = copy.deepcopy(source)
            else:
                nav_point = ET.Element(f"{NCX}navPoint")
            nav_point.set("id", f"navPoint-{next_id}")
            nav_label = nav_point.find(f"{NCX}navLabel")
            if nav_label is None:
                nav_label = ET.SubElement(nav_point, f"{NCX}navLabel")
            text_elem = nav_label.find(f"{NCX}text")
            if text_elem is None:
                text_elem = ET.SubElement(nav_label, f"{NCX}text")
            if not (text_elem.text or "").strip():
                text_elem.text = href
            content = nav_point.find(f"{NCX}content")
            if content is None:
                content = ET.SubElement(nav_point, f"{NCX}content")
            content.set("src", href)
        new_points.append(nav_point)

    if not new_points:
        return toc_text, 0

    new_serialized = [ET.tostring(nav_point, encoding="unicode", method="xml") for nav_point in new_points]
    if original_children == new_serialized:
        if missing_titles:
            print(
                f"-- Warning: unable to infer NCX titles for {len(missing_titles)} chapters: {_format_missing_targets(missing_titles)}"
            )
        return toc_text, 0

    for child in list(nav_map):
        nav_map.remove(child)
    for nav_point in new_points:
        nav_map.append(nav_point)

    if missing_titles:
        print(
            f"-- Warning: unable to infer NCX titles for {len(missing_titles)} chapters: {_format_missing_targets(missing_titles)}"
        )

    added = len([href for href in chapter_hrefs if href not in present])
    return _serialize_xml_tree(root), added


def repair_epub_navigation(epub_path: Path) -> None:
    """Ensure nav.xhtml and toc.ncx never reference fragment-only paths."""

    if not epub_path.exists():
        return

    nav_updated: str | None = None
    toc_updated: str | None = None
    nav_fixes = toc_fixes = 0
    nav_added = toc_added = 0
    citation_strips = 0
    nav_changed = toc_changed = False
    missing_ids: set[str] = set()

    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            try:
                nav_raw = zf.read("EPUB/nav.xhtml").decode("utf-8")
            except KeyError:
                nav_raw = None

            try:
                toc_raw = zf.read("EPUB/toc.ncx").decode("utf-8")
            except KeyError:
                toc_raw = None

            if nav_raw is None and toc_raw is None:
                return

            id_targets = _collect_epub_id_targets(zf)
            spine_hrefs = _extract_spine_hrefs(zf)
            heading_cache: dict[str, HeadingContent | None] = {}

            nav_updated = nav_raw
            toc_updated = toc_raw

            if nav_raw:
                nav_updated, nav_fixes, missing = _rewrite_internal_refs(nav_raw, NAV_LINK_PATTERN, id_targets)
                missing_ids.update(missing)
                nav_updated, nav_added = _augment_nav_with_missing_chapters(
                    nav_updated,
                    zf,
                    spine_hrefs,
                    heading_cache,
                )
                # Strip citation spans which may contain nested anchors (invalid in EPUB nav)
                nav_updated, citation_strips = _strip_citation_spans_from_nav(nav_updated)
                nav_changed = nav_raw != nav_updated

            if toc_raw:
                toc_updated, toc_fixes, missing = _rewrite_internal_refs(toc_raw, NCX_LINK_PATTERN, id_targets)
                missing_ids.update(missing)
                toc_updated, toc_added = _augment_ncx_with_missing_chapters(
                    toc_updated,
                    zf,
                    spine_hrefs,
                    heading_cache,
                )
                toc_changed = toc_raw != toc_updated
    except zipfile.BadZipFile:
        print("-- Unable to inspect EPUB archive; skipping nav/toc repair.")
        return

    if (nav_fixes + toc_fixes + nav_added + toc_added + citation_strips) == 0 and not nav_changed and not toc_changed:
        if missing_ids:
            print(f"-- Warning: {len(missing_ids)} nav/toc ids missing chapter targets: {sorted(missing_ids)[:5]}...")
        return

    print("\n== Repairing EPUB navigation targets ==")
    if nav_fixes:
        print(f"-- Updated {nav_fixes} entries in nav.xhtml")
    if nav_added:
        print(f"-- Added {nav_added} missing chapters to nav.xhtml")
    if citation_strips:
        print(f"-- Stripped {citation_strips} citation spans from nav.xhtml (nested anchors)")
    if nav_changed and not (nav_fixes or nav_added or citation_strips):
        print("-- Rebuilt nav.xhtml to match spine order")
    if toc_fixes:
        print(f"-- Updated {toc_fixes} entries in toc.ncx")
    if toc_added:
        print(f"-- Added {toc_added} missing chapters to toc.ncx")
    if toc_changed and not (toc_fixes or toc_added):
        print("-- Rebuilt toc.ncx to match spine order")
    if missing_ids:
        print(f"-- Warning: unable to resolve targets for {len(missing_ids)} ids: {sorted(missing_ids)[:5]}...")

    _rewrite_epub_archive(epub_path, nav_text=nav_updated, toc_text=toc_updated)


def read_book_order(for_format: str | None = None) -> list[str]:
    """
    Read book-order.txt and return a list of input file paths (as strings),
    resolved relative to ROOT.

    - Ignores blank lines
    - Ignores lines starting with '#'
    - If ``for_format`` is given, entries tagged ``# [skip: <format>]`` are
      excluded (e.g. ``for_format="pdf"`` omits cover pages not wanted in
      KDP print interiors).
    """
    try:
        order_data = load_book_order(BOOK_ORDER)
    except FileNotFoundError:
        print(f"!! book-order.txt not found at {BOOK_ORDER}")
        sys.exit(1)

    order_nodes = walk_order_entries(order_data, ROOT)
    inputs = flatten_nodes(order_nodes)
    write_wrapper_metadata(order_nodes, CONTAINER_WRAPPERS_JSON)
    if not inputs:
        print("!! No input files found in book-order.txt")
        sys.exit(1)

    if for_format:
        skip_set = set(order_data.skip_for_formats.get(for_format.lower(), []))
        if skip_set:
            skipped = [p for p in inputs if any(p.endswith(s) or s in p for s in skip_set)]
            inputs = [p for p in inputs if not any(p.endswith(s) or s in p for s in skip_set)]
            for s in skipped:
                print(f"-- Skipping (format={for_format}): {s}")

    return inputs


def build_epub(use_filter: bool = True) -> None:
    ensure_build_dir()
    run_tag_by_dir()
    run_generate_toc()
    run_generate_order_snapshot()
    ensure_metadata_json()
    inputs = read_book_order()
    verify_citations(inputs)
    warn_missing_metadata(inputs)

    prepare_ai_disclosure_include()

    cmd = ["pandoc", *inputs, f"--from={PANDOC_MARKDOWN_INPUT}"]

    append_metadata_files(cmd)

    # Attach cover image to EPUB if present
    if COVER_IMAGE and COVER_IMAGE.exists():
        cmd += ["--epub-cover-image", str(COVER_IMAGE)]

    cmd += ["--top-level-division=chapter"]

    for css in iter_css_files():
        if css.exists():
            cmd += ["--css", str(css)]

    append_profile_filter(cmd)
    append_catalog_collections_filter(cmd)

    append_semantic_filters(cmd, enabled=use_filter)

    enable_citations(cmd)

    cmd += ["-o", str(EPUB_OUT)]
    run(cmd)
    repair_epub_navigation(EPUB_OUT)
    apply_epub_titlepage_notice(EPUB_OUT)
    maybe_run_epubcheck(EPUB_OUT)


def build_office_format(
    *,
    output_path: Path,
    writer: str | None,
    use_filter: bool = True,
) -> None:
    """Shared helper for Word-family outputs (DOCX/RTF)."""

    ensure_build_dir()
    run_tag_by_dir()
    run_generate_toc()
    run_generate_order_snapshot()
    ensure_metadata_json()
    inputs = read_book_order()
    verify_citations(inputs)
    warn_missing_metadata(inputs)

    prepare_ai_disclosure_include()

    cmd = ["pandoc", *inputs, f"--from={PANDOC_MARKDOWN_INPUT}", "--standalone", "--top-level-division=chapter"]

    append_metadata_files(cmd)

    if writer:
        cmd += ["-t", writer]

    append_profile_filter(cmd)
    append_catalog_collections_filter(cmd)

    append_semantic_filters(cmd, enabled=use_filter)

    enable_citations(cmd)

    cmd += ["-o", str(output_path)]
    run(cmd)


def build_docx(use_filter: bool = True) -> None:
    build_office_format(output_path=DOCX_OUT, writer="docx", use_filter=use_filter)


def build_rtf(use_filter: bool = True) -> None:
    build_office_format(output_path=RTF_OUT, writer="rtf", use_filter=use_filter)

def make_pdf_base_cmd(
    use_filter: bool = True,
    pdfmode: str | None = None,
    include_sentinel: bool = False,
) -> list[str]:
    """Build the common Pandoc command for PDF/LaTeX output.

    If ``pdfmode`` is provided (e.g. "screen" or "print"), it is passed
    through as a Pandoc variable so the LaTeX header can switch layouts.
    """
    run_tag_by_dir()
    run_generate_toc()
    run_generate_order_snapshot()
    ensure_metadata_json()
    inputs = read_book_order(for_format="pdf")
    verify_citations(inputs)
    warn_missing_metadata(inputs)
    prepare_ai_disclosure_include()

    cmd: list[str] = ["pandoc", *inputs, f"--from={PANDOC_MARKDOWN_INPUT}"]

    append_metadata_files(cmd)

    # Allow overriding pdfmode from the CLI (e.g., pdf-screen/pdf-print)
    if pdfmode:
        cmd += [f"--variable=pdfmode:{pdfmode}"]
        
        # Create a temp LaTeX file that defines \pdfmode for use in pdf-header.tex
        # Pandoc's --variable doesn't create LaTeX commands, so we do it manually
        pdfmode_tex = BUILD_DIR / "pdfmode-def.tex"
        pdfmode_tex.write_text(f"\\newcommand{{\\pdfmode}}{{{pdfmode}}}\n")
        cmd += ["--include-in-header", str(pdfmode_tex)]

    # Set paper size and margins
    # Note: These must be passed as Pandoc variables since geometry package
    # is loaded by Pandoc's template before our header is included
    if pdfmode == "print":
        # KDP print: 6.69×9.61" trim size with dynamically calculated margins
        
        # Safety buffer: add extra inches above the KDP minimum gutter to absorb
        # content that bleeds left of the text block left edge. Known bleed sources:
        # - colortbl \rowcolors background fills extend \tabcolsep (2.5pt=1.77bp)
        #   to the LEFT of the table's @{} column spec boundary. This is a known
        #   colortbl behaviour: row color fills include the outer \tabcolsep even
        #   when @{} is used in the column spec.
        # - Rounding of LaTeX \real{} column width fractions can add ~0.04bp.
        # Minimum needed: 2.5pt (1.77bp) + safety = ~2bp ≈ 0.028". Use 0.05" 
        # (3.6bp) to give plenty of headroom while keeping text-block reduction 
        # minimal (0.025" wider margins = 1.8bp per side).
        _KDP_GUTTER_BUFFER = 0.05
        
        # Get previous build info to predict optimal gutter
        prev_page_count = estimate_page_count_from_previous_build(PDF_OUT_PRINT)
        
        if prev_page_count:
            # Use predictive heuristic to find stable gutter margin.
            # The stability test uses official KDP minimums (no buffer) so that
            # page-count tier boundaries are detected correctly. The buffer is
            # applied only to the final LaTeX geometry value.
            old_gutter = get_kdp_gutter_margin(prev_page_count)
            
            # Predict what page count we'd get with each possible gutter tier
            # and collect all stable configurations
            gutter_candidates = [0.375, 0.5, 0.625, 0.75, 0.875]
            stable_options = []
            
            for candidate_gutter in gutter_candidates:
                predicted_count = predict_page_count_from_margin_change(
                    old_page_count=prev_page_count,
                    old_gutter=old_gutter,
                    new_gutter=candidate_gutter,
                )
                required_gutter = get_kdp_gutter_margin(predicted_count)
                
                # Found a stable configuration: predicted count matches gutter tier
                if required_gutter == candidate_gutter:
                    stable_options.append((candidate_gutter, predicted_count))
            
            if stable_options:
                # Choose the most conservative option (largest gutter) for headroom
                # under the 828-page limit
                kdp_minimum, predicted_pages = stable_options[-1]
                gutter = kdp_minimum + _KDP_GUTTER_BUFFER
                print(f"→ Predicted {predicted_pages} pages with {kdp_minimum}\" KDP minimum gutter → using {gutter}\" (based on {prev_page_count}-page previous build)")
            else:
                # No stable solution found (shouldn't happen), use conservative
                kdp_minimum = 0.875
                gutter = kdp_minimum + _KDP_GUTTER_BUFFER
                print(f"→ Using conservative KDP margins: {gutter}\" gutter")
        else:
            # No previous build: use conservative margins for thick books
            kdp_minimum = 0.875
            gutter = kdp_minimum + _KDP_GUTTER_BUFFER
            print(f"→ No previous build found, using conservative KDP margins: {gutter}\" gutter")
        
        # KDP minimums: outside 0.375", top/bottom 0.375"
        # We use professional book margins for comfortable reading
        # (KDP gutter requirement met, other margins generous for readability)
        # Both left (gutter on odd/recto pages) and right (gutter on even/verso
        # pages) must meet the KDP minimum. Use the same buffer on both sides.
        geometry_opts = f"paperwidth=6.69in,paperheight=9.61in,left={gutter}in,right={gutter}in,top=0.75in,bottom=0.875in,twoside=false"
        cmd += [f"--variable=geometry:{geometry_opts}"]
    else:
        # Digital ("screen") PDFs: the profile's pdf_page, US Letter by default.
        cmd += [f"--variable=geometry:{digital_pdf_geometry()}"]

    cmd += [
        "--top-level-division=chapter",
        "--pdf-engine=xelatex",  # ignored when -t latex, fine to leave
        "--columns=50",  # Force wrapping table columns in LaTeX output
    ]

    headers = [BLOCKQUOTE_STYLE]

    if PDF_LAYOUT_OVERRIDES.exists():
        headers.append(PDF_LAYOUT_OVERRIDES)

    headers.append(PDF_HEADER)

    if include_sentinel:
        headers.append(SENTINEL_HEADER)

    notice_header = prepare_pdf_titlepage_notice()
    if notice_header:
        headers.append(notice_header)

    for header in headers:
        if header.exists():
            cmd += ["--include-in-header", str(header)]

    append_profile_filter(cmd)
    append_catalog_collections_filter(cmd)

    append_semantic_filters(cmd, enabled=use_filter)

    enable_citations(cmd)

    return cmd


def get_kdp_gutter_margin(page_count: int) -> float:
    """Calculate KDP-required gutter (inside) margin based on page count.
    
    KDP perfect binding requirements:
    - 24-150 pages: 0.375" minimum
    - 151-300 pages: 0.5" minimum
    - 301-500 pages: 0.625" minimum
    - 501-700 pages: 0.75" minimum
    - 701-828 pages: 0.875" minimum
    
    Args:
        page_count: Number of pages in the book
        
    Returns:
        Minimum gutter margin in inches
    """
    if page_count <= 150:
        return 0.375
    elif page_count <= 300:
        return 0.5
    elif page_count <= 500:
        return 0.625
    elif page_count <= 700:
        return 0.75
    else:
        return 0.875


def predict_page_count_from_margin_change(
    old_page_count: int,
    old_gutter: float,
    new_gutter: float,
    trim_width: float = 6.69,
    trim_height: float = 9.61,
    outside: float = 0.75,
    top: float = 0.75,
    bottom: float = 0.875,
) -> int:
    """Predict page count from margin changes using text area ratio.
    
    Page count scales inversely with text area: if you reduce the text area
    by 10%, you need 10% more pages to fit the same content.
    
    Args:
        old_page_count: Page count from previous build
        old_gutter: Gutter margin used in previous build
        new_gutter: Proposed new gutter margin
        trim_width: Paper width in inches
        trim_height: Paper height in inches
        outside: Outside margin in inches
        top: Top margin in inches
        bottom: Bottom margin in inches
        
    Returns:
        Predicted page count with new margins
    """
    # Calculate old text area
    old_text_width = trim_width - old_gutter - outside
    old_text_height = trim_height - top - bottom
    old_text_area = old_text_width * old_text_height
    
    # Calculate new text area
    new_text_width = trim_width - new_gutter - outside
    new_text_height = trim_height - top - bottom
    new_text_area = new_text_width * new_text_height
    
    # Page count scales inversely with text area
    predicted_pages = int(old_page_count * (old_text_area / new_text_area) + 0.5)
    
    return predicted_pages


def estimate_page_count_from_previous_build(output_path: Path) -> int | None:
    """Get page count from previous PDF build if available.
    
    Args:
        output_path: Path to PDF file
        
    Returns:
        Page count or None if file doesn't exist or pdfinfo fails
    """
    if not output_path.exists():
        return None
    
    try:
        result = subprocess.run(
            ["pdfinfo", str(output_path)],
            capture_output=True,
            text=True,
            check=True,
        )
        for line in result.stdout.splitlines():
            if line.startswith("Pages:"):
                return int(line.split(":")[1].strip())
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        pass
    
    return None


# ─────────────────────────────────────────────────────────────────────────────
# KDP Pre-Submission Check
# ─────────────────────────────────────────────────────────────────────────────

_KDP_MAX_PAGES = 828  # KDP hard limit for 6×9" perfect binding


def check_print_pdf(pdf_path: Path | None = None, *, fast: bool = False) -> bool:
    """Run KDP pre-submission checks on the print PDF.

    Performs four checks:
      1. Page count    — within KDP's 828-page hard limit
      2. Page dimensions — match the trim size from iasp-config.yaml (±2pt)
      3. Font embedding  — all fonts embedded (KDP requirement)
      4. Gutter margins  — full Ghostscript bbox scan; skipped when fast=True

    Args:
        pdf_path: Path to the print PDF; defaults to PDF_OUT_PRINT.
        fast: If True, skip the Ghostscript gutter scan (~2 min) and print a
              reminder to run 'pdf-check' before uploading to KDP.

    Returns:
        True if every performed check passes, False if any check fails.
    """
    if pdf_path is None:
        pdf_path = PDF_OUT_PRINT

    _SEP = "─" * 66
    _W = 26  # label column width

    print(f"\n{_SEP}")
    print(f"  KDP Print Pre-Check")
    print(f"  {pdf_path}")
    print(_SEP)

    if not pdf_path.exists():
        print(f"  FAIL — file not found: {pdf_path}")
        print(_SEP)
        return False

    all_passed = True

    # ── 1. Page count ──────────────────────────────────────────────────────
    label = "[1/4] Page count"
    page_count = probe_pdf_page_count(pdf_path)
    if page_count is None:
        print(f"\n  {label:<{_W}} SKIP — pdfinfo unavailable")
    elif page_count > _KDP_MAX_PAGES:
        print(f"\n  {label:<{_W}} FAIL — {page_count} pages exceeds KDP limit of {_KDP_MAX_PAGES}")
        all_passed = False
    else:
        req = get_kdp_gutter_margin(page_count)
        print(f"\n  {label:<{_W}} PASS — {page_count} pages  (max: {_KDP_MAX_PAGES},  gutter req: {req}\")")

    # ── 2. Page dimensions ─────────────────────────────────────────────────
    label = "[2/4] Page dimensions"
    kdp_cfg = _config_section("kdp")
    exp_w_in = _config_float(kdp_cfg.get("trim_width"), 6.69)
    exp_h_in = _config_float(kdp_cfg.get("trim_height"), 9.61)
    exp_w_pt = round(exp_w_in * 72, 2)
    exp_h_pt = round(exp_h_in * 72, 2)
    _DIM_TOL = 2.0  # ±2pt (~0.028")
    try:
        pi = subprocess.run(
            ["pdfinfo", str(pdf_path)],
            capture_output=True, text=True, check=False,
        )
        found_w: float | None = None
        found_h: float | None = None
        for line in pi.stdout.splitlines():
            if line.lower().startswith("page size"):
                parts = line.split(":", 1)[-1].strip().split()
                # "481.89 x 691.65 pts" → ['481.89', 'x', '691.65', 'pts']
                if len(parts) >= 3:
                    try:
                        found_w, found_h = float(parts[0]), float(parts[2])
                    except ValueError:
                        pass
                break
        if found_w is None:
            print(f"  {label:<{_W}} SKIP — could not parse page size from pdfinfo")
        elif abs(found_w - exp_w_pt) <= _DIM_TOL and abs(found_h - exp_h_pt) <= _DIM_TOL:
            print(f"  {label:<{_W}} PASS — {found_w:.1f} × {found_h:.1f} pt  ({exp_w_in}\" × {exp_h_in}\")")
        else:
            print(
                f"  {label:<{_W}} FAIL — got {found_w:.1f} × {found_h:.1f} pt,"
                f" expected {exp_w_pt:.1f} × {exp_h_pt:.1f} pt"
            )
            all_passed = False
    except FileNotFoundError:
        print(f"  {label:<{_W}} SKIP — pdfinfo not found")

    # ── 3. Font embedding ──────────────────────────────────────────────────
    label = "[3/4] Font embedding"
    try:
        pf = subprocess.run(
            ["pdffonts", str(pdf_path)],
            capture_output=True, text=True, check=False,
        )
        lines = pf.stdout.splitlines()
        unembedded: list[str] = []
        if len(lines) >= 2:
            # Find "emb" column by its position in the header line
            emb_pos = lines[0].find("emb")
            if emb_pos >= 0:
                for line in lines[2:]:
                    if len(line) > emb_pos and line[emb_pos: emb_pos + 3].strip() == "no":
                        font_name = line.split()[0] if line.split() else "?"
                        unembedded.append(font_name)
        if not unembedded:
            print(f"  {label:<{_W}} PASS — all fonts embedded")
        else:
            names = ", ".join(unembedded[:5])
            extra_s = f" (+{len(unembedded) - 5} more)" if len(unembedded) > 5 else ""
            print(f"  {label:<{_W}} FAIL — {len(unembedded)} unembedded: {names}{extra_s}")
            all_passed = False
    except FileNotFoundError:
        print(f"  {label:<{_W}} SKIP — pdffonts not found")

    # ── 4. Gutter margins ──────────────────────────────────────────────────
    # In a twoside=false print book, odd (recto) pages have the gutter on the
    # LEFT, even (verso) pages have the gutter on the RIGHT.  Both must clear
    # the KDP minimum.
    label = "[4/4] Gutter margins"
    if fast:
        print(f"  {label:<{_W}} SKIP — run 'python3 build_book.py pdf-check' before uploading")
    elif page_count is None:
        print(f"  {label:<{_W}} SKIP — page count unknown, cannot determine threshold")
    else:
        kdp_min_bp = get_kdp_gutter_margin(page_count) * 72.0
        page_w_bp = exp_w_pt  # page width in bp (= pt at 72dpi)
        print(
            f"  {label:<{_W}} scanning {page_count} pages (~2 min) ...",
            end="", flush=True,
        )
        gs = subprocess.run(
            ["gs", "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=bbox", str(pdf_path)],
            capture_output=True, text=True,
        )
        violations: list[tuple[int, str, float]] = []  # (page, side, margin_bp)
        min_left = float("inf")
        min_right = float("inf")
        pg = 0
        for line in gs.stderr.splitlines():
            if "%%HiResBoundingBox:" in line:
                pg += 1
                try:
                    parts = line.split()
                    x1, x2 = float(parts[1]), float(parts[3])
                    if pg % 2 == 1:  # odd/recto: gutter is left
                        min_left = min(min_left, x1)
                        if x1 < kdp_min_bp:
                            violations.append((pg, "L", x1))
                    else:            # even/verso: gutter is right
                        right_margin = page_w_bp - x2
                        min_right = min(min_right, right_margin)
                        if right_margin < kdp_min_bp:
                            violations.append((pg, "R", right_margin))
                except (IndexError, ValueError):
                    pass
        left_s  = f"{min_left:.1f}bp"  if min_left  != float("inf") else "—"
        right_s = f"{min_right:.1f}bp" if min_right != float("inf") else "—"
        if not violations:
            print(
                f"\r  {label:<{_W}} PASS — "
                f"left(odd) min: {left_s},  right(even) min: {right_s},  "
                f"threshold: {kdp_min_bp:.1f}bp     "
            )
        else:
            print(
                f"\r  {label:<{_W}} FAIL — {len(violations)} pages below"
                f" {kdp_min_bp:.1f}bp  "
                f"(left min: {left_s}, right min: {right_s})"
            )
            for pg_num, side, margin in violations[:10]:
                side_label = "left" if side == "L" else "right"
                print(f"        Page {pg_num} ({side_label}): {margin:.3f}bp")
            if len(violations) > 10:
                print(f"        ... and {len(violations) - 10} more")
            all_passed = False

    # ── Summary ────────────────────────────────────────────────────────────
    print(f"\n{_SEP}")
    if all_passed:
        if fast:
            print("  ✓ Fast checks passed — run 'pdf-check' to verify gutter margins before uploading.")
        else:
            print("  ✓ All checks passed — PDF is ready for KDP upload.")
    else:
        print("  ✗ Pre-check FAILED — resolve the issues above before uploading to KDP.")
    print(_SEP + "\n")
    return all_passed


def build_pdf(use_filter: bool = True, pdfmode: str | None = None) -> None:
    """Build the final PDF via XeLaTeX.

    If a pdfmode is given, choose an output file name that makes the
    mode explicit ("-print" suffix for print), otherwise default to the
    screen-style name.
    """

    # Every PDF that is not for print is a digital build, so "pdf" and
    # "pdf-screen" produce the same file.
    pdfmode = pdfmode or "screen"
    ensure_build_dir()
    stage_cover_image()
    
    # For KDP print builds, get the old page count before building
    old_page_count = None
    if pdfmode == "print":
        old_page_count = estimate_page_count_from_previous_build(PDF_OUT_PRINT)
    
    cmd = make_pdf_base_cmd(use_filter, pdfmode=pdfmode, include_sentinel=True)

    if pdfmode == "print":
        out_path = PDF_OUT_PRINT
    else:
        out_path = PDF_OUT_SCREEN

    cmd += ["-o", str(out_path)]
    run(cmd)
    optimize_pdf(out_path)
    update_page_count_cache(out_path, pdfmode or "screen")
    
    # For KDP print builds, run fast pre-submission checks and warn on tier changes
    if pdfmode == "print":
        check_print_pdf(out_path, fast=True)
        # Warn if the page count crossed a KDP gutter tier since the last build
        if old_page_count:
            new_count = probe_pdf_page_count(out_path)
            if new_count:
                old_tier = get_kdp_gutter_margin(old_page_count)
                new_tier = get_kdp_gutter_margin(new_count)
                if old_tier != new_tier:
                    print(f"⚠  Gutter tier changed: {old_tier}\" → {new_tier}\"")
                    print("   Rebuild with 'python3 build_book.py pdf-print' to apply the new margin.")



def build_pdf_debug(use_filter: bool = True, pdfmode: str | None = None) -> None:
    """Build only debug.tex (LaTeX) for inspection."""
    pdfmode = pdfmode or "screen"
    ensure_build_dir()
    stage_cover_image()
    cmd = make_pdf_base_cmd(use_filter, pdfmode=pdfmode, include_sentinel=True)
    cmd += ["-t", "latex", "-o", str(DEBUG_TEX)]
    run(cmd)

def build_quote_playground() -> None:
    """Compile the tiny quote fixture for rapid iteration."""

    if not QUOTE_FIXTURE.exists():
        print(f"!! Quote fixture not found at {QUOTE_FIXTURE}")
        sys.exit(1)

    ensure_build_dir()

    base_cmd = [
        "pandoc",
        str(QUOTE_FIXTURE),
        "--pdf-engine=xelatex",
    ]

    for header in (BLOCKQUOTE_STYLE, PDF_HEADER):
        if header.exists():
            base_cmd += ["--include-in-header", str(header)]

    # Emit both PDF and the intermediate LaTeX for inspection.
    run([*base_cmd, "-o", str(QUOTE_PLAYGROUND_PDF)])
    run([*base_cmd, "-t", "latex", "-o", str(QUOTE_PLAYGROUND_TEX)])


def build_article_pdf(
    input_path: Path,
    output_hint: str | None = None,
    *,
    use_filter: bool = True,
    pdfmode: str | None = "screen",
    keep_bibliography: bool = False,
) -> None:
    """Render a standalone Markdown document into PDF without book-order prep."""

    ensure_build_dir()

    resolved = input_path if input_path.is_absolute() else (ROOT / input_path).resolve()

    if not resolved.exists():
        print(f"!! Article source not found: {resolved}")
        sys.exit(1)

    article_slug, article_layout = detect_article_slug(resolved)

    hint_path: Path | None = None
    if output_hint:
        hint_path = Path(output_hint).expanduser()
        if not hint_path.is_absolute():
            hint_path = (ROOT / hint_path).resolve()

    default_dir = ARTICLE_OUTPUT_DIR

    if hint_path and hint_path.suffix.lower() == ".pdf":
        target_dir = hint_path.parent
        pdf_out = hint_path
    elif hint_path:
        target_dir = hint_path
        pdf_out = target_dir / f"{slugify_article_basename(resolved.stem)}.pdf"
    else:
        target_dir = default_dir
        pdf_out = target_dir / f"{slugify_article_basename(resolved.stem)}.pdf"

    target_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n[PDF] Building: {resolved.name}")
    verify_citations([str(resolved)])

    cmd = [
        "pandoc",
        str(resolved),
        "--standalone",
        "--top-level-division=chapter",
        "--pdf-engine=xelatex",
    ]

    append_metadata_files(cmd)
    article_title = resolved.stem.strip()
    
    # Preserve PDF metadata from metadata.yaml while suppressing visual rendering:
    # - title-meta, author-meta, subject, keywords go into PDF properties
    # - title, subtitle, author, date, abstract are cleared to suppress visual rendering
    metadata_flags = [
        "--metadata=article-build:true",
        "--metadata=frontmatter-enabled:false",
        "--metadata=backmatter-enabled:false",
        # PDF metadata is already loaded from metadata files and will be preserved
        # via title-meta, author-meta, subject, keywords (Pandoc handles this automatically)
        # Clear visual rendering fields:
        "--metadata=title:",           # Clear visual title
        "--metadata=subtitle:",        # Clear visual subtitle
        "--metadata=author:",          # Clear visual author list
        "--metadata=date:",            # Clear visual date
        "--metadata=abstract:",        # Clear visual abstract block
    ]
    if not keep_bibliography:
        metadata_flags.append("--metadata=suppress-bibliography:true")
    if article_slug:
        metadata_flags.append(f"--metadata=article-slug:{article_slug}")
    if article_title:
        safe_title = article_title.replace('"', '\\"')
        metadata_flags.append(f'--metadata=pdftitle:"{safe_title}"')
    cmd += metadata_flags
    cmd += ["--variable=titlepage:false", "--variable=book:false"]

    if pdfmode:
        cmd += [f"--variable=pdfmode:{pdfmode}"]

    for header in (BLOCKQUOTE_STYLE, PDF_HEADER):
        if header.exists():
            cmd += ["--include-in-header", str(header)]

    append_profile_filter(cmd)
    append_catalog_collections_filter(cmd)

    append_semantic_filters(cmd, enabled=use_filter)
    
    # Add --citeproc AFTER Lua filters so included citations are processed
    enable_citations(cmd)

    run([*cmd, "-o", str(pdf_out)])
    optimize_pdf(pdf_out)


def build_article_markdown(
    input_path: Path,
    output_hint: str | None = None,
) -> None:
    """Render a standalone Markdown article into a fully expanded Markdown file."""

    ensure_build_dir()

    resolved = input_path if input_path.is_absolute() else (ROOT / input_path).resolve()

    if not resolved.exists():
        print(f"!! Article source not found: {resolved}")
        sys.exit(1)

    hint_path: Path | None = None
    if output_hint:
        hint_path = Path(output_hint).expanduser()
        if not hint_path.is_absolute():
            hint_path = (ROOT / hint_path).resolve()

    if hint_path and hint_path.suffix.lower() in {".md", ".markdown"}:
        md_out = hint_path
    elif hint_path:
        md_out = hint_path / f"{resolved.stem}-ghost.md"
    else:
        md_out = flat_article_markdown_output_path(resolved)

    md_out.parent.mkdir(parents=True, exist_ok=True)

    print(f"\n[MD] Building: {resolved.name}")
    verify_citations([str(resolved)])

    exporter = GhostExporter(ROOT)
    exporter.export(resolved, md_out)


def build_all_articles(use_filter: bool = True) -> None:
    sources = list_flat_article_sources()

    if not sources:
        print(f"-- No single-source articles found in {ARTICLES_DIR}")
        return

    ensure_build_dir()
    ARTICLE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    GHOST_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    built = skipped = 0

    exporter = GhostExporter(ROOT)

    for source in sources:
        output_path = flat_article_output_path(source)

        needs_build = True
        if output_path.exists():
            try:
                needs_build = output_path.stat().st_mtime < source.stat().st_mtime
            except OSError:
                needs_build = True

        if not needs_build:
            print(f"-- Skipping {source.name} (up to date)")
            skipped += 1
            continue

        output_path.parent.mkdir(parents=True, exist_ok=True)
        build_article_pdf(source, output_hint=str(output_path), use_filter=use_filter)

        rel_parent = source.relative_to(ARTICLES_DIR).parent
        ghost_path = GHOST_OUTPUT_DIR / rel_parent / f"{source.stem}-ghost.md"
        ghost_path.parent.mkdir(parents=True, exist_ok=True)
        ghost_md = exporter._process_file(source)
        ghost_path.write_text(ghost_md, encoding="utf-8")
        print(f"   [Ghost] ✓ {ghost_path.name}")

        built += 1

    print(f"\n== Articles build complete ({built} built, {skipped} skipped) ==")


def build_all_articles_markdown() -> None:
    sources = list_flat_article_sources()

    if not sources:
        print(f"-- No single-source articles found in {ARTICLES_DIR}")
        return

    ensure_build_dir()
    GHOST_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    built = skipped = 0
    exporter = GhostExporter(ROOT)

    for source in sources:
        output_path = flat_article_markdown_output_path(source)

        needs_build = True
        if output_path.exists():
            try:
                needs_build = output_path.stat().st_mtime < source.stat().st_mtime
            except OSError:
                needs_build = True

        if not needs_build:
            print(f"-- Skipping {source.name} (up to date)")
            skipped += 1
            continue

        output_path.parent.mkdir(parents=True, exist_ok=True)
        print(f"\n[MD] Building: {source.name}")
        verify_citations([str(source)])
        exporter.export(source, output_path)
        built += 1

    print(f"\n== Markdown article build complete ({built} built, {skipped} skipped) ==")


def build_single_markdown(
    input_path: Path,
    *,
    use_filter: bool = True,
    pdfmode: str | None = "screen",
    preprocess: bool = True,
    output_dir: Path | None = None,
) -> None:
    """Build one Markdown file into PDF and LaTeX for targeted debugging."""

    if preprocess:
        ensure_build_dir()
        run_tag_by_dir()
        run_generate_toc()
        run_generate_order_snapshot()
        ensure_metadata_json()
    else:
        ensure_build_dir()

    resolved = input_path if input_path.is_absolute() else (ROOT / input_path).resolve()

    if not resolved.exists():
        print(f"!! Chapter source not found: {resolved}")
        sys.exit(1)

    target_dir = output_dir or CHAPTER_OUTPUT_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    slug = resolved.stem.replace(" ", "-")
    pdf_out = target_dir / f"{slug}.pdf"
    tex_out = target_dir / f"{slug}.tex"

    print(f"\n== Building standalone chapter: {resolved}")
    verify_citations([str(resolved)])

    base_cmd = [
        "pandoc",
        str(resolved),
        "--top-level-division=chapter",
        "--pdf-engine=xelatex",
    ]

    append_metadata_files(base_cmd)

    if pdfmode:
        base_cmd += [f"--variable=pdfmode:{pdfmode}"]

    for header in (BLOCKQUOTE_STYLE, PDF_HEADER):
        if header.exists():
            base_cmd += ["--include-in-header", str(header)]

    append_catalog_collections_filter(base_cmd)

    append_semantic_filters(base_cmd, enabled=use_filter)
    
    # Add --citeproc AFTER Lua filters so included citations are processed
    enable_citations(base_cmd)

    run([*base_cmd, "-o", str(pdf_out)])
    optimize_pdf(pdf_out)
    run([*base_cmd, "-t", "latex", "-o", str(tex_out)])


def build_all_chapters(use_filter: bool = True, pdfmode: str | None = "screen") -> None:
    """Iterate through book-order.txt and build each entry separately."""

    ensure_build_dir()
    run_tag_by_dir()
    run_generate_toc()
    run_generate_order_snapshot()
    ensure_metadata_json()

    inputs = read_book_order()
    total = len(inputs)
    if total == 0:
        return

    CHAPTER_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"\n== Building {total} chapters individually ==")
    for idx, chapter_path in enumerate(inputs, start=1):
        print(f"\n-- [{idx}/{total}] {chapter_path}")
        build_single_markdown(
            Path(chapter_path),
            use_filter=use_filter,
            pdfmode=pdfmode,
            preprocess=False,
            output_dir=CHAPTER_OUTPUT_DIR,
        )


def _extract_profile_arg(args: list[str]) -> tuple[str | None, list[str]]:
    profile_name: str | None = None
    filtered: list[str] = []
    skip_next = False

    for idx, arg in enumerate(args):
        if skip_next:
            skip_next = False
            continue

        if arg == "--profile":
            if idx + 1 >= len(args):
                print("!! --profile requires a value")
                sys.exit(1)
            profile_name = args[idx + 1]
            skip_next = True
            continue

        if arg.startswith("--profile="):
            profile_name = arg.split("=", 1)[1]
            continue

        filtered.append(arg)

    return profile_name, filtered


def determine_build_stage(target: str) -> str:
    """Map the selected build target to a semantic stage label."""

    target = (target or "").strip().lower()
    if target.startswith("draft-"):
        return "draft"
    return "final"


def main(argv: list[str] | None = None) -> None:
    raw_args = sys.argv[1:] if argv is None else argv
    cli_profile, args = _extract_profile_arg(raw_args)

    env_profile = os.environ.get("BUILD_PROFILE", "").strip() or None
    requested_profile = cli_profile or env_profile

    # These read the project without building it, so no profile is applied.
    command = args[0].lower() if args else ""
    if command == "check-citations":
        sys.exit(0 if check_citations(cli_profile, as_json="--json" in args[1:]) else 1)
    if command == "check-commit":
        sys.exit(0 if commit_check.check(ROOT, bibliography_file_keys) else 1)
    if command == "install-hook":
        sys.exit(0 if commit_check.install_hook(ROOT) else 1)
    if command == "check-zotero":
        sys.exit(0 if zotero_check.check(ROOT, CONFIG, required=True) else 1)

    profile = load_build_profile(requested_profile)

    print(f"\n== iasp-build {__version__} ==")
    print(f"\n== Using build profile: {profile.name} ==")
    report_inheritance(profile)

    if not args:
        target = "all"
        extra: list[str] = []
    else:
        target = args[0].lower()
        extra = args[1:]

    # pdf-check is read-only: bypass the build pipeline entirely
    if target == "pdf-check":
        apply_profile(profile)
        pdf_arg = ROOT / extra[0] if extra else None
        passed = check_print_pdf(pdf_arg)
        sys.exit(0 if passed else 1)

    build_stage = determine_build_stage(target)
    action = None

    if target == "epub":
        action = lambda: build_epub(use_filter=True)
    elif target == "pdf":
        action = lambda: build_pdf(use_filter=True)
    elif target == "docx":
        action = lambda: build_docx(use_filter=True)
    elif target == "rtf":
        action = lambda: build_rtf(use_filter=True)
    elif target == "all":
        def action() -> None:
            build_epub(use_filter=True)
            build_pdf(use_filter=True)
    elif target == "draft-epub":
        action = lambda: build_epub(use_filter=True)
    elif target == "draft-pdf":
        action = lambda: build_pdf(use_filter=True)
    elif target == "draft-all":
        def action() -> None:
            build_epub(use_filter=True)
            build_pdf(use_filter=True)
    elif target == "pdf-debug":
        action = lambda: build_pdf_debug(use_filter=True)
    elif target == "pdf-screen":
        action = lambda: build_pdf(use_filter=True, pdfmode="screen")
    elif target == "pdf-print":
        action = lambda: build_pdf(use_filter=True, pdfmode="print")
    elif target == "pdf-debug-screen":
        action = lambda: build_pdf_debug(use_filter=True, pdfmode="screen")
    elif target == "pdf-debug-print":
        action = lambda: build_pdf_debug(use_filter=True, pdfmode="print")
    elif target == "quote-playground":
        action = build_quote_playground
    elif target == "chapter":
        if not extra:
            print("The 'chapter' target requires a file path.")
            sys.exit(1)
        chapter_path = Path(extra[0])
        action = lambda: build_single_markdown(chapter_path, use_filter=True)
    elif target == "article":
        if not extra:
            print("The 'article' target requires a Markdown path or slug.")
            sys.exit(1)
        article_path = find_article_source(extra[0])
        output_hint: str | None = None
        keep_bibliography = False
        remaining = extra[1:]
        for token in remaining:
            if token == "--with-bibliography":
                keep_bibliography = True
                continue
            if token == "--no-bibliography":
                keep_bibliography = False
                continue
            if token.startswith("--"):
                print(f"Unknown article option: {token}")
                sys.exit(1)
            if output_hint is None:
                output_hint = token
            else:
                print("Too many positional arguments for 'article'.")
                sys.exit(1)
        action = lambda: build_article_pdf(
            article_path,
            output_hint,
            use_filter=True,
            keep_bibliography=keep_bibliography,
        )
    elif target == "article-md":
        if not extra:
            print("The 'article-md' target requires a Markdown path or slug.")
            sys.exit(1)
        article_path = find_article_source(extra[0])
        output_hint = extra[1] if len(extra) > 1 else None
        if len(extra) > 2:
            print("Too many positional arguments for 'article-md'.")
            sys.exit(1)
        action = lambda: build_article_markdown(article_path, output_hint)
    elif target == "articles":
        action = lambda: build_all_articles(use_filter=True)
    elif target == "articles-md":
        action = build_all_articles_markdown
    elif target == "pdf-chapters":
        action = lambda: build_all_chapters(use_filter=True, pdfmode="screen")
    elif target == "draft-pdf-chapters":
        action = lambda: build_all_chapters(use_filter=True, pdfmode="screen")
    elif target == "kdp-cover":
        # Generate KDP print cover from configuration
        script_path = TOOLING_ROOT / "scripts" / "generate_kdp_cover.py"
        action = lambda: run([sys.executable, str(script_path)])
    else:
        print(f"Unknown target: {target}")
        print(
            "Valid targets: epub, pdf, all, draft-epub, draft-pdf, draft-all, "
            "pdf-screen, pdf-print, pdf-check [path], "
            "pdf-debug, pdf-debug-screen, pdf-debug-print, "
            "docx, rtf, pdf-chapters, draft-pdf-chapters, chapter <path>, "
            "article <path> [output], articles, quote-playground, kdp-cover, "
            "check-citations, check-commit, check-zotero, install-hook"
        )
        sys.exit(1)

    # Before anything generates files or runs the project's own scripts.
    warnings: list[str] = []
    if not zotero_check.check(ROOT, CONFIG, warnings=warnings):
        sys.exit(1)
    apply_profile(profile)
    maybe_sync_vscode_tasks()
    apply_layout_overrides_from_config()
    run_pre_build_hooks()
    update_build_metadata(build_stage)
    try:
        action()
    finally:
        # Said once already, but by now a long way up.
        for text in warnings:
            print(f"\n-- Warning: {text}")


if __name__ == "__main__":
    main()
