"""Stop a commit that adds citations its bibliography does not define.

The text and the bibliography are often edited together but committed apart,
and the build only sees the files on disk, where both are present. This check
reads what is being committed instead: git's index, not the working files. It
also checks the commit before it, and reports only what the new one adds, so
an older problem elsewhere in the manuscript never blocks a commit.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from ..paths import TOOLING_ROOT, project_environment

# What the citation check reads: text, order files, profiles, metadata, bibliographies.
SUFFIXES = {".bib", ".json", ".markdown", ".md", ".txt", ".yaml", ".yml"}
NAMES = {".order"}
HOOK_BEGIN = "# >>> iasp-build commit check >>>"
HOOK_END = "# <<< iasp-build commit check <<<"


class GitError(RuntimeError):
    pass


def _git(cwd: Path, *args: str, index: Path | None = None, stdin: str | None = None) -> str:
    # Git sets these for a hook, relative to the folder it runs the hook in.
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX"}}
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    try:
        result = subprocess.run(["git", *args], cwd=cwd, env=env, input=stdin, capture_output=True, encoding="utf-8")
    except OSError as exc:
        raise GitError(f"git could not be run: {exc}") from exc
    if result.returncode:
        raise GitError(result.stderr.strip() or f"git {args[0]} failed")
    return result.stdout


def _relevant(path: str) -> bool:
    return Path(path).suffix.lower() in SUFFIXES or Path(path).name in NAMES


def _missing_in(index: Path, top: Path, project: Path, folder: Path) -> list[dict[str, Any]]:
    """Missing citations in the files that ``index`` holds, written out to ``folder``."""

    listed = _git(top, "ls-files", "-z", "--", project.as_posix(), index=index)
    files = [name for name in listed.split("\0") if name and _relevant(name)]
    root = folder / project
    root.mkdir(parents=True)
    _git(top, "checkout-index", "-z", "--stdin", f"--prefix={folder.as_posix()}/", index=index, stdin="\0".join(files))

    env = project_environment(root)
    env.pop("IASP_CONFIG_PATH", None)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(TOOLING_ROOT.parent), env.get("PYTHONPATH")]))
    result = subprocess.run(
        [sys.executable, "-m", "iasp_tooling.cli", "--project-root", str(root), "check-citations", "--json"],
        cwd=root, env=env, capture_output=True, encoding="utf-8",
    )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        raise GitError(f"the citation check failed:\n{result.stdout}{result.stderr}") from None


def _places(missing: Iterable[dict[str, Any]]) -> dict[tuple[str | None, str], set[str]]:
    """The files that cite each missing key, by profile: each has its own bibliography."""

    places: dict[tuple[str | None, str], set[str]] = {}
    for item in missing:
        places.setdefault((item["profile"], item["key"]), set()).add(item["path"])
    return places


def added(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The results in ``after`` that are new, not counting files that only moved."""

    old, new = _places(before), _places(after)

    def is_new(item: dict[str, Any]) -> bool:
        cited = item["profile"], item["key"]
        return item["path"] not in old.get(cited, ()) and len(new[cited]) > len(old.get(cited, ()))

    return [item for item in after if is_new(item)]


def describe(missing: Iterable[dict[str, Any]]) -> list[str]:
    """One line for each citation, however many profiles include it."""

    def reason(item: dict[str, Any]) -> str:
        if item["bibliography"]:
            return f"not in {', '.join(item['bibliography'])}"
        return f"profile '{item['profile']}' has no bibliography file"

    return list(dict.fromkeys(f"{item['key']}: {item['path']}:{item['line']} ({reason(item)})" for item in missing))


