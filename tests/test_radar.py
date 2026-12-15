"""资金雷达测试（离线，FakeHttp 造 push2ex 响应）。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tidewatch.pipeline.radar import run_radar
from tidewatch.render.builder import SiteBuilder
from tidewatch.store.db import Store
from tests.helpers import FakeFetched

TRADE_DATE = "2026-09-30"


class _PoolFakeHttp:
    """按 endpoint 返回对应池数据。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def get_with_fallback(self, hosts, path, *, params=None, headers=None):
        self.calls.append(path)
        if "getTopicZTPool" in path:
            tc, pool = 2, [
                {"c": "603127", "n": "昭衍新药", "p": 20200, "zdp": 10.0, "amount": 2647000000,
                 "ltsz": 1e10, "hs": 8.83, "lbc": 1, "fund": 1e8, "zbc": 0,
                 "fbt": 92500, "lbt": 101201, "hybk": "医疗服务"},
                {"c": "000678", "n": "襄阳轴承", "p": 1075, "zdp": 9.98, "amount": 1075000000,
                 "ltsz": 1e10, "hs": 19.65, "lbc": 4, "fund": 5e7, "zbc": 0, "hybk": "汽车零部件"},
            ]
        elif "getTopicZBPool" in path:
            tc, pool = 1, [
                {"c": "002262", "n": "恩华药业", "p": 22730, "zdp": 5.72, "amount": 670320320,
                 "ltsz": 2e10, "hs": 3.30, "zbc": 1, "fbt": 93102, "hybk": "化学制药"},
            ]
        elif "getTopicDTPool" in path:
            tc, pool = 1, [
                {"c": "600156", "n": "华升股份", "p": 7350, "zdp": -10.04, "amount": 314199664,
                 "ltsz": 3e9, "hs": 12.0, "hybk": "纺织制造"},
            ]
        else:  # getTopicQSPool
            tc, pool = 1, [
                {"c": "300746", "n": "汉嘉数智", "p": 14870, "zdp": -11.54, "amount": 344154896,
                 "ltsz": 3e9, "hs": 15.0, "hybk": "工程咨询"},
            ]
        body = json.dumps({"rc": 0, "data": {"qdate": int(params["date"]), "tc": tc, "pool": pool}},
                          ensure_ascii=False)
        return FakeFetched(body)


