"""Recover missing calendar notes from local captures without replaying any requests."""
from pathlib import Path
import sqlite3
import json
from datetime import datetime, timezone
from contextlib import closing
from collections import defaultdict
from zipfile import BadZipFile

from tidewatch.follow_capture import observed_batch, read_saz
from tidewatch.follow_archive import ingest, SOURCE


def recover(root, identity, apply=False):
    database = root / "archive.sqlite3"
    with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=rw", uri=True, timeout=15)) as db:
        existing = {row[0] for row in db.execute(
            "SELECT source_key FROM current_records WHERE kind='notes'")}
        calendar = db.execute(
            "SELECT payload FROM current_records JOIN revisions USING(kind, source_key, digest) "
            "WHERE kind='calendar'")
        wanted = {(x.get("source_note_id") or x.get("note_id"), x["author_id"], x["trade_date"])
                  for x in (json.loads(row[0]) for row in calendar)}
    selected = {}
    for folder in ("input", "inbox"):
        for path in sorted((root/folder).glob("*.saz")):
            stat = path.stat()
            stamp = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
            try:
                batch = observed_batch(read_saz(path), stamp, identity=identity)
            except (ValueError, KeyError, TypeError, BadZipFile):
                continue
            if stat.st_mtime_ns != path.stat().st_mtime_ns:
                continue
            for note in batch["notes"]:
                key = note["id"]
                if key in existing or (key, note["author_id"], note["trade_date"]) not in wanted:
                    continue
                priority = (key not in batch["list_only_notes"], stamp)
                if key not in selected or priority > selected[key][0]:
                    selected[key] = priority, note
    groups = defaultdict(list)
    for (_, stamp), note in selected.values():
        groups[stamp].append(note)
    if apply and groups:
        (root/"follow-build.pending").touch()
        for stamp, notes in groups.items():
            ingest(database, dict(version=1, source=SOURCE, notes=notes, observed_at=stamp))
    return len(selected)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--identity", required=True, type=Path)
    args = parser.parse_args()
    print("Recovered" if args.apply else "Recoverable",
          recover(Path("data/follow_archive"), read_saz(args.identity), args.apply))
