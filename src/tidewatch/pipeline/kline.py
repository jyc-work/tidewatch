"""K 线历史管道：为各列表页 sparkline / 迷你走势落库（symbol, trade_date, OHLC）。

symbol 约定：
    sector:881101  同花顺行业/概念指数
    stock:600000   东财日 K（前复权）

只抓最近 N 天、幂等覆盖；不追求全历史（控体积、控限流）。
"""
from __future__ import annotations

import hashlib
import json

from ..datasource.eastmoney import EastmoneySource
from ..datasource.sina import SinaSource
from ..datasource.ths import ThsSource
from ..http import HttpClient
from ..store.db import Store
from ..utils import get_logger
from .sectors import norm_date

log = get_logger("pipeline.kline")
ALGORITHM_VERSION = "kline-v1"


def _hash(obj: object) -> str:
    blob = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def run_kline(
    store: Store,
    http: HttpClient,
    *,
    symbols: list[str],
    days: int = 60,
    force: bool = False,
) -> dict:
    """抓取 symbols（'sector:881101' / 'stock:600000'）的最近 days 根日 K。"""
    run_id = store.begin_run("kline", provider="mixed",
                             algorithm_version=ALGORITHM_VERSION)
    ths = ThsSource(http)
    em = EastmoneySource(http)
    sina = SinaSource(http)
    written = 0
    skipped: list[tuple[str, str]] = []
    try:
        for symbol in symbols:
            kind, _, code = symbol.partition(":")
            # 幂等：已有足够 K 线就跳过（--force 可覆盖）
            if not force and store.count_kline(symbol) >= days:
                skipped.append((symbol, "cached"))
                continue
            try:
                if kind == "sector":
                    klines = ths.sector_kline(code)
                else:
                    # 个股用新浪（东财 push2his 易限流），失败再回退东财
                    try:
                        klines = sina.stock_kline(code, days=days)
                    except Exception:  # noqa: BLE001
                        klines = em.stock_kline(code, days=days)
            except Exception as exc:  # noqa: BLE001 - 单标的失败不中断整批
                skipped.append((symbol, f"fetch error: {str(exc)[:60]}"))
                continue
            if not klines:
                skipped.append((symbol, "empty"))
                continue
            # 每个标的一个事务：部分成功也保留，不因超时/失败全部回滚
            with store.transaction():
                for k in klines[-days:]:
                    store.upsert_kline(
                        symbol=symbol, trade_date=norm_date(k.date),
                        open_=k.open, high=k.high, low=k.low, close=k.close,
                        volume=k.volume, amount=k.amount,
                        source_provider="ths" if kind == "sector" else "sina",
                        input_hash=_hash([symbol, k.date, k.close]),
                    )
                    written += 1

        status = "success" if written else "failed"
        store.finish_run(run_id, status, row_count=written,
                         error_message=None if written else "no kline written")
        log.info("kline done: %d rows, %d skipped", written, len(skipped))
        return {"status": status, "written": written, "skipped": skipped}
    except Exception as exc:  # noqa: BLE001
        store.finish_run(run_id, "failed", error_class=type(exc).__name__,
                         error_message=str(exc)[:500])
        log.error("kline failed: %s", exc)
        raise
