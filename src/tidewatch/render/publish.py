"""Publish a validated static build without replacing the Docker bind-mount inode.

Install assets first, atomically replace individual pages, then remove stale pages.
Keep content-addressed assets so already-loaded HTML can still fetch its resources.
This is per-file atomicity, not a transactional whole-site snapshot.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path


def count_pages(d: Path) -> int:
    return len(list(d.rglob("*.html"))) if d.exists() else 0


def _replace_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".publish-", dir=dst.parent)
    os.close(fd)
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        Path(tmp).unlink(missing_ok=True)


def publish(out_new: Path, out_final: Path, *, min_pages: int = 6) -> tuple[bool, str]:
    out_new, out_final = Path(out_new), Path(out_final)
    if not out_new.exists():
        return False, f"build dir missing: {out_new}"
    n = count_pages(out_new)
    if n < min_pages:
        return False, f"page count {n} < {min_pages}, refused"
    out_final.mkdir(parents=True, exist_ok=True)
    files = {p.relative_to(out_new) for p in out_new.rglob("*") if p.is_file()}
    for rel in sorted(files, key=lambda p: (p.parts[0] != "assets", str(p))):
        _replace_file(out_new / rel, out_final / rel)
    for p in list(out_final.rglob("*")):
        if not p.is_file() or p.relative_to(out_final) in files:
            continue
        rel = p.relative_to(out_final)
        if rel.parts[0] in ("reports", "regulatory"):
            continue
        if rel.parent == Path("radar") and (rel.name == "live.json" or rel.name.startswith(".live.json")):
            continue
        if rel.parts[:2] in (("radar", "history"), ("radar", "watch")):
            continue
        if rel.parts[0] == "assets" and re.search(r"\.[0-9a-f]{16}\.(css|js)$", p.name):
            continue
        p.unlink()
    shutil.rmtree(out_new)
    return True, f"published {n} pages"
