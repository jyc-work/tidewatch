"""Close evidence registry, read-only reconciliation and public health summary."""

import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path

from .utils import now_beijing

KINDS = ("up", "break", "down", "strong")


def atomic(path, raw, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
    os.chmod(f.name, mode)
    os.replace(f.name, path)


def check_close(doc, day):
    if (doc.get("version"), doc.get("date"), doc.get("phase"), doc.get("status")) != (
        1,
        day,
        "close",
        "ok",
    ):
        raise ValueError("invalid_close")
    for key, rows in doc["pools"].items():
        codes = [r["code"] for r in rows]
        if not isinstance(rows, list) or len(set(codes)) != len(codes):
            raise ValueError("duplicate_" + key)
    return doc


def evidence(root, day, raw):
    doc = check_close(json.loads(raw), day)
    sha = hashlib.sha256(raw).hexdigest()
    file = root / "close" / day / (sha + ".json")
    if not file.exists():
        atomic(file, raw)
    if hashlib.sha256(file.read_bytes()).hexdigest() != sha:
        raise ValueError("invalid_snapshot_hash")
    with closing(sqlite3.connect(root / "registry.sqlite", timeout=15)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS revision(
        day TEXT,digest TEXT,provider TEXT,observed TEXT,ingested TEXT,
        previous TEXT, PRIMARY KEY(day,digest))""")
        db.execute(
            """INSERT OR IGNORE INTO revision VALUES(?,?,?,?,?,
        (SELECT digest FROM revision WHERE day=? ORDER BY rowid DESC LIMIT 1))""",
            (
                day,
                sha,
                doc.get("source"),
                doc.get("observed_at"),
                now_beijing().isoformat(),
                day,
            ),
        )
    return sha


def audit(day, base=Path("."), register=False):
    from .lab_collect import eligible
    from .report_data import _load_radar

    day = date.fromisoformat(day).isoformat()
    folder = base / "dist/radar/history"
    raw = (folder / (day + ".json")).read_bytes()
    doc = check_close(json.loads(raw), day)
    digest = hashlib.sha256(raw).hexdigest()
    if register:
        evidence(base / "data/evidence", day, raw)
    out = dict(
        day=day,
        digest=digest,
        source=doc.get("source"),
        observed=doc.get("observed_at"),
        report_file_eligible=_load_radar(folder, day) is not None,
        pools={},
        issues=[],
    )
    lab = base / "data/conditional/bars.sqlite"
    if lab.exists():
        with closing(
            sqlite3.connect(
                lab.as_uri() + "?mode=ro"
                if lab.is_absolute()
                else f"file:{lab}?mode=ro",
                uri=True,
            )
        ) as c:
            row = c.execute(
                "SELECT digest FROM snapshot WHERE day=?", (day,)
            ).fetchone()
            out["lab_match"] = bool(row and row[0] == digest)
            if not out["lab_match"]:
                out["issues"].append("lab_revision" if row else "lab_absent")
    if not doc.get("observed_at") or not doc.get("source"):
        out["issues"].append("legacy_evidence")
    with closing(
        sqlite3.connect(
            (base / "data/tidewatch.db").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as c:
        for kind in KINDS:
            rows = doc["pools"].get(kind, [])
            source = {r["code"] for r in rows}
            stored = {
                r[0]
                for r in c.execute(
                    "SELECT stock_code FROM limit_up WHERE trade_date=? AND pool_type=?",
                    (day, kind),
                )
            }
            if kind not in doc["pools"] or source != stored:
                out["issues"].append(
                    kind + "_missing"
                    if kind not in doc["pools"]
                    else kind + "_difference"
                )
            out["pools"][kind] = dict(
                total=len(rows),
                main_non_st=sum(eligible(r) for r in rows),
                db=len(stored),
                file_only=sorted(source - stored),
                db_only=sorted(stored - source),
            )
    return out


def monitor(base=Path(".")):
    folder = base / "dist"
    checks = []
    for file in sorted((folder / "radar/history").glob("20??-??-??.json")):
        try:
            checks.append(audit(file.stem, base, True))
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
            checks.append(dict(day=file.stem, issues=["invalid_close"]))
    if not checks:
        raise ValueError("no close history")
    root = base / "data/evidence"
    atomic(root / "audit.json", json.dumps(checks, sort_keys=True).encode())
    latest = checks[-1]
    rows = []

    def item(title, day, info):
        rows.append((title, day or "—", info))

    item(
        "收盘雷达",
        latest["day"],
        "已核验" if latest.get("report_file_eligible") else "证据待核",
    )
    item(
        "股池对账",
        latest["day"],
        f"{sum(any(k.endswith('_difference') for k in x['issues']) for x in checks)} / {len(checks)} 日有差异",
    )
    item(
        "旧档核验",
        latest["day"],
        f"{sum('legacy_evidence' in x['issues'] for x in checks)} 日来源或时间不全",
    )
    item(
        "快照异常",
        latest["day"],
        f"{sum('invalid_close' in x['issues'] for x in checks)} 日格式异常",
    )
    with closing(
        sqlite3.connect(
            (base / "data/tidewatch.db").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        for table, title in [
            ("stock_daily", "个股快照"),
            ("sector_daily", "题材"),
            ("lhb_record", "龙虎榜"),
            ("kline", "行情日线"),
        ]:
            day, n = db.execute(
                f"SELECT max(trade_date), count(distinct trade_date) FROM {table}"
            ).fetchone()
            item(title, day, f"覆盖 {n} 日")
    with closing(
        sqlite3.connect(
            (base / "data/tidewatch.db").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        for key, label in [
            ("kline", "行情"),
            ("lhb", "龙虎榜"),
            ("sectors", "板块"),
            ("stocks", "个股"),
        ]:
            record = db.execute(
                "SELECT started_at,status,row_count FROM run_ledger WHERE task=? ORDER BY started_at DESC LIMIT 1",
                (key,),
            ).fetchone()
            if record:
                state = {
                    "success": "成功",
                    "failed": "失败",
                    "running": "运行中",
                    "rejected": "未通过",
                }.get(record[1], "待核")
                item(
                    label + "任务",
                    record[0][:16].replace("T", " "),
                    state + " · " + str(record[2] or 0) + " 行",
                )
    days = sorted(
        p.parent.name for p in (folder / "reports").glob("20??-??-??/manifest.json")
    )
    item("图报中心", days[-1] if days else None, f"归档 {len(days)} 日")
    lab = base / "data/conditional/result.tmp"
    if lab.exists():
        try:
            d = json.loads(lab.read_bytes())
            item(
                "研究计算",
                d["through"],
                f"可评价 {sum(r['status'] == 'ok' for r in d['rows'])} / {len(d['rows'])}",
            )
        except (KeyError, ValueError, TypeError):
            item("研究计算", None, "等待完整结果")
    payload = dict(updated=now_beijing().strftime("%Y-%m-%d %H:%M"), rows=rows)
    atomic(
        folder / "workbench/status.json",
        json.dumps(payload, ensure_ascii=False).encode(),
        0o644,
    )
    return payload


def command(args):
    if args.cmd == "audit-close":
        data = audit(args.date)
    elif args.cmd == "sync-close":
        from .sync_close import sync

        data = sync(Path("."), args.apply)
    elif args.cmd == "rollback-release":
        from .render.publish import rollback

        ok, message = rollback(Path("dist"), args.revision)
        print(message)
        return int(not ok)
    elif args.cmd == "publish-plan":
        from .render.publish import plan

        data = plan(Path(args.stage), Path(args.live))
    else:
        data = monitor()
    print(json.dumps(data, ensure_ascii=False, sort_keys=True))
    return int(bool(data.get("issues") or data.get("blocked")))
