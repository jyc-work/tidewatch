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
    def test_backup_source_checks_close_and_provenance(self):
        from tidewatch.http import FetchError

        row = dict(symbol="sz000001", code="000001", name="test", trade=10,
                   amount=2000000, changepercent=1, turnoverratio=3, mktcap=90, nmc=80, pb=2)
        for stamp, price, amount, valid in (
            ("20261130150100", "10", "200", True),
            ("20261130145500", "10", "200", False),
            ("20261127150100", "10", "200", False),
            ("20261130150100", "11", "200", False),
            ("20261130150100", "10", "400", False),
        ):
            with self.subTest(stamp=stamp, price=price, amount=amount):
                store = Store(":memory:")
                self.addCleanup(store.close)
                store.init_schema()
                fields = [""] * 38
                fields[2], fields[3], fields[30], fields[37] = "000001", price, stamp, amount
                http = Mock()
                http.get_with_fallback.side_effect = [
                    FetchError("disconnected"),
                    Fetched("", "sina", 200, json.dumps([row]), 1),
                    Fetched("", "qq", 200, 'v_sz000001="' + "~".join(fields) + '";', 1),
                ]
                day = "2026-11-30"
                if valid:
                    run_stocks(store, http, trade_date=day, max_stocks=1)
                    result = store.top_stocks(day, 1)[0]
                    self.assertEqual(result["source_provider"], "sina+tencent")
                    self.assertEqual(result["total_mcap"], 900000)
                    self.assertIsNone(result["pe_ttm"])
                else:
                    with self.assertRaises(ValueError):
                        run_stocks(store, http, trade_date=day, max_stocks=1)
                    self.assertEqual(store.count_stock_daily(day), 0)