class TestRadar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.db")
        self.store.init_schema()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_run_radar(self):
        res = run_radar(self.store, _PoolFakeHttp(), trade_date=TRADE_DATE)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["by_pool"], {"up": 2, "break": 1, "down": 1, "strong": 1})
        self.assertEqual(res["written"], 5)
        self.assertEqual(self.store.count_limit_up(TRADE_DATE), 5)
        self.assertEqual(self.store.count_limit_up(TRADE_DATE, "up"), 2)

    def test_ladder_distribution(self):
        run_radar(self.store, _PoolFakeHttp(), trade_date=TRADE_DATE)
        rows = self.store.ladder_distribution(TRADE_DATE)
        got = {r["ladder"]: r["n"] for r in rows}
        # 1 板 1 只 + 4 板 1 只
        self.assertEqual(got, {4: 1, 1: 1})

    def test_fields_stored(self):
        run_radar(self.store, _PoolFakeHttp(), trade_date=TRADE_DATE)
        r = self.store.conn.execute(
            "SELECT name, pct_chg, turnover, industry, ladder, first_seal, "
            "last_seal, seal_fund, break_times FROM limit_up "
            "WHERE stock_code='603127' AND pool_type='up'"
        ).fetchone()
        self.assertEqual(r["name"], "昭衍新药")
        self.assertAlmostEqual(r["pct_chg"], 10.0)
        self.assertAlmostEqual(r["turnover"], 8.83)
        self.assertEqual(r["industry"], "医疗服务")
        self.assertEqual(r["ladder"], 1)
        self.assertEqual(tuple(r)[-4:], ("09:25:00", "10:12:01", 100_000_000, 0))
        broken = self.store.conn.execute(
            "SELECT first_seal, last_seal, seal_fund, break_times FROM limit_up "
            "WHERE pool_type='break'"
        ).fetchone()
        self.assertEqual(tuple(broken), ("09:31:02", None, None, 1))

    def test_idempotent(self):
        run_radar(self.store, _PoolFakeHttp(), trade_date=TRADE_DATE)
        res = run_radar(self.store, _PoolFakeHttp(), trade_date=TRADE_DATE)
        self.assertEqual(res["status"], "skipped")

    def test_wrong_source_date_does_not_replace_any_pool(self):
        class WrongDateHttp(_PoolFakeHttp):
            def get_with_fallback(self, hosts, path, *, params=None, headers=None):
                if "getTopicZTPool" in path:
                    params = {**params, "date": "20261202"}
                return super().get_with_fallback(hosts, path, params=params, headers=headers)

        run_radar(self.store, _PoolFakeHttp(), trade_date=TRADE_DATE)
        result = run_radar(self.store, WrongDateHttp(), trade_date=TRADE_DATE, force=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["written"], 0)
        self.assertEqual(self.store.count_limit_up(TRADE_DATE), 5)

    def test_render_radar(self):
        run_radar(self.store, _PoolFakeHttp(), trade_date=TRADE_DATE)
        out = Path(self.tmp.name) / "dist"
        self.store.conn.execute(
            "INSERT INTO radar_limit_down_check VALUES (?,?,?,?,?)",
            (TRADE_DATE, "17:25:59", 5184,
             '[{"code":"300663","name":"ST科蓝","close":"6.38"}]', "fixture"),
        )
        self.store.conn.commit()
        SiteBuilder(self.store, out).build(TRADE_DATE)
        self.assertTrue((out / "radar" / "index.html").exists())
        self.assertTrue((out / "en" / "radar" / "index.html").exists())
        html = (out / "radar" / "index.html").read_text(encoding="utf-8")
        self.assertIn("资金雷达", html)
        self.assertIn("昭衍新药", html)
        self.assertIn("连板梯队", html)
        self.assertIn('<time datetime="2026-09-30">2026-09-30</time>', html)
        self.assertIn("首封", html)
        self.assertIn("10:12:01", html)
        self.assertIn("<th>封单额(亿)</th>", html)
        self.assertIn("断板观察池", html)
        self.assertEqual(html.count("data-pagination"), 6)
        self.assertIn("交易日期", html)
        self.assertNotIn("已发布复盘快照", html)
        self.assertNotIn("数据来源", html)
        self.assertIn("ST科蓝", html)
        broken = html.split('id="radar-break"', 1)[1].split('id="radar-down"', 1)[0]
        self.assertIn("09:31:02", broken)
        self.assertNotIn("封单额", broken)

    def test_upgrade_preserves_existing_pool_rows(self):
        self.store.conn.executescript(
            "DROP TABLE limit_up;"
            "CREATE TABLE limit_up (trade_date TEXT, stock_code TEXT, "
            "pool_type TEXT, ladder INTEGER, amount REAL, source_provider TEXT, "
            "input_hash TEXT, PRIMARY KEY (trade_date, stock_code, pool_type));"
            "INSERT INTO limit_up VALUES ('2026-09-30','603127','up',1,1000,'eastmoney','old');"
        )
        self.store.init_schema()
        old = self.store.conn.execute(
            "SELECT stock_code, source_provider, first_seal, last_seal, "
            "seal_fund, break_times FROM limit_up"
        ).fetchone()
        self.assertEqual(tuple(old), ("603127", "eastmoney", None, None, None, None))

    def test_pool_sort_keys(self):
        """不同池用不同 sort 字段（用错会返回空，这是实测踩过的坑）。"""
        from tidewatch.datasource.eastmoney import _POOL_ENDPOINT

        self.assertEqual(_POOL_ENDPOINT["up"][1], "fbt:asc")
        self.assertEqual(_POOL_ENDPOINT["down"][1], "zdp:asc")
        self.assertNotEqual(_POOL_ENDPOINT["up"][1], _POOL_ENDPOINT["down"][1])


if __name__ == "__main__":
    unittest.main()
