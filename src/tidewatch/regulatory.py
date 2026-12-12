"""Ordinary main-board regulatory estimates and point-in-time event evidence."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

ASSETS = Path(__file__).with_name("regulatory_assets")
RULES = json.loads((ASSETS / "rules.json").read_text(encoding="utf-8"))


def market_of(code: str, name: str) -> str | None:
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return None
    if name.strip().upper().startswith(("ST", "*ST", "SST", "S*ST", "N", "C", "退")) or "退市" in name:
        return None
    if code.startswith(("600", "601", "603", "605")):
        return "SH"
    if code.startswith(("000", "001", "002", "003")):
        return "SZ"
    return None


def rule_for(market: str, day: str) -> dict:
    date.fromisoformat(day)
    hits = [r for r in RULES if r["market"] == market and r["start"] <= day
            and (r["end"] is None or day < r["end"])]
    if len(hits) != 1:
        raise ValueError(f"无唯一适用规则：{market} {day}")
    return hits[0]


@dataclass(frozen=True)
class Session:
    day: str
    close: Decimal | None
    reference: Decimal | None
    index_close: Decimal | None
    index_reference: Decimal | None
    status: str = "unknown"
    turnover: Decimal | None = None
    estimated: bool = False

    def usable(self) -> bool:
        return self.status == "normal" and all(
            value is not None and value.is_finite() and value > 0
            for value in (self.close, self.reference, self.index_close, self.index_reference)
        )


def deviation(rows: list[Session]) -> Decimal:
    if not rows or not all(row.usable() for row in rows):
        raise ValueError("窗口包含缺失或不适用行情")
    with localcontext() as ctx:
        ctx.prec = 42
        # Linking daily price relatives preserves the exchange reference on ex-right days.
        stock = baseline = Decimal(1)
        for row in rows:
            stock *= row.close / row.reference
            baseline *= row.index_close / row.index_reference
        return ((stock - baseline) * 100).quantize(Decimal("0.000000000001"))


def evaluate(sessions: list[Session], rule: dict, events: list[dict]) -> dict:
    day = sessions[-1].day
    known = [e for e in events if e["published"] <= day and e["end"] <= day]
    # An issuer disclosure verifies that event, but gives no exchange reset timestamp.
    resets = [(e["end"], False) for e in known if e["kind"] == "resume"]
    windows = {}
    for size, (upper, lower) in rule["windows"].items():
        n = int(size)
        kind = "abnormal" if n == 3 else "severe"
        bounds = resets + [(e["published"], True) for e in known
                           if e["kind"] == kind and e["authority"] == "exchange" and e["published"] < day]
        usable = []
        for row in reversed(sessions):
            if row.day < rule["start"] or any(
                row.day < reset or (exclusive and row.day == reset) for reset, exclusive in bounds
            ):
                break
            if row.status in ("suspended", "no_limit") and usable:
                continue
            if not row.usable():
                break
            usable.insert(0, row)
            if len(usable) == n:
                break
        value = deviation(usable) if usable else None
        # Each rule specifies a maximum window. Compare suffixes ending today.
        candidates = [(value, usable[0].day)] if usable else []
        candidates += [(deviation(usable[i:]), usable[i].day) for i in range(1, len(usable))]
        closest = min(candidates, key=lambda item: min(upper - item[0], item[0] - lower), default=None)
        distance = min(upper - closest[0], closest[0] - lower) if closest else None
        windows[size] = {
            "value": str(value) if value is not None else None, "days": len(usable),
            "start": usable[0].day if usable else None, "estimated": any(r.estimated for r in usable),
            "distance": str(max(Decimal(0), distance)) if distance is not None else None,
            "hit": distance is not None and distance <= 0,
            "closest_start": closest[1] if closest else None,
            "closest_value": str(closest[0]) if closest else None,
            "reset_anchor": max(bounds, default=None),
            "upper": upper, "lower": lower,
        }

    recent, base, multiplier, minimum = rule["turnover"]
    rates = [row.turnover for row in sessions[-(recent + base):]
             if row.status == "normal" and row.day >= rule["start"]]
    turnover = None
    if windows["3"]["days"] == recent and len(rates) == (recent + base) and all(
        v is not None and v.is_finite() and v >= 0 for v in rates
    ):
        total = sum(rates[-recent:])
        prior = sum(rates[:base])
        ratio = total * base / (recent * prior) if prior > 0 else None
        turnover = {"total": str(total), "ratio": str(ratio) if ratio is not None else None,
                    "hit": ratio is not None and ratio >= multiplier and total >= minimum}

    count_bounds = resets + [(e["published"], True) for e in known
                             if e["kind"] == "severe" and e["authority"] == "exchange" and e["published"] < day]
    ten_days = {row.day for row in sessions[-10:] if row.day >= rule["start"] and not any(
        row.day < reset or (exclusive and row.day == reset) for reset, exclusive in count_bounds
    )}
    counts = {direction: len({e["end"] for e in known
                              if e["kind"] == "abnormal" and e["basis"] == "price"
                              and e["direction"] == direction and e["end"] in ten_days})
              for direction in ("up", "down")}
    serious = max(counts.values()) >= rule["same_direction"] or any(windows[n]["hit"] for n in ("10", "30"))
    distances = [Decimal(w["distance"]) for w in windows.values() if w["distance"] is not None]
    if serious:
        risk = "severe"
    elif windows["3"]["hit"] or (turnover and turnover["hit"]):
        risk = "abnormal"
    elif distances and min(distances) <= 3:
        risk = "near"
    elif any(windows[str(n)]["days"] < n for n in (3, 10, 30)):
        risk = "partial"
    else:
        risk = "below"
    return {"windows": windows, "turnover": turnover, "same_direction": counts,
            "count_threshold": rule["same_direction"], "risk": risk,
            "nearest": str(min(distances)) if distances else None}
