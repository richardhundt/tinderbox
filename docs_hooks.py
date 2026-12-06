"""MkDocs hooks for Tinderbox documentation.

1. Includes root-level ``PRINCIPLES.md`` as ``principles.md`` without duplicating it.
2. Rewrites relative markdown links targeting files outside ``docs/`` (such as
   ``src/``, ``tests/``, ``examples/``, ``apps/``, and ``LICENSE``) into live
   GitHub blob/tree links so both local repository browsing and published Pages
   resolve every link cleanly.
"""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Any

from mkdocs.structure.files import File, Files

REPO_BLOB = "https://github.com/richardhundt/tinderbox/blob/main/"
REPO_TREE = "https://github.com/richardhundt/tinderbox/tree/main/"
ROOT = Path(__file__).resolve().parent

_INLINE_LINK = re.compile(r"(!?\[[^\]]*\]\()([^)\s]+)([^)]*\))")
_REF_LINK = re.compile(r"^(\[[^\]]+\]:\s*)(\S+)(.*)$", re.MULTILINE)


def on_files(files: Files, config: dict[str, Any]) -> Files:
    """Expose root PRINCIPLES.md as a docs page."""
    principles = ROOT / "PRINCIPLES.md"
    if principles.exists():
        files.append(
            File(
                path="principles.md",
                src_dir=str(ROOT),
                dest_dir=config["site_dir"],
                use_directory_urls=config["use_directory_urls"],
            )
        )
        f = files.get_file_from_path("principles.md")
        if f is not None:
            f.abs_src_path = str(principles)
            f.src_uri = "principles.md"
    return files


def _rewrite_target(target: str, page_src_uri: str) -> str:
    stripped = target.strip("<>")
    if stripped.startswith(("http://", "https://", "mailto:", "#")):
        return target

    path_part, sep, frag = stripped.partition("#")
    if not path_part:
        return target

    if page_src_uri == "principles.md":
        base_dir = Path("")
    else:
        base_dir = Path("docs") / Path(page_src_uri).parent

    norm = posixpath.normpath(posixpath.join(base_dir.as_posix(), path_part))
    if norm.startswith(".."):
        return target

    if norm == "PRINCIPLES.md":
        if page_src_uri == "principles.md":
            return f"#{frag}" if frag else "principles.md"
        depth = len(Path(page_src_uri).parent.parts)
        rel = posixpath.join(*([".."] * depth), "principles.md") if depth else "principles.md"
        return f"{rel}#{frag}" if frag else rel

    if norm == "docs" or norm.startswith("docs/"):
        if page_src_uri == "principles.md":
            rel = norm.removeprefix("docs/")
            return f"{rel}#{frag}" if frag else rel
        return target

    disk_path = ROOT / norm
    if disk_path.exists():
        base = REPO_TREE if disk_path.is_dir() else REPO_BLOB
        return f"{base}{norm}{sep}{frag}"

    return target


def on_page_markdown(markdown: str, page: Any, config: dict[str, Any], files: Files) -> str:
    src_uri = page.file.src_uri

    def repl(m: re.Match[str]) -> str:
        return f"{m.group(1)}{_rewrite_target(m.group(2), src_uri)}{m.group(3)}"

    markdown = _INLINE_LINK.sub(repl, markdown)
    markdown = _REF_LINK.sub(repl, markdown)
    return markdown
