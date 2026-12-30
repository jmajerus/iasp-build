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


def _report_on(index: Path, top: Path, project: Path, folder: Path) -> dict[str, Any]:
    """check-citations' report on the files that ``index`` holds, written out to ``folder``."""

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
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise GitError(f"the citation check failed:\n{result.stdout}{result.stderr}") from None

    # Only some of the files were written out, so ask the index which ones it really
    # lacks. An entry can also be a submodule or a link, with the file somewhere in it.
    entries = {name for name in listed.split("\0") if name}
    folders = {parent.as_posix() for name in entries for parent in Path(name).parents}

    def committed(name: str) -> bool:
        path = project / name
        return path.as_posix() in folders or any(item.as_posix() in entries for item in (path, *path.parents))

    # Nothing is known here about files outside the project, which have an absolute path.
    report["absent"] = [name for name in report["absent"] if not Path(name).is_absolute() and not committed(name)]
    return report


def added(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The results in ``after`` that are new.

    A citation that moved to another file is not: its line is the same, and the
    file it was in no longer cites that key. Profiles are compared one by one,
    since each has its own bibliography.
    """

    def place(item: dict[str, Any]) -> tuple[str | None, str, str]:
        return item["profile"], item["key"], item["path"]

    old, new = {place(item) for item in before}, {place(item) for item in after}
    gone = [(item["profile"], item["key"], item["text"]) for item in before if place(item) not in new]
    result = []
    for item in after:
        moved = item["profile"], item["key"], item["text"]
        if place(item) in old:
            continue
        if moved in gone:
            gone.remove(moved)
        else:
            result.append(item)
    return result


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
            report = _report_on(index, top, project, folder / "after")
            after, broken = report["missing"], report["broken"]
            before: list[dict[str, Any]] = []
            newly_broken: list[str] = []
            absent = report["absent"]
            if (after or broken or absent) and has_head:
                _git(top, "read-tree", "HEAD", index=folder / "index")
                old = _report_on(folder / "index", top, project, folder / "before")
                before = old["missing"]
                newly_broken = [name for name in broken if name not in old["broken"]]
                absent = [name for name in absent if name not in old["absent"]]

        unavailable = _ignored(root, absent)
        absent = [name for name in absent if name not in unavailable]
        left_out = [name for name in absent if (root / name).exists()]
        ignored = _ignored(root, {name for item in after for name in item["bibliography"]})
    except (GitError, ValueError) as exc:
        print(f"!! The commit's citations could not be checked: {exc}")
        print("   To commit without the check: git commit --no-verify")
        return False

    for text in [*report["skipped"], *(text for name, text in broken.items() if name not in newly_broken)]:
        print(f"-- Citations: {text}")
    for name in absent:
        if name not in left_out:
            print(f"-- Citations: {name} was not checked: there is no such file")
    if left_out:
        print("!! This commit uses files that are not in it, so their citations can't be checked:")
        for name in left_out:
            print(f"   - {name}")
        print("\nAdd them to this commit.")
    if newly_broken:
        print("!! With this commit, some citations can no longer be checked:")
        for name in newly_broken:
            print(f"   - {broken[name]}")
        print("\nFix the file, or add it to this commit if it was left out.")
    if ignored:
        print(f"-- Citations that use {', '.join(sorted(ignored))} were not checked: git ignores the file.")
        after = [item for item in after if not ignored & set(item["bibliography"])]

    new = added(before, after)
    if not new:
        if newly_broken or left_out:
            print("To commit anyway: git commit --no-verify")
        return not (newly_broken or left_out)

    print("!! This commit cites sources that its bibliography does not have:")
    for text in describe(new):
        print(f"   - {text}")

    # The usual cause: the entries exist, but the file was left out of the commit.
    wanted = {item["key"] for item in new}
    on_disk = {name: wanted & read_keys(root / name) for item in new for name in item["bibliography"]}
    unstaged = [name for name, keys in on_disk.items() if keys]
    if unstaged:
        found = "them" if set().union(*on_disk.values()) == wanted else "some of them"
        print(f"\nThe copy of {', '.join(unstaged)} on disk has {found}. Add it to this commit.")
    else:
        print("\nAdd the sources to the bibliography, or fix the keys.")
    print("To commit anyway: git commit --no-verify")
    return False


def _ignored(root: Path, names: Iterable[str]) -> set[str]:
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
