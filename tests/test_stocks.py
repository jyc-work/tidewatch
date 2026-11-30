from __future__ import annotations

import json
import unittest
from datetime import datetime
from unittest.mock import Mock

from tidewatch.http import Fetched
from tidewatch.pipeline.stocks import run_stocks
from tidewatch.store.db import Store
from tidewatch.utils import TZ


class TestStocks(unittest.TestCase):
    def test_requires_complete_snapshot_from_the_target_close(self):
        target = "2026-11-30"
        for actual, pages, expected_error in (
            (target + "T15:30:00", 2, None),
            (target + "T14:30:00", 2, "expected .* after close"),
            ("2026-11-27T15:30:00", 2, "expected .* after close"),
            (target + "T15:30:00", 1, "incomplete stock snapshot"),
        ):
            with self.subTest(actual=actual, pages=pages):
                store = Store(":memory:")
                self.addCleanup(store.close)
                store.init_schema()
                timestamp = int(datetime.fromisoformat(actual).replace(tzinfo=TZ).timestamp())
                rows = [
                    {"f12": code, "f14": code, "f2": 10, "f6": amount, "f124": timestamp}
                    for code, amount in (("600001", 200), ("600002", 100))
                ]
                response = json.dumps({"data": {"total": pages, "diff": rows[:pages]}})
                http = Mock()
                http.get_with_fallback.return_value = Fetched("", "push2.eastmoney.com", 200, response, 1)
                if expected_error:
                    with self.assertRaisesRegex(ValueError, expected_error):
                        run_stocks(store, http, trade_date=target, max_stocks=2)
                    self.assertEqual(store.count_stock_daily(target), 0)
                else:
                    result = run_stocks(store, http, trade_date=target, max_stocks=2)
                    self.assertEqual(result["written"], 2)
                    self.assertEqual([r["amount"] for r in store.top_stocks(target, 2)], [200, 100])
