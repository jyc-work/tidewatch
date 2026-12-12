"""Publish a validated intraday pool JSON for the existing static NAS site."""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sqlite3
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile

from .break_watch import export_watch, refresh_watch_bars
from .calendar import is_trading_day
from .datasource.eastmoney import EastmoneySource
from .http import FetchError, HttpClient
from .pipeline.radar import POOLS
from .utils import ROOT, TZ, get_logger, now_beijing

log = get_logger("radar-live")
DAILY_BUDGET = 600
CLOSE_RUN_BUDGET = 8
CLOSE_SLOTS = ((15, 4), (15, 36), (18, 0))
_SYMBOL = re.compile(r"(?:sh6|sz[03])[0-9]{5}")
_QUOTE = re.compile(r'(?m)^v_([a-z]+[0-9]+)="([^"]*)";')


def market_phase(now: datetime, force_close: bool = False) -> str | None:
    clock = now.time()
    if not is_trading_day(now.date()):
        return None
    if force_close:
        return "close" if clock >= time(15, 30) else None
    if time(9, 30) <= clock <= time(11, 30, 59) or time(13) <= clock < time(15):
        # The two-minute NAS timer also runs between actual collection slots.
        if clock.minute % 4 == 0 or (clock.hour, clock.minute) in ((9, 30), (11, 30)):
            return "intraday"
        return None
    if (clock.hour, clock.minute) in CLOSE_SLOTS:
        return "close"
    return None


def request_allowance(phase: str, spent: int) -> int:
    daily_remaining = DAILY_BUDGET - max(0, spent)
    if phase == "intraday":
        return max(0, daily_remaining - CLOSE_RUN_BUDGET * len(CLOSE_SLOTS))
    return max(0, min(CLOSE_RUN_BUDGET, daily_remaining))


def has_good_close(path: Path, day: str) -> bool:
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (isinstance(current, dict) and current.get("date") == day
            and current.get("phase") == "close" and current.get("status") == "ok")


def _finite(number):
    return number if number is not None and math.isfinite(number) else None


def read_pools(http: HttpClient, day: str) -> dict:
    source = EastmoneySource(http)
    pools = {}
    for kind in POOLS:
        rows = source.limit_pool(day, kind, page_size=300)
        pools[kind] = [
            {"code": row.stock_code, "name": row.name, "pct": _finite(row.pct_chg),
             "amount": _finite(row.amount), "first_seal": row.first_seal,
             "last_seal": row.last_seal, "seal_fund": _finite(row.seal_fund),
             "break_times": row.break_times, "ladder": row.ladder or None,
             "turnover": _finite(row.turnover), "industry": row.industry}
            for row in rows
        ]
    return pools


def check_down(http: HttpClient, day: str, phase: str) -> dict:
    rank = http.get_with_fallback(
        ["money.finance.sina.com.cn"],
        "/quotes_service/api/json_v2.php/Market_Center.getHQNodeData",
        params={"node": "hs_a", "page": 1, "num": 100, "sort": "changepercent", "asc": 1},
        headers={"Referer": "https://finance.sina.com.cn/"},
    )
    rows = rank.json()
    if rank.status != 200 or not isinstance(rows, list):
        raise ValueError("Sina ranking unavailable")
    candidates = {
        row["symbol"]: row.get("name") or row["symbol"] for row in rows
        if isinstance(row, dict) and isinstance(row.get("symbol"), str)
        and _SYMBOL.fullmatch(row["symbol"])
    }
    if not candidates:
        raise ValueError("Sina ranking had no supported symbols")
    reply = http.get_with_fallback(
        ["qt.gtimg.cn"], "/q=" + ",".join(sorted(candidates)),
        headers={"Referer": "https://finance.qq.com/"},
    )
    if reply.status != 200:
        raise ValueError("Tencent quotes unavailable")
    now = now_beijing()
    valid = set()
    hits = []
    for symbol, raw in _QUOTE.findall(reply.text):
        if symbol not in candidates or symbol in valid:
            continue
        fields = raw.split("~")
        try:
            stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=TZ)
            last, prior, limit, volume = map(Decimal, (fields[3], fields[4], fields[48], fields[6]))
            age = (now - stamp).total_seconds()
            if (fields[2] != symbol[2:] or stamp.date().isoformat() != day or age < -2
                    or phase == "intraday" and age > 25
                    or phase == "close" and stamp.time() < time(15)
                    or not (prior > limit > 0 and last > 0 and volume > 0)):
                continue
        except (ValueError, IndexError, InvalidOperation):
            continue
        valid.add(symbol)
        if last == limit:
            hits.append({"code": symbol[2:], "name": candidates[symbol],
                         "price": str(last), "quote_at": stamp.isoformat()})
    return {"candidates": len(candidates), "eligible": len(valid), "hits": hits,
            "observed_at": now.isoformat(timespec="seconds")}


