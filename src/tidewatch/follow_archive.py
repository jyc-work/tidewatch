"""Import reviewed records and render the private following archive."""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import partial
from html import escape
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile

from jinja2 import Environment, PackageLoader, select_autoescape

from .render.site_chrome import SUBNAV, atomic_text, hub, link

SOURCE = "fulibiji"
SCHEMA = """
CREATE TABLE IF NOT EXISTS revisions (
    kind TEXT NOT NULL, source_key TEXT NOT NULL, digest TEXT NOT NULL,
    observed_at TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (kind, source_key, digest)
);
CREATE TABLE IF NOT EXISTS current_records (
    kind TEXT NOT NULL, source_key TEXT NOT NULL, digest TEXT NOT NULL,
    first_seen_at TEXT NOT NULL, observed_at TEXT NOT NULL,
    PRIMARY KEY (kind, source_key),
    FOREIGN KEY (kind, source_key, digest) REFERENCES revisions
);
"""
FIELDS = {
    "authors": ("id", "name", "roster_name"),
    "notes": ("id", "author_id", "published_at", "trade_date", "contest_id", "title", "body",
              "daily_return", "net_assets", "position", "cash_flow", "screenshot", "screenshot_original", "screenshots_extra", "source_reference"),
    "calendar": ("author_id", "contest_id", "contest_name", "trade_date", "daily_return", "note_id",
                 "source_note_id", "source_reference"),
    "results": ("author_id", "contest_id", "contest_name", "trade_date", "rank", "group_count", "group_type",
                "total_return", "total_profit", "net_assets", "source_reference"),
    "post_pages": ("author_id", "page", "total_pages", "total_posts", "source_reference"),
    "coverage": ("author_id", "trade_date", "status"),
}


def _time(value: str) -> str:
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Timestamps require a time zone")
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _required(record: dict, *names: str) -> None:
    for name in names:
        if not isinstance(record.get(name), str) or not record[name].strip():
            raise ValueError(f"Missing or invalid {name}")


def _validate_screenshot(uri: str) -> bytes:
    signature = {"data:image/png;base64": b"\x89PNG\r\n\x1a\n", "data:image/jpeg;base64": b"\xff\xd8\xff"}
    mime, _, encoded = uri.partition(",")
    if mime not in signature or len(encoded) > 7_000_000:
        raise ValueError("Expected an embedded PNG or JPEG screenshot under 5 MiB")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid screenshot encoding") from exc
    if len(raw) > 5 * 1024 * 1024 or not raw.startswith(signature[mime]):
        raise ValueError("Invalid screenshot image")
    return raw


def _record(kind: str, raw: dict) -> tuple[str, dict]:
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid record in {kind}")
    values = {key: raw[key] for key in FIELDS[kind] if key in raw}
    for key, value in values.items():
        if value is None:
            values[key] = ""
        elif not isinstance(value, str):
            raise ValueError(f"{kind}.{key} must be a string")
    if "trade_date" in values and values["trade_date"]:
        values["trade_date"] = date.fromisoformat(values["trade_date"]).isoformat()
    if kind == "authors":
        _required(values, "id", "name")
        return values["id"], values
    if kind == "notes":
        _required(values, "id", "author_id", "published_at", "title")
        _time(values["published_at"])
        if values.get("screenshot"):
            _validate_screenshot(values["screenshot"])
        if values.get("screenshots_extra"):
            extras = json.loads(values["screenshots_extra"])
            if not values.get("screenshot") or not isinstance(extras, list) or len(extras) > 15:
                raise ValueError("Invalid additional screenshots")
            for extra in extras:
                _validate_screenshot(extra)
        return values["id"], values
    if kind == "post_pages":
        _required(values, "author_id", "page", "total_pages", "total_posts")
        if not all(values[key].isdecimal() and len(values[key]) <= 9
                   for key in ("page", "total_pages", "total_posts")) or int(values["page"]) == 0:
            raise ValueError("Invalid post pagination")
        return json.dumps([values["author_id"], values["page"]]), values
    _required(values, "author_id", "trade_date")
    keys = ["author_id", "trade_date"]
    if kind in ("calendar", "results"):
        _required(values, "contest_id", "daily_return" if kind == "calendar" else "rank")
        keys.append("contest_id")
    elif values.get("status") not in {"not_published", "failed", "unavailable", "observed"}:
        raise ValueError("Unknown coverage status")
    return json.dumps([values[key] for key in keys], ensure_ascii=False), values


