import unittest
from unittest.mock import patch

from tidewatch.datasource.base import Kline
from tidewatch.pipeline.kline import run_kline
from tidewatch.store.db import Store


class TestKlineSnapshot(unittest.TestCase):
    def test_refreshes_stale_series_and_excludes_later_bars(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        store.init_schema()
        target = "2026-11-30"
        symbol = "stock:300308"
        dates = ("2026-11-26", "2026-11-27", target, "2026-12-01")
        for day in dates[:2]:
            store.upsert_kline(symbol=symbol, trade_date=day, open_=10, high=10, low=10,
                               close=10, volume=100, amount=1000, source_provider="test",
                               input_hash=day)
        with patch("tidewatch.pipeline.kline.SinaSource") as sina:
            sina.return_value.stock_kline.return_value = [
                Kline(day, 10, 10, 10, 10, 100, 1000) for day in dates
            ]
            result = run_kline(store, None, symbols=[symbol], days=2, trade_date=target)
        self.assertEqual(result["written"], 2)
        self.assertEqual(store.conn.execute("SELECT MAX(trade_date) FROM kline").fetchone()[0], target)
        self.assertEqual(store.conn.execute("SELECT source_provider FROM kline WHERE trade_date=?",
                                            (target,)).fetchone()[0], "sina")
