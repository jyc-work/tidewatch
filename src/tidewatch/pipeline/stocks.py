"""个股数据管道：全市场快照 → stock_daily。

数据源：东财 clist 批量（DESIGN §4.2，2026-10-05 实测 total≈5921）。
"""
from __future__ import annotations

import math
import re
import hashlib
import json
from datetime import date, datetime, time

from .. import calendar as cal
from ..datasource.eastmoney import EastmoneySource, StockQuote
from ..http import HttpClient, FetchError
from ..store.db import Store
from ..utils import TZ, get_logger, now_beijing
from .sectors import resolve_target_date

log = get_logger("pipeline.stocks")
SCHEMA_VERSION = "em-stock-v2"
ALGORITHM_VERSION = "stocks-v2"


def _hash(obj: object) -> str:
    blob = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def public_close(http: HttpClient, count: int) -> list[StockQuote]:
    """Sina amount ranking in yuan, verified against dated Tencent close quotes."""
    result = []
    previous = math.inf
    for offset in range(0, count, 100):
        ranking = http.get_with_fallback(
            ["money.finance.sina.com.cn"],
            "/quotes_service/api/json_v2.php/Market_Center.getHQNodeData",
            params=dict(node="hs_a", page=offset // 100 + 1, num=100, sort="amount", asc=0),
            headers={"Referer": "https://finance.sina.com.cn/"},
        )
        rows = ranking.json()
        needed = min(100, count - offset)
        if ranking.status != 200 or not isinstance(rows, list) or len(rows) < needed:
            raise ValueError("incomplete Sina ranking")
        rows = rows[:needed]
        symbols = [r["symbol"] for r in rows]
        if not all(re.fullmatch(r"(sh|sz|bj)[0-9]{6}", x) for x in symbols):
            raise ValueError("unexpected stock symbol")
        reply = http.get_with_fallback(
            ["qt.gtimg.cn"], "/q=" + ",".join(symbols),
            headers={"Referer": "https://finance.qq.com/"},
        )
        quotes = {k: v.split("~") for k, v in re.findall(r'v_([a-z]+[0-9]+)="([^"]*)";', reply.text)}
        if reply.status != 200 or set(quotes) != set(symbols):
            raise ValueError(f"incomplete Tencent page {offset // 100 + 1}: {len(quotes)}")
        for row in rows:
            fields = quotes[row["symbol"]]
            code = row["symbol"][2:]
            price, amount = float(row["trade"]), float(row["amount"])
            stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=TZ)
            if (fields[2] != code or row["code"] != code or price != float(fields[3])
                    or not 0 < amount <= previous or not 0 < price < math.inf
                    or not math.isclose(amount, float(fields[37])*10000, rel_tol=.005, abs_tol=10000)):
                raise ValueError(f"{code}: conflicting close or amount ({price}, {fields[3]}, {amount}, {fields[37]})")
            previous = amount
            metrics = [float(row[k]) for k in ("changepercent", "turnoverratio", "mktcap", "nmc")]
            if not all(map(math.isfinite, metrics)):
                raise ValueError(f"{code}: invalid metrics")
            pct, turnover, total, floating = metrics
            # Sina per has a different definition. Leave PE TTM unavailable.
            result.append(StockQuote(code, row["name"], price, pct, amount, turnover,
                                     None, float(row["pb"]) if row.get("pb") else None,
                                     total*10000, floating*10000, int(stamp.timestamp())))
    return result


def run_stocks(
    store: Store,
    http: HttpClient,
    *,
    trade_date: str | None = None,
    force: bool = False,
    max_stocks: int = 800,
) -> dict:
    """抓个股快照。

    `max_stocks=800`（默认）：按成交额降序只抓前 800（≈ 8 页）。
    **不要改成 None（全市场 60 页）**——实测会触发东财限流封 IP（DESIGN §4.7）。
    """
    provider = "eastmoney"
    target = resolve_target_date(trade_date)
    if not cal.is_trading_day(date.fromisoformat(target)):
        raise ValueError(f"target date {target} is not a trading day")

    if not force and store.is_done("stocks", target, ALGORITHM_VERSION):
        log.info("already done: stocks %s", target)
        return {"status": "skipped", "target": target, "written": 0}

    run_id = store.begin_run(
        "stocks", trade_date=target, provider=provider, algorithm_version=ALGORITHM_VERSION
    )
    src = EastmoneySource(http)
    written = 0
    try:
        schema = SCHEMA_VERSION
        try:
            quotes = src.all_stocks(max_stocks=max_stocks)
        except (FetchError, json.JSONDecodeError) as error:
            log.warning("Eastmoney unavailable (%s), verifying public close", type(error).__name__)
            store.finish_run(run_id, "failed", error_class=type(error).__name__, error_message=str(error)[:500])
            provider = "sina+tencent"
            schema = "sina-tencent-v1"
            run_id = store.begin_run("stocks", trade_date=target, provider=provider,
                                     algorithm_version=ALGORITHM_VERSION)
            quotes = public_close(http, max_stocks)
        if len({q.stock_code for q in quotes if q.stock_code}) != max_stocks:
            raise ValueError(f"incomplete stock snapshot for {target}: expected {max_stocks} unique codes")
        for q in quotes:
            updated = datetime.fromtimestamp(q.updated_at, TZ)
            if updated.date().isoformat() != target or updated.time() < time(15):
                raise ValueError(f"{q.stock_code}: quote updated at {updated}, expected {target} after close")
        avail = now_beijing().isoformat()
        with store.transaction():
            for q in quotes:
                if not q.stock_code:
                    continue
                store.upsert_stock_daily({
                    "stock_code": q.stock_code, "trade_date": target,
                    "name": q.name, "close": q.close, "pct_chg": q.pct_chg,
                    "turnover": q.turnover, "amount": q.amount,
                    "pe_ttm": q.pe_ttm, "pb": q.pb,
                    "total_mcap": q.total_mcap, "float_mcap": q.float_mcap,
                    "source_provider": provider, "available_at": avail,
                    "input_hash": _hash([target, q.stock_code, q.close, q.amount, q.updated_at]),
                    "algorithm_version": ALGORITHM_VERSION,
                })
                written += 1

        status = "success" if written else "failed"
        store.finish_run(
            run_id, status, domain=src.last_host if provider == 'eastmoney' else 'money.finance.sina.com.cn+qt.gtimg.cn', row_count=written,
            schema_version=schema,
            error_message=None if written else "no stock quotes",
        )
        log.info("stocks done: %d (target=%s)", written, target)
        return {"status": status, "target": target, "written": written}

    except Exception as exc:  # noqa: BLE001
        store.finish_run(run_id, "failed", error_class=type(exc).__name__,
                         error_message=str(exc)[:500])
        log.error("stocks failed: %s", exc)
        raise
