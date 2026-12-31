"""Find the file or folder that an ``.include`` directive names."""

from __future__ import annotations

from pathlib import Path


def _real_path(path: Path) -> Path | None:
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):  # missing, a loop of links, or not a valid path
        return None


def is_allowed(path: Path, root: Path, source_dir: Path) -> bool:
    """Whether ``path`` is under ``root`` or ``source_dir``, and not hidden there, once links and ``..`` are resolved."""

    real = _real_path(path)
    for folder in (_real_path(root), _real_path(source_dir)):
        if real is not None and folder is not None and real.is_relative_to(folder):
            if not any(part.startswith(".") for part in real.relative_to(folder).parts):
                return True
    return False


def resolve_include(target: str, root: Path, source_dir: Path, current_dir: Path | None = None) -> Path | None:
    """The real path of ``target``, looked up from ``root`` and then from ``current_dir``.

    ``source_dir`` is the folder of the document being built, and ``current_dir`` the folder of the
    file with the directive (the same, unless that is an included file). None when the target is
    missing, hidden, or outside ``root`` and ``source_dir``; lua/iasp/paths.lua has the same rule.
    """

    for base in (root, current_dir or source_dir):
        if is_allowed(base / target, root, source_dir):
            return _real_path(base / target)
    return None