def write_json(path: Path, doc: dict, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix="." + path.name, delete=False) as handle:
        tmp = Path(handle.name)
        handle.write(json.dumps(doc, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    try:
        tmp.chmod(mode)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_history_index(folder: Path) -> None:
    dates = sorted((path.stem for path in folder.glob("????-??-??.json")), reverse=True)
    write_json(folder / "index.json", {"dates": dates}, 0o644)


def export_radar_history(database: Path, folder: Path) -> None:
    """Export trading dates that are actually present in the NAS ledger."""
    with sqlite3.connect(database) as db:
        db.row_factory = sqlite3.Row
        dates = [row[0] for row in db.execute("SELECT DISTINCT trade_date FROM limit_up ORDER BY trade_date")]
        for day in dates:
            path = folder / f"{day}.json"
            if path.exists():
                continue
            pools = {key: [] for key in POOLS}
            for row in db.execute("SELECT * FROM limit_up WHERE trade_date=? ORDER BY amount DESC", (day,)):
                kind = row["pool_type"]
                if kind in pools:
                    pools[kind].append({"code": row["stock_code"], "name": row["name"] or row["stock_code"],
                                        "pct": _finite(row["pct_chg"]), "amount": _finite(row["amount"]),
                                        "ladder": row["ladder"], "first_seal": row["first_seal"],
                                        "last_seal": row["last_seal"], "seal_fund": _finite(row["seal_fund"]),
                                        "break_times": row["break_times"], "turnover": _finite(row["turnover"]),
                                        "industry": row["industry"]})
            doc = {"version": 1, "date": day, "phase": "close", "status": "ok", "pools": pools}
            down = db.execute("SELECT eligible,hits_json FROM radar_limit_down_check WHERE trade_date=?", (day,)).fetchone()
            if down:
                doc["down_check"] = {"eligible": down["eligible"], "hits": [
                    {**hit, "price": hit.get("price", hit.get("close"))} for hit in json.loads(down["hits_json"])
                ]}
            write_json(path, doc, 0o644)
    write_history_index(folder)
    export_watch(database, folder, write_json)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--close-now", action="store_true", help="manual close check after 15:30")
    parser.add_argument("--out", type=Path, default=ROOT / "dist/radar/live.json")
    parser.add_argument("--budget", type=Path, default=ROOT / "data/radar-live-budget.json")
    parser.add_argument("--database", type=Path, default=ROOT / "data/tidewatch.db")
    args = parser.parse_args()
    started = now_beijing()
    phase = market_phase(started, args.close_now)
    if phase is None:
        return 0
    day = started.date().isoformat()
    try:
        budget = json.loads(args.budget.read_text(encoding="utf-8"))
        spent = int(budget["requests"]) if budget["day"] == day else 0
    except (OSError, ValueError, KeyError, TypeError):
        spent = 0
    allowance = request_allowance(phase, spent)
    if allowance < len(POOLS):
        log.info("radar %s %s skipped: %d requests available", day, phase, allowance)
        return 0
    http = HttpClient(min_interval=1, jitter=.25, retries=2, timeout=6,
                      daily_max_requests=allowance)
    get_logger("http").setLevel(logging.WARNING)
    doc = {"version": 1, "date": day, "phase": phase, "source": "eastmoney", "status": "error"}
    try:
        doc["pools"] = read_pools(http, day)
        doc["status"] = "ok"
        doc["observed_at"] = now_beijing().isoformat(timespec="seconds")
        try:
            doc["down_check"] = check_down(http, day, phase)
        except (FetchError, ValueError, TypeError) as exc:
            log.warning("independent limit-down check unavailable: %s", exc)
    except (FetchError, ValueError, TypeError) as exc:
        log.warning("live pool batch not published: %s", exc)
    now = now_beijing()
    if phase == "intraday":
        session_bound = time(11, 32) if started.hour < 12 else time(15, 4)
        deadline = min(now + timedelta(minutes=5), datetime.combine(started.date(), session_bound, TZ))
    else:
        deadline = datetime.combine(started.date() + timedelta(days=1), time(), TZ)
    if now.date() != started.date():
        return 1
    doc.setdefault("observed_at", now.isoformat(timespec="seconds"))
    doc["expires_at"] = deadline.isoformat(timespec="seconds")
    write_json(args.budget, {"day": day, "requests": spent + http.request_count}, 0o600)
    if doc["status"] == "ok" or phase != "close" or not has_good_close(args.out, day):
        write_json(args.out, doc, 0o644)
    if phase == "close" and doc["status"] == "ok":
        history = args.out.parent / "history"
        write_json(history / f"{day}.json", doc, 0o644)
        write_history_index(history)
        if args.database.is_file():
            try:
                export_watch(args.database, history, write_json, day=day)
                if refresh_watch_bars(args.database, history, day):
                    export_watch(args.database, history, write_json, day=day)
            except (OSError, ValueError, sqlite3.Error, FetchError) as exc:
                log.warning("break watch unavailable for %s: %s", day, exc)
    log.info("radar state %s %s requests=%d", day, doc["status"], http.request_count)
    return 0 if doc["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
