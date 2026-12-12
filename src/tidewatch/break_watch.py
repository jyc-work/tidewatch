"""Build the post-close broken-streak watchlist from dated market snapshots."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

from .calendar import is_trading_day, prev_trading_day


def _sessions(day: date, count: int) -> list[str]:
    result = [day.isoformat()]
    for _ in range(count - 1):
        day = prev_trading_day(day)
        result.append(day.isoformat())
    return list(reversed(result))


def _value(value):
    return value if isinstance(value, (float, int)) and math.isfinite(value) else None


def read_snapshots(folder: Path) -> dict:
    snapshots = {}
    for path in sorted(folder.glob("????-??-??.json")):
        try:
            date.fromisoformat(path.stem)
            doc = json.loads(path.read_text(encoding="utf-8"))
            if doc["date"] != path.stem or doc["phase"] != "close" or doc["status"] != "ok":
                continue
            pools = {}
            for pool in ("up", "break", "down"):
                rows = doc["pools"][pool]
                by_code = {row["code"]: row for row in rows}
                if len(by_code) != len(rows):
                    raise ValueError("duplicate pool symbols")
                pools[pool] = by_code
            snapshots[path.stem] = pools
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return snapshots


def _candidates(snapshots: dict, day: str) -> list[dict]:
    previous = prev_trading_day(date.fromisoformat(day)).isoformat()
    if previous not in snapshots or day not in snapshots:
        return []
    up = snapshots[day]["up"]
    rows = [row for code, row in snapshots[previous]["up"].items()
            if code not in up and isinstance(row.get("ladder"), int) and row["ladder"] >= 2]
    return sorted(rows, key=lambda row: (-row["ladder"], -(_value(row.get("amount")) or 0), row["code"]))


def _bar(db, code: str, dates: list[str]) -> dict:
    bars = db.execute(
        "SELECT trade_date, close, volume, source_provider FROM kline "
        "WHERE symbol=? AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
        (f"stock:{code}", dates[0], dates[-1]),
    )
    return {row[0]: row[1:] for row in bars if _value(row[1]) and row[1] > 0
            and _value(row[2]) and row[2] > 0}


def build_watch(db, snapshots: dict, day: str) -> dict:
    dates = _sessions(date.fromisoformat(day), 8)
    active = dates[-4:]
    missing = [d for d in dates[-5:] if d not in snapshots]
    rows = []
    for origin in active:
        current = snapshots.get(origin)
        prior = prev_trading_day(date.fromisoformat(origin)).isoformat()
        if not current or prior not in snapshots:
            continue
        heights = sorted({v["ladder"] for v in snapshots[prior]["up"].values()
                          if isinstance(v.get("ladder"), int) and v["ladder"] >= 2}, reverse=True)[:2]
        industries = Counter(row.get("industry") for row in current["up"].values() if row.get("industry"))
        full_industry_coverage = bool(current["up"]) and sum(industries.values()) == len(current["up"])
        for item in _candidates(snapshots, origin):
            code = item["code"]
            bars = _bar(db, code, dates)
            sampled = _sessions(date.fromisoformat(origin), 5)
            candle = bars.get(origin)
            before = bars.get(prior)
            broken = current["break"].get(code)
            down = current["down"].get(code)
            pct = _value((broken or down or {}).get("pct"))
            if pct is None and candle and before and candle[2] == before[2]:
                pct = (candle[0] / before[0] - 1) * 100
            ma5 = None
            if candle and all(d in bars and bars[d][2] == candle[2] and candle[2] for d in sampled):
                ma5 = (candle[0] / mean(bars[d][0] for d in sampled) - 1) * 100
            future = [d for d in active if d > origin]
            recovery = next((d for d in future if code in snapshots.get(d, {}).get("up", {})), None)
            if not (candle or broken or down):
                status = "unverified"
            elif recovery:
                status = "recovered"
            elif down or (pct is not None and pct < -6) or (ma5 is not None and ma5 < -3):
                status = "excluded"
            elif len(future) == 3:
                status = "expired" if all(d in snapshots and (d in bars or code in snapshots[d]["break"]
                                         or code in snapshots[d]["down"]) for d in future) else "unverified"
            elif pct is None or ma5 is None:
                status = "unverified"
            elif abs(pct) > 3 or item["ladder"] not in heights:
                status = "review"
            else:
                status = "watch"
            industry = item.get("industry")
            peers = industries[industry] if industry and full_industry_coverage else None
            volume_ratio = None
            latest = bars.get(day)
            if day != origin and candle and latest and latest[2] == candle[2]:
                volume_ratio = latest[1] / candle[1]
            rows.append({
                "code": code, "name": item.get("name") or code, "origin": origin, "age": len(future),
                "ladder": item["ladder"], "core": item["ladder"] in heights, "pct": pct,
                "ma5": ma5, "industry": industry, "peers": peers, "volume_ratio": volume_ratio,
                "touch": "yes" if broken else "unknown", "status": status, "recovered": recovery,
            })
    priority = {"watch": 0, "recovered": 1, "review": 2, "unverified": 3, "excluded": 4, "expired": 5}
    rows.sort(key=lambda row: (priority[row["status"]], row["age"], -row["ladder"]))
    return {"version": 1, "date": day, "missing_dates": missing, "rows": rows}


def export_watch(database: Path, history: Path, write_json, *, day: str | None = None) -> None:
    snapshots = read_snapshots(history)
    with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=5) as db:
        for target in ([day] if day else snapshots):
            if target in snapshots and is_trading_day(date.fromisoformat(target)):
                write_json(history.parent / "watch" / f"{target}.json",
                           build_watch(db, snapshots, target), 0o644)


def refresh_watch_bars(database: Path, history: Path, day: str) -> dict | None:
    """Reuse the daily ingest for missing close rows, highest ladder first."""
    from .http import HttpClient
    from .pipeline.kline import run_kline
    from .store.db import Store

    snapshots = read_snapshots(history)
    ordered = [row["code"] for origin in reversed(_sessions(date.fromisoformat(day), 4))
               for row in _candidates(snapshots, origin) if re.fullmatch(r"[036][0-9]{5}", row["code"])]
    if not ordered:
        return None
    store = Store(database)
    try:
        needed = [f"stock:{code}" for code in dict.fromkeys(ordered)
                  if len(_bar(store.conn, code, _sessions(date.fromisoformat(day), 8))) < 8][:16]
        if not needed:
            return None
        http = HttpClient(min_interval=0.5, jitter=0.15, retries=1, timeout=5, daily_max_requests=20)
        return run_kline(store, http, symbols=needed, days=12, force=True, trade_date=day)
    finally:
        store.close()
