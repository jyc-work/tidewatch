"""渲染层查询缓存 + 席位相关个股走势页（性能回归）。

覆盖：
    - seats.yaml 元信息 / i18n.flat 的缓存
    - 构建期 SQL 查询缓存（跨语言命中）
    - 席位「相关个股」显示名称、站内点击可看走势（无 stock_daily 也可）
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tidewatch.render.builder import SiteBuilder, _load_seat_meta
from tidewatch.render.i18n import I18n
from tidewatch.store.db import Store

TARGET = "2026-09-30"
SEAT = "10000000001"
STOCK = "600000"
SEAT_NAME = "测试证券北京某某路证券营业部"


def _store(tmp: Path) -> Store:
    store = Store(tmp / "t.db")
    store.init_schema()
    store.upsert_seat(operatedept_code=SEAT, seat_name=SEAT_NAME)
    for side, amt, h in (("buy", 1.2e8, "h1"), ("sell", 0.3e8, "h2")):
        store.upsert_lhb_record(
            trade_date=TARGET, stock_code=STOCK, operatedept_code=SEAT,
            side=side, amount=amt, reason="t", source_provider="test",
            input_hash=h,
        )
    # 席位相关个股不一定有 stock_daily 快照，用涨跌停池补名称/行情
    store.upsert_limit_up(
        trade_date=TARGET, stock_code=STOCK, pool_type="up", name="浦发银行",
        pct_chg=10.0, turnover=3.2, industry="银行", ladder=1,
        amount=5.0e8, source_provider="test", input_hash="h3",
    )
    store.conn.commit()
    return store


class TestRenderCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)
        self.store = _store(self.tmpdir)
        self.out = self.tmpdir / "dist"

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_seat_meta_lru_cached(self):
        self.assertIs(_load_seat_meta(), _load_seat_meta())

    def test_i18n_flat_cached(self):
        i = I18n("zh-CN")
        self.assertIs(i.flat, i.flat)

    def test_query_cache_hits_across_locales(self):
        b = SiteBuilder(self.store, self.out, base_path="")
        calls = 0
        uniq: set = set()
        orig = b._q

        def wrapped(sql, params=()):
            nonlocal calls
            calls += 1
            uniq.add((sql, params))
            return orig(sql, params)

        b._q = wrapped
        b.build(TARGET, ("zh-CN", "en"))

        self.assertGreater(calls, len(uniq), "跨语言应命中查询缓存")
        self.assertGreater(len(b._cache), 0)
        # 已不再逐股 get_stock 查询（旧实现热点）
        self.assertFalse(
            any("stock_code=? AND trade_date=?" in s for s, _ in uniq),
            "不应再有逐股查询",
        )

    def test_seat_related_stock_has_trend_page(self):
        SiteBuilder(self.store, self.out, base_path="").build(TARGET, ("zh-CN",))
        person = (self.out / "people" / SEAT / "index.html").read_text(encoding="utf-8")
        self.assertIn("浦发银行", person)             # 显示名称
        self.assertIn(f"/stocks/{STOCK}/", person)    # 点击为站内链接
        page = self.out / "stocks" / STOCK / "index.html"
        self.assertTrue(page.exists(), "席位相关个股应生成详情页")
        html = page.read_text(encoding="utf-8")
        self.assertIn("走势", html)   # 走势区块（自绘 K 线或无数据提示）


if __name__ == "__main__":
    unittest.main()
