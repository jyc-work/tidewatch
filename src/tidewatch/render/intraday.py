"""Read local daily-review observations for a single Tidewatch snapshot."""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

from ..utils import get_logger

log = get_logger("render.intraday")
_SYMBOL = re.compile(r"(?:sh6|sz[03])[0-9]{5}")


def read_intraday(directory: str, trade_date: str) -> dict | None:
    if not directory:
        return None
    events = {}
    sessions = 0
    observed = set()
    for path in sorted(Path(directory).glob(f"{trade_date}-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["trade_date"] != trade_date or data["source"] != "tencent":
                continue
            items = data["events"]
            evaluated = {
                window: {code for code in data["evaluated"][str(window)]
                         if isinstance(code, str) and _SYMBOL.fullmatch(code)}
                for window in (60, 180)
            }
            if not isinstance(items, list):
                raise ValueError("events must be a list")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("盘中异动文件无法读取 %s: %s", path, exc)
            continue
        sessions += 1
        observed.update(*evaluated.values())
        for item in items:
            try:
                symbol = item["symbol"]
                seconds = item["seconds"]
                stamp = datetime.fromisoformat(item["quote_time"])
                rise = float(item["rise_pct"])
                amount = float(item["amount_yuan"])
                if (seconds not in evaluated or symbol not in evaluated[seconds]
                        or stamp.date().isoformat() != trade_date
                        or stamp.utcoffset() != timedelta(hours=8)
                        or not math.isfinite(rise) or rise <= 0
                        or not math.isfinite(amount) or amount < 0):
                    continue
            except (ValueError, KeyError, TypeError, OverflowError):
                continue
            key = symbol, seconds
            if key not in events or rise > events[key]["rise"]:
                events[key] = {"code": symbol[2:], "minutes": seconds // 60,
                               "time": stamp.strftime("%H:%M:%S"), "rise": rise,
                               "amount": amount}
    if not sessions:
        return None
    rows = sorted(events.values(), key=lambda row: (row["time"], row["code"], row["minutes"]))
    return {"sessions": sessions, "observed": len(observed), "events": rows}