def check(root: Path, read_keys: Callable[[Path], set[str]]) -> bool:
    """Whether the commit being made is free of new missing citations."""

    try:
        top = Path(_git(root, "rev-parse", "--show-toplevel").strip()).resolve()
        project = root.resolve().relative_to(top)
        index = Path(os.environ.get("GIT_INDEX_FILE") or _git(root, "rev-parse", "--git-path", "index").strip())
        index = (Path.cwd() if os.environ.get("GIT_INDEX_FILE") else root) / index
        try:
            _git(top, "rev-parse", "--verify", "--quiet", "HEAD")
            has_head = True
        except GitError:
            has_head = False  # The first commit.

        if has_head:
            staged = _git(top, "diff", "--cached", "--name-only", "-z", "--no-renames", "--", project.as_posix(), index=index)
            if not any(_relevant(name) for name in staged.split("\0") if name):
                return True

        with tempfile.TemporaryDirectory(prefix="iasp-commit-") as temp:
            folder = Path(temp).resolve()
            after = _missing_in(index, top, project, folder / "after")
            before: list[dict[str, Any]] = []
            if after and has_head:
                _git(top, "read-tree", "HEAD", index=folder / "index")
                before = _missing_in(folder / "index", top, project, folder / "before")

        ignored = _ignored(root, {name for item in after for name in item["bibliography"]})
    except (GitError, ValueError) as exc:
        print(f"!! The commit's citations could not be checked: {exc}")
        print("   To commit without the check: git commit --no-verify")
        return False

    if ignored:
        print(f"-- Citations that use {', '.join(sorted(ignored))} were not checked: git ignores the file.")
        after = [item for item in after if not ignored & set(item["bibliography"])]

    new = added(before, after)
    if not new:
        return True

    print("!! This commit cites sources that its bibliography does not have:")
    for text in describe(new):
        print(f"   - {text}")

    # The usual cause: the entries exist, but the file was left out of the commit.
    wanted = {item["key"] for item in new}
    on_disk = {name: wanted & read_keys(root / name) for item in new for name in item["bibliography"]}
    left_out = [name for name, keys in on_disk.items() if keys]
    if left_out:
        found = "them" if set().union(*on_disk.values()) == wanted else "some of them"
        print(f"\nThe copy of {', '.join(left_out)} on disk has {found}. Add it to this commit.")
    else:
        print("\nAdd the sources to the bibliography, or fix the keys.")
    print("To commit anyway: git commit --no-verify")
    return False


def _ignored(root: Path, names: set[str]) -> set[str]:
    """The files that git ignores, so no commit could contain them."""

    result = set()
    for name in names:
        try:
            _git(root, "check-ignore", "--quiet", "--", name)
            result.add(name)
        except GitError:
            pass
    return result


def install_hook(root: Path) -> bool:
    """Make git run the check before each commit in this copy of the repository."""

    try:
        top = Path(_git(root, "rev-parse", "--show-toplevel").strip()).resolve()
        project = root.resolve().relative_to(top).as_posix()
        folder = root / _git(root, "rev-parse", "--git-path", "hooks").strip()
    except (GitError, ValueError) as exc:
        print(f"!! The hook could not be installed: {exc}")
        return False

    python = shlex.quote(Path(sys.executable).as_posix())
    where = '"$top"' if project == "." else f'"$top"/{shlex.quote(project)}'
    block = f"""{HOOK_BEGIN}
# Stops a commit that cites sources its bibliography does not have.
# To turn it off, delete this block. To skip it once: git commit --no-verify
# "iasp-build install-hook" replaces this block and leaves the rest alone.
if top=$(git rev-parse --show-toplevel) && {python} -c 'import iasp_tooling' 2>/dev/null; then
  {python} -m iasp_tooling.cli --project-root {where} check-commit || exit 1
else
  echo "-- iasp-build is not installed where this hook expects it, so citations were not checked." >&2
  echo "   Run 'iasp-build install-hook' again to fix this." >&2
fi
{HOOK_END}
"""
    hook = folder / "pre-commit"
    try:
        current = hook.read_text(encoding="utf-8") if hook.exists() else "#!/bin/sh\n" + block
        start, end = current.find(HOOK_BEGIN), current.find(HOOK_END)
        if not 0 <= start < end:
            print(f"!! {hook} already exists, so it was left alone. To add the check, put this in it:\n\n{block}")
            return False
        updated = current[:start] + block.rstrip("\n") + current[end + len(HOOK_END):]
        folder.mkdir(parents=True, exist_ok=True)
        if not hook.exists() or updated != current:
            hook.write_text(updated, encoding="utf-8", newline="\n")
            hook.chmod(0o755)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"!! The hook could not be installed: {exc}")
        return False
    print(f"-- Commits in this copy of the repository are now checked for missing citations ({hook}).")
    return True
