"""Project verified close snapshots into missing ledger days. Never replace existing rows."""

from contextlib import closing
from pathlib import Path
import json
import sqlite3

from .operations import KINDS, evidence
from .report_data import _same_day_close, _radar_pools
from .store.db import Store


def sync(base: Path, apply=False):
    database = (base / "data/tidewatch.db").resolve()
    pending = {}
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        existing = {
            x[0] for x in db.execute("SELECT DISTINCT trade_date FROM limit_up")
        }
    for file in sorted((base / "dist/radar/history").glob("20??-??-??.json")):
        day = file.stem
        if day in existing:
            continue
        raw = file.read_bytes()
        doc = json.loads(raw)
        if (
            doc.get("source") != "eastmoney"
            or doc.get("date") != day
            or doc.get("version") != 1
            or doc.get("phase") != "close"
            or doc.get("status") != "ok"
            or not _same_day_close(doc.get("observed_at"), day)
            or not all(k in doc["pools"] for k in KINDS)
            or not doc["pools"]["up"]
            or not _radar_pools(doc)
        ):
            continue
        pending[day] = (raw, doc["pools"])
    inserted = {}
    if apply:
        store = Store(database)
        with closing(store):
            store.init_schema()
            for day, (raw, pools) in pending.items():
                sha = evidence(base / "data/evidence", day, raw)
                with store.conn:
                    store.conn.execute("BEGIN IMMEDIATE")
                    if store.count_limit_up(day):
                        continue
                    for kind in KINDS:
                        for r in pools[kind]:
                            store.upsert_limit_up(
                                trade_date=day,
                                stock_code=r["code"],
                                pool_type=kind,
                                name=r["name"],
                                pct_chg=r.get("pct"),
                                turnover=r.get("turnover"),
                                industry=r.get("industry"),
                                ladder=r.get("ladder") or 0,
                                amount=r.get("amount"),
                                first_seal=r.get("first_seal"),
                                last_seal=r.get("last_seal"),
                                seal_fund=r.get("seal_fund"),
                                break_times=r.get("break_times"),
                                source_provider="eastmoney",
                                input_hash=sha,
                            )
                    inserted[day] = store.count_limit_up(day)
                    if inserted[day] != sum(len(pools[k]) for k in KINDS):
                        raise ValueError("row count mismatch")
    return dict(candidates=sorted(pending), inserted=inserted)
