from __future__ import annotations

import os
import hashlib
import json
from datetime import datetime, timezone
import re
import sqlite3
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


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def owned(rel):
    name = rel.as_posix().removeprefix("en/")
    return (
        name in ("index.html", ".nojekyll", "404.html")
        or bool(re.fullmatch(r"assets/[\w.-]+\.(?:css|js)", name))
        or bool(
            re.fullmatch(r"(?:people|stocks|sectors)(?:/[\w.-]+)*/index\.html", name)
        )
        or name
        in {
            f"{root}/index.html"
            for root in ("research", "workbench", "follow", "taoguba", "radar")
        }
    )


def plan(stage: Path, live: Path):
    if stage.resolve().is_relative_to(live.resolve()) or live.resolve().is_relative_to(
        stage.resolve()
    ):
        raise ValueError("overlapping directories")
    files, writes, blocked = {}, [], []
    for src in sorted(stage.rglob("*")):
        rel = src.relative_to(stage)
        dst = live / rel
        if (
            src.is_symlink()
            or dst.is_symlink()
            or not dst.resolve().is_relative_to(live.resolve())
        ):
            raise ValueError(f"unsafe path {rel}")
        if not src.is_file():
            continue
        key = rel.as_posix()
        if not owned(rel) or "sync-conflict" in key:
            blocked.append(key)
            continue
        if src.suffix == ".html":
            for asset in re.findall(
                r'(?:href|src)="[^"]*?/assets/([\w.-]+\.(?:js|css))"',
                src.read_text("utf8"),
            ):
                if (
                    not (stage / "assets" / asset).is_file()
                    and not (live / "assets" / asset).is_file()
                ):
                    raise ValueError(f"missing resource {asset}")
        files[key] = digest(src)
        if not dst.is_file() or digest(dst) != files[key]:
            writes.append(key)
    retained = sorted(
        p.relative_to(live).as_posix()
        for p in live.rglob("*")
        if p.is_file() and p.relative_to(live).as_posix() not in files
    )
    return dict(
        files=files,
        writes=writes,
        blocked=blocked,
        retained=retained,
        bytes=sum((stage / key).stat().st_size for key in writes),
    )


def _publish(out_new: Path, out_final: Path, *, min_pages: int = 6) -> tuple[bool, str]:
    stage, live = Path(out_new), Path(out_final)
    n = count_pages(stage)
    if n < min_pages or not stage.is_dir() or (not n and min_pages != 0):
        return False, f"page count {n} < {min_pages}, refused"
    try:
        report = plan(stage, live)
        if report["blocked"]:
            return False, f"unowned paths {report['blocked'][:3]}"
        if not report["writes"]:
            return True, f"published {n} pages, unchanged"
        run = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        history = live.parent / (".releases-" + live.name) / run
        history.mkdir(parents=True, mode=0o700)
        order = sorted(
            report["writes"],
            key=lambda k: (not k.startswith("assets/"), -k.count("/"), k),
        )
        for key in order:
            if (live / key).is_file():
                _replace_file(live / key, history / "before" / key)
        (history / "manifest.json").write_text(
            json.dumps(report, sort_keys=True), encoding="utf8"
        )
        try:
            for key in order:
                _replace_file(stage / key, live / key)
                if digest(live / key) != report["files"][key]:
                    raise ValueError(f"changed during publish: {key}")
        except Exception:
            for key in reversed(order):
                if (history / "before" / key).is_file():
                    _replace_file(history / "before" / key, live / key)
            raise
        return True, f"published {n} pages, wrote {len(order)}, revision {run}"
    except (OSError, ValueError) as exc:
        return False, str(exc)


def publish(out_new: Path, out_final: Path, *, min_pages: int = 6) -> tuple[bool, str]:
    live = Path(out_final)
    live.parent.mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(
        live.parent / (".publish-" + live.name + ".sqlite"), timeout=10
    )
    try:
        lock.execute("BEGIN IMMEDIATE")
        return _publish(out_new, live, min_pages=min_pages)
    finally:
        lock.close()


def rollback(live: Path, revision: str):
    if not re.fullmatch(r"[0-9]{8}T[0-9]{12}", revision):
        raise ValueError("invalid revision")
    history = live.parent / (".releases-" + live.name) / revision
    report = json.loads((history / "manifest.json").read_bytes())
    previous = history / "before"
    # Reuse normal safety checks and retain newly introduced paths for review.
    restore = plan(previous, live)
    if restore["blocked"] or not restore["files"]:
        raise ValueError("no safe previous version")
    for key in restore["files"]:
        if digest(live / key) != report["files"][key]:
            raise ValueError("newer page present: " + key)
    return publish(previous, live, min_pages=0)