def _read(db: sqlite3.Connection) -> dict:
    records = {kind: [] for kind in FIELDS}
    for kind, payload, first_seen, observed_at in db.execute(
        """SELECT c.kind, r.payload, c.first_seen_at, c.observed_at
           FROM current_records c JOIN revisions r USING (kind, source_key, digest)
           ORDER BY c.source_key"""
    ):
        records[kind].append(json.loads(payload) | {
            "first_seen_at": first_seen, "observed_at": observed_at,
        })
    return records


def _calendar_note(row: dict, notes: dict) -> dict | None:
    note = notes.get(row.get("note_id") or row.get("source_note_id"))
    if note and note["author_id"] == row["author_id"] and note.get("trade_date") == row["trade_date"]:
        return note
    return None


def _validate(records: dict) -> None:
    authors = {row["id"] for row in records["authors"]}
    notes = {row["id"]: row for row in records["notes"]}
    for kind in ("notes", "calendar", "coverage", "results", "post_pages"):
        for row in records[kind]:
            if row["author_id"] not in authors:
                raise ValueError(f"{kind} references an unknown author")
    for row in records["calendar"]:
        if row.get("note_id") and not _calendar_note(row, notes):
            raise ValueError("Calendar link must match an imported note's author and trade date")


def ingest(database: Path, batch: dict, *, screenshots_only: bool = False) -> None:
    if batch.get("version") != 1 or batch.get("source") != SOURCE:
        raise ValueError("Expected a version 1 fulibiji batch")
    observed_at = _time(batch.get("observed_at", ""))
    list_only_notes = set(batch.get("list_only_notes", ()))
    seen = set()
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database, timeout=15)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE")
            for kind in FIELDS:
                items = batch.get(kind, [])
                if not isinstance(items, list):
                    raise ValueError(f"{kind} must be a list")
                for raw in items:
                    key, record = _record(kind, raw)
                    if (kind, key) in seen:
                        raise ValueError(f"Duplicate key in {kind}")
                    seen.add((kind, key))
                    current = db.execute(
                        """SELECT c.digest, c.observed_at, r.payload FROM current_records c
                           JOIN revisions r USING (kind, source_key, digest)
                           WHERE c.kind=? AND c.source_key=?""",
                        (kind, key),
                    ).fetchone()
                    if screenshots_only:
                        if kind != "notes" or not current or not record.get("screenshot_original"):
                            raise ValueError("Expected an original image for an existing report")
                        previous = json.loads(current[2])
                        if (record["author_id"], record.get("trade_date")) != (previous["author_id"], previous.get("trade_date")):
                            raise ValueError("Screenshot report identity changed")
                        record = previous | {"screenshot": record["screenshot"], "screenshot_original": "1",
                                             "screenshots_extra": record.get("screenshots_extra", "")}
                    if current and kind == "notes" and observed_at >= current[1]:
                        previous = json.loads(current[2])
                        if (previous["author_id"] == record["author_id"] and previous.get("screenshot")
                                and (not record.get("screenshot") or previous.get("screenshot_original")
                                     and not record.get("screenshot_original"))):
                            record["screenshot"] = previous["screenshot"]
                            if previous.get("screenshot_original"):
                                record["screenshot_original"] = previous["screenshot_original"]
                            if previous.get("screenshots_extra"):
                                record["screenshots_extra"] = previous["screenshots_extra"]
                    if current and observed_at >= current[1] and kind == "notes" and key in list_only_notes:
                        for field in ("daily_return", "net_assets", "position", "cash_flow", "screenshot"):
                            if previous.get(field) and not record.get(field):
                                record[field] = previous[field]
                        if "/notebook/getNotebookInfoById" in previous.get("source_reference", ""):
                            for field in ("title", "body", "source_reference"):
                                if field in previous:
                                    record[field] = previous[field]
                    payload = json.dumps(record, ensure_ascii=False, sort_keys=True)
                    digest = hashlib.sha256(payload.encode()).hexdigest()
                    db.execute(
                        """INSERT INTO revisions VALUES (?, ?, ?, ?, ?)
                           ON CONFLICT(kind, source_key, digest) DO UPDATE SET
                           observed_at = min(observed_at, excluded.observed_at)""",
                        (kind, key, digest, observed_at, payload),
                    )
                    if current and current[0] != digest and current[1] == observed_at:
                        raise ValueError(f"Conflicting {kind} revisions at the same observation time")
                    db.execute(
                        """INSERT INTO current_records VALUES (?, ?, ?, ?, ?)
                           ON CONFLICT(kind, source_key) DO UPDATE SET
                           first_seen_at = min(first_seen_at, excluded.first_seen_at),
                           digest = CASE WHEN excluded.observed_at > observed_at THEN excluded.digest ELSE digest END,
                           observed_at = max(observed_at, excluded.observed_at)""",
                        (kind, key, digest, observed_at, observed_at),
                    )
            if not seen:
                raise ValueError("Empty import batch")
            _validate(_read(db))


