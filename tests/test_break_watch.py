import sqlite3
import unittest

from tidewatch.break_watch import build_watch


class TestBreakWatch(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE kline (symbol, trade_date, close, volume, source_provider)")
        self.db.executemany(
            "INSERT INTO kline VALUES (?, ?, ?, ?, ?)",
            [("stock:600001", d, close, volume, "daily")
             for d, close, volume in [("2026-11-30", 10, 100), ("2026-12-01", 10, 100),
                                      ("2026-12-02", 10, 100), ("2026-12-03", 11, 100),
                                      ("2026-12-04", 10.9, 200), ("2026-12-07", 11.99, 120)]],
        )
        previous = {
            "600001": {"code": "600001", "ladder": 3, "industry": "software"},
            "600002": {"code": "600002", "ladder": 2},
            "600003": {"code": "600003", "ladder": 2},
        }
        self.snapshots = {
            "2026-12-03": self.pools(up=previous),
            "2026-12-04": self.pools(up={"600003": {"code": "600003", "ladder": 3, "industry": "software"}}),
            "2026-12-07": self.pools(up={"600001": {"code": "600001", "ladder": 1}}),
        }

    @staticmethod
    def pools(**pools):
        return {k: pools.get(k, {}) for k in ("up", "break", "down")}

    def test_retains_break_and_does_not_read_future(self):
        day = build_watch(self.db, self.snapshots, "2026-12-04")
        rows = {r["code"]: r for r in day["rows"]}
        self.assertEqual(set(rows), {"600001", "600002"})
        self.assertEqual(rows["600001"]["status"], "watch")
        self.assertEqual(rows["600001"]["peers"], 1)
        self.assertIsNone(rows["600001"]["recovered"])
        self.assertEqual(rows["600002"]["status"], "unverified")
        self.assertIsNone(rows["600002"]["pct"])

    def test_market_holiday_and_missing_snapshot_are_not_imputed(self):
        rows = build_watch(self.db, self.snapshots, "2026-12-07")
        recovered = next(row for row in rows["rows"] if row["code"] == "600001")
        self.assertEqual(recovered["age"], 1)
        self.assertEqual(recovered["status"], "recovered")
        self.assertEqual(recovered["volume_ratio"], 0.6)
        self.assertIn("2026-12-02", rows["missing_dates"])
        del self.snapshots["2026-12-04"]
        self.assertEqual(build_watch(self.db, self.snapshots, "2026-12-07")["rows"], [])
