import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from tidewatch.radar_live import check_down, has_good_close, market_phase, request_allowance, write_json


class TestRadarLive(unittest.TestCase):
    def test_close_requests_have_reserved_capacity(self):
        self.assertEqual(request_allowance("intraday", 573), 3)
        self.assertEqual(request_allowance("intraday", 576), 0)
        self.assertEqual([request_allowance("close", used) for used in (576, 584, 592, 600)],
                         [8, 8, 8, 0])

    def test_only_current_successful_close_is_retained(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "live.json"
            day = "2026-12-03"
            self.assertFalse(has_good_close(path, day))
            write_json(path, {"date": day, "phase": "intraday", "status": "ok"}, 0o644)
            self.assertFalse(has_good_close(path, day))
            write_json(path, {"date": day, "phase": "close", "status": "ok"}, 0o644)
            self.assertTrue(has_good_close(path, day))
            self.assertFalse(has_good_close(path, "2026-12-04"))

    def test_sessions_and_manual_close(self):
        def phase(clock, manual=False):
            return market_phase(datetime.fromisoformat(f"2026-12-02T{clock}+08:00"), manual)

        self.assertIsNone(phase("09:28:00"))
        self.assertEqual(phase("09:30:00"), "intraday")
        self.assertIsNone(phase("09:34:00"))
        self.assertEqual(phase("09:36:00"), "intraday")
        self.assertIsNone(phase("12:00:00"))
        self.assertEqual(phase("15:36:00"), "close")
        self.assertEqual(phase("18:00:00"), "close")
        self.assertIsNone(phase("17:00:00"))
        self.assertEqual(phase("17:00:00", True), "close")

    def test_shortlist_disregards_stale_and_wrong_date_quotes(self):
        def row(symbol, stamp, price):
            fields = [""] * 49
            for index, value in {2: symbol[2:], 3: price, 4: "7.97",
                                 6: "120", 30: stamp, 48: "6.38"}.items():
                fields[index] = value
            return f'v_{symbol}="{"~".join(fields)}";'

        symbols = ("sz300663", "sz300044", "sh600156", "sz000826")
        rank = Mock(status=200)
        rank.json.return_value = [{"symbol": symbol, "name": symbol} for symbol in symbols]
        quotes = Mock(status=200, text="\n".join(row(symbol, stamp, price)
                      for symbol, stamp, price in zip(symbols,
                          ("20261202140017", "20261202135930", "20261201140017", "20261202140016"),
                          ("6.38", "6.38", "6.38", "6.55"))))
        client = Mock()
        client.get_with_fallback.side_effect = (rank, quotes)
        with patch("tidewatch.radar_live.now_beijing",
                   return_value=datetime.fromisoformat("2026-12-02T14:00:20+08:00")):
            result = check_down(client, "2026-12-02", "intraday")
        self.assertEqual((result["candidates"], result["eligible"]), (4, 2))
        self.assertEqual([item["code"] for item in result["hits"]], ["300663"])