def _load_fulibiji_capture(path: Path, observed_at: str, *, identity: dict | None = None, download_images: bool = False) -> dict:
    from .follow_capture import attach_saz_screenshots, observed_batch, read_saz

    is_saz = path.suffix.lower() == ".saz"
    har = read_saz(path) if is_saz else json.loads(path.read_text(encoding="utf-8-sig"))
    batch = observed_batch(har, observed_at, identity=identity)
    if is_saz:
        attach_saz_screenshots(path, har, batch)
    if download_images:
        from .follow_images import download_screenshots
        download_screenshots(har, batch)
    return batch


def sync_captures(inbox: Path, database: Path, site: Path, *, research_url: str,
                  identity_capture: Path | None = None, download_images: bool = False,
                  defer_build: bool = False) -> int:
    """Import complete files from a local inbox and rebuild the private site."""
    inbox = inbox.resolve()
    archive_root = database.resolve().parent
    if not inbox.is_relative_to(archive_root) or inbox.is_relative_to(site.resolve()):
        raise ValueError("Keep the capture inbox in the archive directory, outside the served site")
    inbox.mkdir(parents=True, exist_ok=True)
    data_paths = [p for p in inbox.iterdir() if p.is_file() and not p.is_symlink()
                  and p.suffix.lower() in {".saz", ".har"}]
    pending = sorted((p.stat().st_mtime_ns, p) for p in data_paths
                     if re.fullmatch(r"fiddler-[0-9a-f]{64}\.saz", p.name)
                     or time.time() - p.stat().st_mtime >= 60)
    from .follow_capture import NoFulibijiResponses, read_saz

    options = {}
    if identity_capture:
        options["identity"] = read_saz(identity_capture)
    if download_images:
        options["download_images"] = True
    failed = False
    state_path = archive_root / "capture-sync.sqlite3"
    with closing(sqlite3.connect(state_path, timeout=15)) as state:
        with state:
            state.execute("BEGIN IMMEDIATE")
            state.execute("CREATE TABLE IF NOT EXISTS imported (digest TEXT PRIMARY KEY)")
            imported = set()
            skipped = set()
            for mtime, path in pending:
                try:
                    before = path.stat()
                    with path.open("rb") as stream:
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                    exported = re.fullmatch(r"fiddler-([0-9a-f]{64})\.saz", path.name)
                    if exported and exported[1] != digest:
                        raise ValueError("Capture contents do not match the export checksum")
                    if digest in imported or digest in skipped or state.execute("SELECT 1 FROM imported WHERE digest=?", (digest,)).fetchone():
                        continue
                    stamp = datetime.fromtimestamp(mtime // 1_000_000_000, timezone.utc).replace(
                        microsecond=mtime % 1_000_000_000 // 1000)
                    try:
                        batch = _load_fulibiji_capture(path, stamp.isoformat(), **options)
                    except NoFulibijiResponses:
                        batch = None
                    after = path.stat()
                    if before.st_mtime_ns != mtime or (before.st_size, mtime) != (after.st_size, after.st_mtime_ns):
                        continue
                    if batch is None:
                        skipped.add(digest)
                        print(f"Skipped capture without Fulibiji responses: {path.name}")
                        continue
                    if defer_build:
                        # Persist before committing, so a failed publish is retried even after deduplication.
                        (archive_root / "follow-build.pending").touch()
                    ingest(database, batch)
                    imported.add(digest)
                except (OSError, ValueError, KeyError, TypeError, RuntimeError, BadZipFile) as exc:
                    failed = True
                    print(f"Capture could not be imported: {path.name} ({type(exc).__name__})")
            if imported and not defer_build:
                build(database, site, research_url=research_url)
                print(f"Imported and rendered {len(imported)} capture file(s)")
            state.executemany("INSERT OR IGNORE INTO imported VALUES (?)",
                              ((key,) for key in imported | skipped))
    return int(failed)


def _anchor(prefix: str, key: str) -> str:
    return prefix + "-" + hashlib.sha256(key.encode()).hexdigest()[:24]


def _local_time(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def _number(value: str) -> Decimal | None:
    if not value:
        return None
    try:
        number = Decimal(str(value).strip().removesuffix("%").replace(",", ""))
    except InvalidOperation:
        return None
    return number if number.is_finite() and abs(number) < 10 ** 20 else None


def _return_text(value: str) -> str:
    number = _number(value)
    if number is None:
        return value or "—"
    return ("+" if number > 0 else "") + (str(abs(number)) if number == 0 else str(number)) + "%"


def _return_tone(value: str) -> str:
    number = _number(value)
    return "up" if number and number > 0 else "down" if number and number < 0 else "flat"


def _assets_text(value: str) -> str:
    number = _number(value)
    if number is None:
        return value or "—"
    if abs(number) >= 10000:
        return f"{number / 10000:,.2f} 万"
    return f"{number:,f}"


def _store_image(path: Path, data: bytes) -> None:
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        temp.chmod(0o644)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def build(database: Path, site: Path, *, research_url: str = "") -> Path:
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        records = _read(db)
    _validate(records)
    if not records["notes"]:
        raise ValueError("Import a note before building the archive")
    authors = {row["id"]: row | {"anchor": _anchor("author", row["id"])} for row in records["authors"]}
    notes = sorted(records["notes"], key=lambda row: _time(row["published_at"]), reverse=True)
    for row in notes:
        row["image_paths"] = []
        if row.get("screenshot"):
            uris = [row["screenshot"]] + json.loads(row.get("screenshots_extra") or "[]")
            for uri in uris:
                image = _validate_screenshot(uri)
                name = hashlib.sha256(image).hexdigest() + (".png" if uri.startswith("data:image/png") else ".jpeg")
                _store_image(site / "screens" / name, image)
                row["image_paths"].append("screens/" + name)
        row["anchor"] = _anchor("note", row["id"])
        row["author"] = authors[row["author_id"]]
        if not any(char.isalnum() for char in row["title"]):
            row["title"] = (row.get("trade_date") or _local_time(row["published_at"])[:10]) + " 报单记录"
        if not any(char.isalnum() for char in row.get("body", "")):
            row["body"] = ""
    by_note = {row["id"]: row for row in notes}
    for author in authors.values():
        author["calendar"] = sorted(
            (row | {"note": _calendar_note(row, by_note)}
             for row in records["calendar"]
             if row["author_id"] == author["id"]),
            key=lambda row: (row["contest_id"], row["trade_date"]),
            reverse=True,
        )
        author["coverage"] = sorted(
            (row for row in records["coverage"] if row["author_id"] == author["id"]),
            key=lambda row: row["trade_date"], reverse=True,
        )
        successes = [row["observed_at"] for row in notes + author["calendar"]
                     if row["author_id"] == author["id"]]
        author["updated"] = max(successes, default="")
        author["notes"] = [row for row in notes if row["author_id"] == author["id"]]
        author["missing_report_count"] = len({
            row["source_note_id"] for row in author["calendar"]
            if row.get("source_note_id", "") not in ("", "0", "None") and not row["note"]
        })
        author["post_pages"] = sorted(
            (row for row in records["post_pages"] if row["author_id"] == author["id"]),
            key=lambda row: int(row["page"]),
        )
        latest_pages = max(author["post_pages"], key=lambda row: row["observed_at"], default=None)
        author["post_total"] = latest_pages["total_posts"] if latest_pages else ""
        author["page_total"] = latest_pages["total_pages"] if latest_pages else ""
        contests = {}
        assigned_ids = set()
        for entry in author["calendar"]:
            contest_id = entry["contest_id"]
            contest = contests.setdefault(contest_id, {
                "name": entry.get("contest_name") or contest_id, "rows": [], "note_ids": set(),
                "anchor": _anchor("contest", contest_id),
            })
            contest["rows"].append(entry)
            if entry["note"]:
                contest["note_ids"].add(entry["note"]["id"])
                assigned_ids.add(entry["note"]["id"])
        for note in author["notes"]:
            contest_id = note.get("contest_id")
            if contest_id:
                contest = contests.setdefault(contest_id, {
                    "name": f"S{contest_id}" if contest_id.isdecimal() else contest_id,
                    "rows": [], "note_ids": set(), "anchor": _anchor("contest", contest_id),
                })
                contest["note_ids"].add(note["id"])
                assigned_ids.add(note["id"])
        for result in records["results"]:
            if result["author_id"] != author["id"]:
                continue
            contest_id = result["contest_id"]
            contest = contests.setdefault(contest_id, {
                "name": result.get("contest_name") or (f"S{contest_id}" if contest_id.isdecimal() else contest_id),
                "rows": [], "note_ids": set(), "anchor": _anchor("contest", contest_id),
            })
            contest.setdefault("results", []).append(result)
        for contest in contests.values():
            contest["notes"] = [note for note in author["notes"] if note["id"] in contest["note_ids"]]
            contest["results"] = sorted(contest.get("results", []),
                                        key=lambda result: result["trade_date"], reverse=True)
            dates = [row["trade_date"] for row in contest["rows"]] + [
                note.get("trade_date") or "" for note in contest["notes"]
            ] + [result["trade_date"] for result in contest["results"]]
            contest["first"] = min(filter(None, dates), default="")
            contest["last"] = max(dates, default="")
        author["contests"] = sorted(contests.values(), key=lambda contest: contest["last"], reverse=True)
        author["other_notes"] = [note for note in author["notes"] if note["id"] not in assigned_ids]
    env = Environment(loader=PackageLoader("tidewatch", "follow_assets"), autoescape=select_autoescape())
    env.filters.update(local_time=_local_time, return_text=_return_text, return_tone=_return_tone,
                       assets_text=_assets_text)
    profile = env.get_template("author.html")
    for author in authors.values():
        atomic_text(site / "authors" / author["anchor"] / "index.html",
                    profile.render(author=author, research_url=research_url, image_prefix="../../"))
    html = env.get_template("index.html").render(authors=authors.values(), notes=notes, research_url=research_url, image_prefix="")
    target = site / "index.html"
    atomic_text(target, html)
    return target


class _TideWatchPreview(SimpleHTTPRequestHandler):
    def __init__(self, *args, archive: Path, taoguba_site: Path | None = None, **kwargs):
        self.archive = archive
        self.taoguba_site = taoguba_site
        super().__init__(*args, **kwargs)

    def send_head(self):
        route = urlsplit(self.path).path
        if self.taoguba_site and route in {"/taoguba/", "/en/taoguba/"}:
            shell = Path(self.directory) / route.strip("/") / "index.html"
            document = ('<style id="follow-module-style">'
                        '.follow-archive iframe{width:100%;height:75vh;min-height:450px;'
                        'display:block;border:1px solid var(--line);border-radius:8px}'
                        '</style><main class="follow-archive"><h1>淘股吧档案</h1>'
                        '<iframe title="淘股吧实盘档案" src="/taoguba/content/"></iframe></main>')
            if shell.is_file():
                return self._send_private_html(_in_main_shell(shell.read_text(encoding="utf-8"), document),
                                               allow_frame=True)
        if self.taoguba_site and route == "/taoguba/content/":
            source = (self.taoguba_site / "index.html").read_text(encoding="utf-8")
            source = source.replace(
                "</head>",
                "<style>.topbar{display:none}.archive-actions{padding:12px 24px}"
                ".archive-actions a{margin-right:1.2em;color:var(--ink);text-decoration:none}"
                ".archive-actions a:hover{text-decoration:underline}"
                "[data-theme=dark]{--bg:#090909;--surface:#111;--surface2:#1a1a1a;"
                "--border:#333;--border-soft:#292929;--ink:#eee;--ink-soft:#d1d1d1;--ink-muted:#aaa}"
                "</style></head>", 1,
            ).replace(
                '<div id="app"></div>',
                '<nav class="archive-actions" aria-label="档案视图"><a href="#/">档案总览</a>'
                '<a href="#/daily">每日买入汇总</a></nav><div id="app"></div>'
                '<script>document.documentElement.dataset.theme=parent.document.documentElement.dataset.theme||"dark";'
                'window.addEventListener("storage",function(event){'
                'if(event.key==="theme"&&/^(light|dark)$/.test(event.newValue)){'
                'document.documentElement.dataset.theme=event.newValue;}});</script>',
                1,
            )
            return self._send_private_html(source, embedded=True)
        if self.taoguba_site and route.startswith("/taoguba/content/"):
            if self._taoguba_asset(route) is None:
                self.send_error(404)
                return None
            return super().send_head()
        match = re.fullmatch(r"(/(?:en/)?follow/)(?:authors/(author-[0-9a-f]{24})/)?", route)
        if not match:
            return super().send_head()
        shell = Path(self.directory) / match[1].strip("/") / "index.html"
        archive = self.archive if not match[2] else self.archive.parent / "authors" / match[2] / "index.html"
        if not shell.is_file() or not archive.is_file():
            self.send_error(404)
            return None
        try:
            document = _in_main_shell(shell.read_text(encoding="utf-8"), archive.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.send_error(503, "Archive preview unavailable")
            return None
        return self._send_private_html(document)

    def _taoguba_asset(self, route: str) -> Path | None:
        name = unquote(route.removeprefix("/taoguba/content/"))
        if name not in {"app.js", "theme.js", "styles.css"} and not name.startswith(("data/", "img/", "vendor/")):
            return None
        file = (self.taoguba_site / name).resolve()
        return file if file.is_relative_to(self.taoguba_site) and file.is_file() else None

    def translate_path(self, path: str) -> str:
        route = urlsplit(path).path
        image = re.fullmatch(r"/(?:en/)?follow/(screens/[a-f0-9]{64}\.(?:png|jpeg))", route)
        if image:
            return str(self.archive.parent / image[1])
        if self.taoguba_site and route.startswith("/taoguba/content/"):
            file = self._taoguba_asset(route)
            if file:
                return str(file)
        return super().translate_path(path)

    def _send_private_html(self, document: str, *, allow_frame: bool = False, embedded: bool = False):
        data = document.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("Referrer-Policy", "no-referrer")
        if embedded:
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                             "style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
                             "base-uri 'none'; frame-ancestors 'self'")
        else:
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; "
                             + ("frame-src 'self'" if allow_frame else "frame-src 'none'"))
        self.end_headers()
        return BytesIO(data)


def _in_main_shell(shell: str, archive: str) -> str:
    opening = '<main class="follow-archive">'
    _, mark, body = archive.partition(opening)
    content, close, _ = body.partition("</main>")
    _, css_mark, css_body = archive.partition('<style id="follow-module-style">')
    styles, css_close, _ = css_body.partition("</style>")
    before, target, remainder = shell.partition("<main data-follow-module>")
    _, target_close, after = remainder.partition("</main>")
    if not all((mark, close, css_mark, css_close, target, target_close)):
        raise ValueError("Invalid TideWatch archive or module shell")
    head = before.replace("</head>", f"<style>{styles}</style></head>", 1)
    title = re.search(r"<title>[^<]*</title>", archive)
    if title:
        head = re.sub(r"<title>[^<]*</title>", lambda _: title[0], head, count=1)
    return head + opening + content + close + after


def integrate_site(source: Path, output: Path, home: Path, main_origin: str, taoguba_url: str) -> int:
    """Apply TideWatch navigation to rendered files on the private archive host."""
    main_origin = main_origin.rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", main_origin):
        raise ValueError("Expected the main TideWatch HTTPS origin")
    archive = urlsplit(taoguba_url)
    if archive.scheme != "https" or not archive.hostname or archive.username or archive.password:
        raise ValueError("Expected a private Taoguba HTTPS URL")
    if (output.resolve().is_relative_to(source.resolve())
            or any(part in {"dist", "dist.new", "dist.old"} for part in output.resolve().parts)):
        raise ValueError("Choose a separate private output directory outside the public dist tree")
    shell = hub(home.read_text(encoding="utf-8"), "/follow/", "", False, taoguba_url)
    shell = re.sub(r'((?:href|src)=")(/(?!/))', lambda m: m[1] + main_origin + m[2], shell)
    subnav = ('<nav class="tw-subnav" aria-label="二级导航">'
              + link("/follow/", "复利笔记", True)
              + link(taoguba_url, "淘股吧档案") + "</nav>")
    shell = SUBNAV.sub(lambda _: subnav, shell, count=1)
    policy = ("default-src 'none'; base-uri 'none'; img-src 'self' data:; "
              f"style-src 'unsafe-inline' {main_origin}; script-src {main_origin}")
    metadata = ('<meta name="robots" content="noindex,nofollow">'
                '<meta name="referrer" content="no-referrer">'
                '<meta http-equiv="Content-Security-Policy" content="' + escape(policy, quote=True) + '">')
    shell = shell.replace("</title>", "</title>" + metadata, 1)
    index = source / "index.html"
    if not index.is_file():
        raise ValueError("Build the private archive before integrating it")
    for image in sorted((source / "screens").glob("*")):
        if image.is_file() and re.fullmatch(r"[a-f0-9]{64}\.(png|jpeg)", image.name):
            _store_image(output / "screens" / image.name, image.read_bytes())
    pages = sorted((source / "authors").glob("author-*/index.html")) + [index]
    for page in pages:
        target = output / page.relative_to(source)
        atomic_text(target, _in_main_shell(shell, page.read_text(encoding="utf-8")))
    return len(pages)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("data/follow_archive/archive.sqlite3"))
    parser.add_argument("--site", type=Path, default=Path("data/follow_archive/site"))
    commands = parser.add_subparsers(dest="command", required=True)
    import_parser = commands.add_parser("import")
    import_parser.add_argument("batch", type=Path)
    inspect = commands.add_parser("inspect-har")
    inspect.add_argument("har", type=Path)
    inspect_saz = commands.add_parser("inspect-saz")
    inspect_saz.add_argument("saz", type=Path)
    capture = commands.add_parser("import-har")
    capture.add_argument("har", type=Path)
    capture.add_argument("mapping", type=Path)
    capture_saz = commands.add_parser("import-saz")
    capture_saz.add_argument("saz", type=Path)
    capture_saz.add_argument("mapping", type=Path)
    native_capture = commands.add_parser("import-fulibiji")
    native_capture.add_argument("capture", type=Path)
    native_capture.add_argument("--observed-at", required=True)
    sync = commands.add_parser("sync-captures")
    sync.add_argument("--inbox", type=Path, default=Path("data/follow_archive/inbox"))
    sync.add_argument("--research-url", default="")
    sync.add_argument("--identity-capture", type=Path)
    sync.add_argument("--defer-build", action="store_true")
    sync.add_argument("--download-images", action="store_true")
    backfill = commands.add_parser("backfill-images")
    backfill.add_argument("captures", type=Path, nargs="+")
    backfill.add_argument("--report", type=Path, required=True)
    render = commands.add_parser("build")
    render.add_argument("--research-url", "--funds-url", default="")
    integrated = commands.add_parser("integrate")
    integrated.add_argument("--output", type=Path, required=True)
    integrated.add_argument("--tidewatch-home", type=Path, required=True)
    integrated.add_argument("--main-origin", required=True)
    integrated.add_argument("--taoguba-url", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8715)
    serve.add_argument("--tidewatch-dist", type=Path, help="Mount the private archive at /follow/ in a local main-site preview")
    serve.add_argument("--taoguba-site", type=Path, help="Use a locally built Taoguba archive inside the research module")
    args = parser.parse_args(argv)
    try:
        if args.database.resolve().is_relative_to(args.site.resolve()):
            raise ValueError("Keep the database outside the served site directory")
        if any(part in {"dist", "dist.new", "dist.old"} for part in args.site.resolve().parts):
            raise ValueError("Choose a private site directory outside the public dist tree")
        if args.command in {"build", "sync-captures"}:
            research_url = urlsplit(args.research_url)
            same_site = args.research_url.startswith("/") and not args.research_url.startswith(("//", "/\\"))
            if args.research_url and not (same_site or research_url.scheme == "https" and research_url.hostname):
                raise ValueError("Expected an HTTPS research URL or a same-site path")
        if args.command == "import":
            ingest(args.database, json.loads(args.batch.read_text(encoding="utf-8-sig")))
        elif args.command == "import-fulibiji":
            ingest(args.database, _load_fulibiji_capture(args.capture, args.observed_at))
        elif args.command == "sync-captures":
            return sync_captures(args.inbox, args.database, args.site, research_url=args.research_url,
                                 identity_capture=args.identity_capture, download_images=args.download_images,
                                 defer_build=args.defer_build)
        elif args.command == "backfill-images":
            from .follow_images import backfill_images
            backfill_images(args.database, args.captures, args.report)
        elif args.command in ("inspect-har", "import-har", "inspect-saz", "import-saz"):
            from .follow_capture import inventory, prepare, read_saz

            har = (read_saz(args.saz) if args.command.endswith("-saz") else
                   json.loads(args.har.read_text(encoding="utf-8-sig")))
            if args.command.startswith("inspect-"):
                print(json.dumps(inventory(har), ensure_ascii=False, indent=2))
            else:
                mapping = json.loads(args.mapping.read_text(encoding="utf-8-sig"))
                ingest(args.database, prepare(har, mapping))
        elif args.command == "build":
            print(build(args.database, args.site, research_url=args.research_url))
        elif args.command == "integrate":
            print(integrate_site(args.site, args.output, args.tidewatch_home, args.main_origin, args.taoguba_url))
        else:
            if not (args.site / "index.html").is_file():
                raise ValueError("Build the archive before serving it")
            if args.tidewatch_dist:
                if not (args.tidewatch_dist / "follow/index.html").is_file():
                    raise ValueError("Build the TideWatch main site before mounting the archive")
                handler = partial(_TideWatchPreview, directory=str(args.tidewatch_dist),
                                  archive=(args.site / "index.html").resolve(),
                                  taoguba_site=args.taoguba_site.resolve() if args.taoguba_site else None)
            else:
                handler = partial(SimpleHTTPRequestHandler, directory=str(args.site))
            with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
                print(f"http://127.0.0.1:{server.server_port}/", flush=True)
                server.serve_forever()
    except (ValueError, OSError, sqlite3.Error, KeyError, IndexError, TypeError, BadZipFile) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
