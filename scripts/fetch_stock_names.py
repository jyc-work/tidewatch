"""从东方财富批量抓取股票名称，写入 mapping/stock_names.yaml。

用途：席位「相关个股」在 stock_daily / limit_up 缺失名称时兜底显示
（否则会回退成 6 位代码）。结果落盘、可入库、可追溯。

用法：
    python scripts/fetch_stock_names.py
"""
from __future__ import annotations

import pathlib
import sqlite3
import time

import requests
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "tidewatch.db"
OUT = ROOT / "mapping" / "stock_names.yaml"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")


def market(code: str) -> str:
    """东财 secid 市场前缀：沪=1，其余=0。"""
    return "1" if code.startswith(("6", "9", "5")) else "0"


def collect_codes() -> list[str]:
    if not DB.exists():
        raise SystemExit(f"DB 不存在：{DB}")
    conn = sqlite3.connect(DB)
    codes: set[str] = set()
    for table in ("lhb_record", "limit_up", "stock_daily"):
        try:
            for (sc,) in conn.execute(f"SELECT DISTINCT stock_code FROM {table}"):
                if sc:
                    codes.add(str(sc))
        except sqlite3.OperationalError:
            continue
    return sorted(codes)


def fetch_names(codes: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        secids = ",".join(f"{market(c)}.{c}" for c in batch)
        url = ("https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2"
               f"&secids={secids}&fields=f12,f14")
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=15,
                             proxies={"http": None, "https": None})
            data = (r.json() or {}).get("data") or {}
        except Exception as e:  # noqa: BLE001
            print(f"  ! batch {i} 失败: {type(e).__name__}")
            continue
        for it in data.get("diff") or []:
            code = str(it.get("f12") or "").strip()
            name = str(it.get("f14") or "").strip()
            if code and name:
                out[code] = name
        print(f"  {min(i + 50, len(codes))}/{len(codes)}")
        time.sleep(1.2)
    return out


def main() -> int:
    codes = collect_codes()
    print(f"待抓取股票数：{len(codes)}")
    got = fetch_names(codes)

    existing: dict[str, str] = {}
    if OUT.exists():
        data = yaml.safe_load(OUT.read_text(encoding="utf-8")) or {}
        existing = data.get("names") or {}
    existing.update(got)

    payload = {
        "meta": {
            "source": "eastmoney:push2/ulist.np",
            "generated": time.strftime("%Y-%m-%d"),
            "count": len(existing),
        },
        "names": dict(sorted(existing.items())),
    }
    OUT.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
                   encoding="utf-8")
    print(f"写入 {len(existing)} 条（本次新增 {len(got)}）-> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
