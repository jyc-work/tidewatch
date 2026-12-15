"""Public close snapshots and independently recoverable daily bars for the lab."""
import hashlib
import json
import math
import re
import sqlite3
from datetime import date
from pathlib import Path

from .datasource.sina import SinaSource
from .http import HttpClient

ROOT = Path("data/conditional")
MAIN = re.compile(r"(?:60[0135]|00[0123])\d{3}")


def eligible(row):
    name = (row.get("name") or "").strip().upper().replace(" ", "")
    return bool(MAIN.fullmatch(row["code"]) and name and "ST" not in name
                and "退" not in name and not name.startswith(("N", "C")))


def archive(old, root=ROOT):
    root.mkdir(parents=True, exist_ok=True)
    for file in sorted(Path("dist/radar/history").glob("20??-??-??.json")):
        raw = file.read_bytes()
        d = json.loads(raw)
        day = file.stem
        if (d.get("date"), d.get("phase"), d.get("status")) != (day, "close", "ok"):
            continue
        from .operations import check_close
        pools = check_close(d,day)["pools"]
        if not pools.get("up") or (not d.get("source") and not any(r.get("first_seal") for r in pools["up"])):
            continue
        if not d.get("source"):
            # Older daily exports omitted provider. Require exact DB corroboration.
            for kind in ("up", "break", "down"):
                ids = {r[0] for r in old.execute(
                    "select stock_code from limit_up where trade_date=? and pool_type=? and source_provider='eastmoney'",
                    (day, kind))}
                if ids != {r["code"] for r in pools.get(kind, [])}:
                    break
            else:
                d["source"] = "eastmoney"
        if d.get("source") != "eastmoney":
            continue
        if any(len(rows) != len({r["code"] for r in rows}) for rows in pools.values()):
            raise ValueError("duplicate code " + day)
        digest = hashlib.sha256(raw).hexdigest()
        out = root / (day + "." + digest + ".json")
        if not out.exists():
            out.write_bytes(raw)
        if hashlib.sha256(out.read_bytes()).hexdigest() != digest:
            raise ValueError("damaged snapshot " + day)
        yield day, d, digest


def collect():
    old = sqlite3.connect("file:data/tidewatch.db?mode=ro", uri=True)
    days = list(archive(old))
    db = sqlite3.connect(ROOT / "bars.sqlite")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS bar(code TEXT,day TEXT,o REAL,h REAL,l REAL,c REAL,
        source TEXT, PRIMARY KEY(code,day));
    CREATE TABLE IF NOT EXISTS snapshot(day TEXT PRIMARY KEY,digest TEXT);
    """)
    needs = {}
    for day, d, sha in days:
        db.execute("insert or replace into snapshot values(?,?)", (day, sha))
        for kind in ("up", "break"):
            for r in d["pools"].get(kind, []):
                if eligible(r):
                    needs.setdefault(r["code"], set()).add(day)
    db.execute("""attach database 'file:data/tidewatch.db?mode=ro' as old""")
    db.execute("""insert or ignore into bar select substr(symbol,7),trade_date,open,high,low,close,'sina'
        from old.kline where symbol like 'stock:%' and source_provider='sina'
        and min(open,high,low,close)>0""")
    db.commit()
    client = HttpClient(retries=1, timeout=8, raw_dir=ROOT/"raw", daily_cache=ROOT.parent/"daily-cache", trust_env=False)
    source = SinaSource(client)
    # A liquid Shanghai benchmark stock is not a calendar. Use the index itself.
    from .datasource.sina import _HOSTS
    index = client.get_with_fallback(_HOSTS, "/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh000001&scale=240&ma=no&datalen=250").json()
    calendar = sorted({date.fromisoformat(r["day"]).isoformat() for r in index if float(r["close"]) > 0})
    if len(calendar) < 10:
        raise ValueError("insufficient session evidence")
    db.execute("create table if not exists sessions(day TEXT PRIMARY KEY)")
    db.executemany("insert or ignore into sessions values(?)", [(v,) for v in calendar])
    db.commit()
    failures = 0
    print("snapshots", len(days), "stocks", len(needs), "through", calendar[-1], flush=True)
    # Keep tracking older open events even if the public site prunes history.
    imported = {d[0] for d in days}
    positions = {day:i for i,day in enumerate(calendar)}
    available = {}
    for code, day in db.execute("select code,day from bar where day>=?",(calendar[0],)):
        available.setdefault(code,set()).add(day)
    for day, sha in db.execute("select day,digest from snapshot"):
        if day not in calendar or day in imported:
            continue
        saved = json.loads((ROOT / f"{day}.{sha}.json").read_bytes())
        for kind in ("up","break"):
            for r in saved["pools"].get(kind, []):
                if eligible(r):
                    needs.setdefault(r["code"], set()).add(day)
    for code in sorted(needs, key=lambda s: (-len(needs[s]), s)):
        required = {x for d in needs[code] if d in positions
                    for x in calendar[max(0,positions[d]-1):positions[d]+3]}
        have = available.get(code,set())
        if not required-have:
            continue
        try:
            bars = source.stock_kline(code, max(20, len(calendar)-positions[min(required-have)]+2))
            if not bars:
                raise ValueError("empty")
            with db:
                for b in bars:
                    if (b.date in calendar and b.volume > 0 and
                        all(math.isfinite(v) and b.high >= v >= b.low > 0 for v in (b.open,b.close,b.high,b.low))):
                        db.execute("insert or ignore into bar values(?,?,?,?,?,?,?)",
                                   (code,b.date,b.open,b.high,b.low,b.close,"sina"))
            failures = 0
        except Exception as exc:
            failures += 1
            print("gap", code, type(exc).__name__, flush=True)
            if failures >= 4 or any(x in str(exc) for x in ("429","403","daily request limit")):
                raise
    print("requests", client.request_count, flush=True)


if __name__ == "__main__":
    collect()
