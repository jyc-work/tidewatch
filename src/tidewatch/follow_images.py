"""Recover archived reports' original screenshots from their captured image links."""
from __future__ import annotations

import base64
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from zipfile import BadZipFile

import requests
from PIL import Image
from requests.adapters import HTTPAdapter

from .follow_archive import SOURCE, _read, _validate_screenshot, ingest
from .follow_capture import DETAIL, IMAGE_HOSTS, PERSONAL_POSTS, _responses, read_saz
from .render.site_chrome import atomic_text

MAX_IMAGE_BYTES = 5 * 1024 * 1024


def _origin_urls(har: dict, notes: dict) -> dict:
    urls = {}
    for _, endpoint, data in _responses(har):
        if endpoint == DETAIL:
            rows = [data]
        elif endpoint == PERSONAL_POSTS:
            rows = data["list"]
        else:
            continue
        for row in rows:
            key = str(row.get("id"))
            note = notes.get(key)
            pictures = row.get("picture")
            if note is None or not isinstance(pictures, list) or not 1 <= len(pictures) <= 16:
                continue
            if note.get("trade_date") and row.get("notebookDate") != note["trade_date"]:
                continue
            originals = []
            for picture in pictures:
                if not isinstance(picture, str):
                    break
                url = urlsplit(picture)
                if url.scheme != "https" or url.netloc not in IMAGE_HOSTS or not url.path.startswith("/"):
                    break
                # Strip only the known CDN transform.
                parameters = parse_qsl(url.query, keep_blank_values=True)
                if any(name != "x-oss-process" or not value.startswith("image/") for name, value in parameters):
                    break
                originals.append(url._replace(query="", fragment="").geturl())
            if len(originals) == len(pictures) and len(originals) >= len(urls.get(key, ())):
                urls[key] = originals
    return urls


def _download(url: str) -> str | None:
    try:
        with requests.Session() as session:
            session.trust_env = False
            session.mount("https://", HTTPAdapter(max_retries=1))
            with session.get(url, timeout=(4, 10), stream=True, allow_redirects=False) as response:
                if response.status_code != 200:
                    return None
                data = bytearray()
                for block in response.iter_content(65536):
                    data.extend(block)
                    if len(data) > MAX_IMAGE_BYTES:
                        return None
        with Image.open(BytesIO(data)) as image:
            mime = {"PNG": "image/png", "JPEG": "image/jpeg"}.get(image.format)
            if mime is None:
                return None
            image.load()
        uri = "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")
        _validate_screenshot(uri)
        return uri
    except (requests.RequestException, OSError, ValueError, Image.DecompressionBombError):
        return None


def _attach_originals(notes: dict, urls: dict) -> list:
    updated = []
    with ThreadPoolExecutor(max_workers=4) as workers:
        unique_urls = list(dict.fromkeys(url for links in urls.values() for url in links))
        images = dict(zip(unique_urls, workers.map(_download, unique_urls)))
    for key, links in urls.items():
        files = [images[url] for url in links]
        if all(files):
            notes[key].update(screenshot=files[0], screenshot_original="1", screenshots_extra=json.dumps(files[1:]))
            updated.append(notes[key])
    return updated


def download_screenshots(har: dict, batch: dict) -> None:
    notes = {note["id"]: note for note in batch["notes"]}
    _attach_originals(notes, _origin_urls(har, notes))


def backfill_images(database: Path, paths: list[Path], report: Path) -> None:
    # A prior interrupted import can leave a hot rollback journal. Let SQLite
    # recover it before reading. mode=rw still refuses a missing database.
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True, timeout=15)) as db:
        records = _read(db)
    notes = {row["id"]: row for row in records["notes"]}
    urls = {}
    captures = set()
    for path in paths:
        if path.is_dir():
            captures.update(p for p in path.iterdir() if p.suffix.lower() in {".saz", ".har"})
        else:
            captures.add(path)
    for path in sorted(captures):
        try:
            stat = path.stat()
            har = (read_saz(path) if path.suffix.lower() == ".saz" else
                   json.loads(path.read_text(encoding="utf-8-sig")))
            after = path.stat()
            if (stat.st_size, stat.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
                for key, links in _origin_urls(har, notes).items():
                    if len(links) >= len(urls.get(key, ())):
                        urls[key] = links
        except (OSError, ValueError, KeyError, TypeError, BadZipFile) as exc:
            print(f"Skipped capture {path.name} ({type(exc).__name__})")
    pending = {key: links for key, links in urls.items()
               if not notes[key].get("screenshot_original")
               or len(json.loads(notes[key].get("screenshots_extra") or "[]")) + 1 < len(links)}
    updated = _attach_originals(notes, pending)
    updated_keys = {note["id"] for note in updated}
    if updated:
        ingest(database, {"version": 1, "source": SOURCE, "notes": updated,
                          "observed_at": datetime.now(timezone.utc).isoformat()}, screenshots_only=True)
    authors = {row["id"]: row["name"] for row in records["authors"]}
    targets = {(note["author_id"], note.get("trade_date", ""), note["id"]) for note in notes.values()}
    targets.update((row["author_id"], row["trade_date"], row.get("source_note_id") or row.get("note_id"))
                   for row in records["calendar"]
                   if (row.get("source_note_id") or row.get("note_id")) not in (None, "", "0", "None"))
    coverage = []
    for author_id, day, key in sorted(targets):
        note = notes.get(key)
        if note and (note["author_id"] != author_id or note.get("trade_date", "") != day):
            status = "reference_mismatch"
        elif key in pending and key not in updated_keys:
            status = "download_failed"
        elif note and note.get("screenshot_original"):
            status = "original"
        elif note and note.get("screenshot"):
            status = "archived_image_only"
        elif note:
            status = "image_link_missing"
        else:
            status = "detail_missing"
        coverage.append({"author": authors[author_id], "author_id": author_id, "date": day,
                         "note_id": key, "status": status})
    atomic_text(report, json.dumps(coverage, ensure_ascii=False, indent=2) + "\n")
    print(f"Stored {len(updated)} originals. Image coverage: {report}")
