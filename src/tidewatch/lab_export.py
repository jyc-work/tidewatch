"""Export only attributable public observations. Never import a trading client."""
import hashlib
import json
import sqlite3
import sys
from .lab_collect import ROOT, MAIN, eligible


def export():
    db = sqlite3.connect(f"file:{ROOT}/bars.sqlite?mode=ro", uri=True)
    db.execute("begin")
    sessions = [x for x, in db.execute("select day from sessions order by day")]
    days = []
    prices = {}
    for day, sha in db.execute("select day,digest from snapshot order by day"):
        raw = (ROOT / f"{day}.{sha}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError(day)
        d = json.loads(raw)
        groups = {}
        excluded = {}
        for kind in ("up", "break", "down"):
            rows = d["pools"].get(kind, [])
            selected = [r for r in rows if eligible(r)]
            excluded[kind] = len(rows) - len(selected)
            if any(MAIN.fullmatch(r["code"]) and not (r.get("name") or "").strip() for r in rows):
                raise ValueError("unknown security state " + day)
            groups[kind] = selected
        if {x["code"] for x in groups["up"]} & {x["code"] for x in groups["break"]}:
            raise ValueError("contradictory pools " + day)
        days.append(dict(date=day, sha=sha, observed=d.get("observed_at"), excluded=excluded,
                         up=groups["up"], failed=len(groups["break"]) if d["pools"].get("break") else None,
                         down=len(groups["down"]) if d["pools"].get("down") else None))
        for row in groups["up"] + groups["break"]:
            code = row["code"]
            if code not in prices:
                prices[code] = {k: v for k,*v in db.execute(
                    "select day,o,h,l,c from bar where code=? and source='sina' order by day", (code,))}
    return dict(schema=1, sources=["eastmoney","sina"], sessions=sessions, days=days, prices=prices)


if __name__ == "__main__":
    json.dump(export(),sys.stdout,allow_nan=False,separators=(",",":"))
