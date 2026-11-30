"""渲染测试：页面产出 / hreflang / 双语 / 发布守门（§10.1 验收项 #6 / #10）。"""
from __future__ import annotations

import hashlib
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tidewatch.cli import cmd_render
from tidewatch.pipeline.sectors import run_sectors
from tidewatch.render.builder import SiteBuilder, _short_seat_name
from tidewatch.render.publish import count_pages, publish
from tidewatch.store.db import Store
from tests.helpers import kline_fake

TARGET = "2026-09-30"
CODES = ["881101", "881121", "881273"]


def _store_with_data(tmp: Path) -> Store:
    store = Store(tmp / "t.db")
    store.init_schema()
    run_sectors(store, kline_fake(), sector_codes=CODES,
                category="industry", target_date=TARGET)
    return store


class TestRender(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)
        self.store = _store_with_data(self.tmpdir)
        self.out = self.tmpdir / "dist.new"

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_page_count(self):
        res = SiteBuilder(self.store, self.out).build(TARGET)
        # 每语言：首页 + 板块列表 + 游资列表 + 资金雷达 + 个股列表 + 3 个板块详情 = 8；× 2 = 16
        self.assertEqual(res["pages"], 16)
        self.assertEqual(count_pages(self.out), 16)
        for p in ("index.html", "sectors/index.html", "sectors/881121/index.html",
                  "people/index.html", "radar/index.html", "stocks/index.html"):
            self.assertTrue((self.out / p).exists(), p)
            self.assertTrue((self.out / "en" / p).exists(), f"en/{p}")

    def test_historical_charts_exclude_later_prices(self):
        self.store.conn.execute("DELETE FROM kline WHERE symbol=?", ("sector:881121",))
        for day, price in (("2026-09-29", 10), (TARGET, 12), ("2026-10-09", 1)):
            self.store.upsert_kline(
                symbol="sector:881121", trade_date=day, open_=price, high=price,
                low=price, close=price, volume=1, amount=1,
                source_provider="fixture", input_hash=day,
            )
        builder = SiteBuilder(self.store, self.out)
        builder.build(TARGET)
        detail = (self.out / "sectors/881121/index.html").read_text(encoding="utf-8")
        self.assertEqual(detail.count('<rect class="bd '), 2)
        self.assertNotIn(">1.00</text>", detail)
        self.assertIn('class="spark up"', builder._spark_svg("sector:881121", TARGET))
        self.assertIn('class="spark down"',
                      builder._spark_svg("sector:881121", "2026-10-09"))

    def test_hreflang_and_canonical(self):
        SiteBuilder(self.store, self.out, base_url="https://example.cn").build(TARGET)
        h = (self.out / "en" / "sectors" / "881121" / "index.html").read_text(encoding="utf-8")
        # canonical 各自指向自己
        self.assertIn('rel="canonical" href="https://example.cn/en/sectors/881121/"', h)
        # 双向 hreflang（SEO 保留）
        self.assertIn('hreflang="zh-CN" href="https://example.cn/sectors/881121/"', h)
        self.assertIn('hreflang="en" href="https://example.cn/en/sectors/881121/"', h)

    def test_english_names(self):
        SiteBuilder(self.store, self.out).build(TARGET)
        zh = (self.out / "sectors" / "index.html").read_text(encoding="utf-8")
        en = (self.out / "en" / "sectors" / "index.html").read_text(encoding="utf-8")
        self.assertIn("半导体", zh)
        self.assertIn("Semiconductors", en)
        # 英文页不应出现中文板块名
        self.assertNotIn("半导体", en)

    def test_lang_switch_hidden_by_default(self):
        """语言切换按用户要求暂时屏蔽（hreflang 仍保留）。"""
        SiteBuilder(self.store, self.out).build(TARGET)
        zh = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('class="lang-switch"', zh)
        # 但 hreflang 仍在（不影响 SEO）
        self.assertIn('hreflang="en"', zh)

    def test_lang_switch_can_be_enabled(self):
        SiteBuilder(self.store, self.out, show_lang_switch=True).build(TARGET)
        zh = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="lang-switch" href="/en/"', zh)

    def test_nav_highlight_not_always_sectors(self):
        """导航高亮跟随当前页（之前硬编码高亮板块图谱）。"""
        SiteBuilder(self.store, self.out).build(TARGET)
        for path, expect in (("sectors/index.html", "sectors"),
                             ("people/index.html", "people"),
                             ("radar/index.html", "radar"),
                             ("stocks/index.html", "stocks")):
            html = (self.out / path).read_text(encoding="utf-8")
            self.assertIn(f'href="/{expect}/" class="active"', html, path)
            # 只有一个 active
            self.assertEqual(html.count('class="active"'), 1, path)

    def test_sort_script_included(self):
        SiteBuilder(self.store, self.out).build(TARGET)
        html = (self.out / "sectors" / "index.html").read_text(encoding="utf-8")
        self.assertRegex(html, r'/assets/sort\.[0-9a-f]{16}\.js')
        self.assertTrue((self.out / "assets" / "sort.js").exists())

    def test_versioned_assets_and_page_specific_scripts(self):
        SiteBuilder(self.store, self.out, base_path="/tidewatch").build(TARGET)
        for prefix in ("", "en"):
            html = (self.out / prefix / "sectors/index.html").read_text(encoding="utf-8")
            for name in ("style.css", "sort.js", "filter.js", "map.js"):
                stem, ext = name.split(".")
                content = (self.out / "assets" / name).read_bytes()
                digest = hashlib.sha256(content).hexdigest()[:16]
                versioned = f"{stem}.{digest}.{ext}"
                self.assertIn(f"/tidewatch/assets/{versioned}", html)
                self.assertEqual((self.out / "assets" / versioned).read_bytes(), content)
            home = (self.out / prefix / "index.html").read_text(encoding="utf-8")
            self.assertNotRegex(home, r'/assets/(sort|filter|map)\.')
            stocks = (self.out / prefix / "stocks/index.html").read_text(encoding="utf-8")
            self.assertNotRegex(stocks, r'/assets/map\.')

    def test_sector_table_scrolls_with_returns_first(self):
        SiteBuilder(self.store, self.out).build(TARGET)
        for prefix, label, columns in (
            ("", "板块图谱", ("名称", "当日", "5 日", "20 日")),
            ("en", "Sector Atlas", ("Sector", "1D", "5D", "20D")),
        ):
            html = (self.out / prefix / "sectors" / "index.html").read_text(encoding="utf-8")
            headers = "".join(f"<th>{column}</th>" for column in columns)
            self.assertIn(f'class="table-scroll" role="region" aria-label="{label}"', html)
            self.assertIn(f"<thead><tr>{headers}", html)

    def test_mobile_review_controls(self):
        self.store.upsert_limit_up(
            trade_date=TARGET, stock_code="600000", pool_type="up", name="Example",
            pct_chg=10, turnover=2, industry="Bank", ladder=3,
            amount=100, source_provider="fixture", input_hash="ladder",
        )
        self.store.conn.commit()
        SiteBuilder(self.store, self.out).build(TARGET)
        for prefix in ("", "en"):
            sectors = (self.out / prefix / "sectors/index.html").read_text(encoding="utf-8")
            self.assertIn('class="map-expand"', sectors)
            self.assertIn('aria-expanded="false"', sectors)
            self.assertIn('class="tb-group map-only"', sectors)
            self.assertIn('class="table-shell"', sectors)
            radar = (self.out / prefix / "radar/index.html").read_text(encoding="utf-8")
            self.assertIn('data-ladder-filter="3"', radar)
            self.assertIn('data-ladder="3"', radar)
            self.assertIn('data-filter-pool="up"', radar)
            stocks = (self.out / prefix / "stocks/index.html").read_text(encoding="utf-8")
            self.assertIn('class="ins-link empty-action"', stocks)

    def test_seat_short_name(self):
        self.assertEqual(_short_seat_name("华宝证券股份有限公司上海东大名路证券营业部"),
                         "华宝 · 上海东大名路")
        self.assertEqual(_short_seat_name("机构专用"), "机构专用")

    def test_sector_scope_label(self):
        """覆盖范围只计入目标日实际出数的板块。"""
        self.store.upsert_sector("885999", "名录中的板块", "concept")
        SiteBuilder(self.store, self.out).build(TARGET)
        html = (self.out / "sectors" / "index.html").read_text(encoding="utf-8")
        self.assertIn("覆盖范围", html)
        self.assertIn("行业板块 3", html)
        self.assertIn("概念板块 0", html)
        self.assertIn("共 3", html)
        self.assertNotIn("按资金净流入取前", html)

    def test_no_hardcoded_locale_in_template(self):
        """模板里不应出现硬编码中文（i18n 要求）。"""
        tpl_dir = Path("src/tidewatch/render/templates")
        if not tpl_dir.exists():
            self.skipTest("templates dir not found from cwd")
        for f in tpl_dir.glob("*.html"):
            txt = f.read_text(encoding="utf-8")
            cjk = re.findall(r"[\u4e00-\u9fff]+", txt)
            self.assertEqual(cjk, [], f"hardcoded CJK in {f.name}: {cjk[:5]}")


class TestPublishGuard(unittest.TestCase):
    def test_cli_refuses_empty_snapshot_and_preserves_live_site(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            final = root / "dist"
            final.mkdir()
            index = final / "index.html"
            index.write_text("live", encoding="utf-8")
            store = Store(root / "t.db")
            store.init_schema()
            args = SimpleNamespace(date=TARGET, lang="all", out="dist.new", publish=True)
            with patch("tidewatch.cli.resolve", side_effect=lambda path: root / path), \
                    patch("tidewatch.cli._build", return_value=(store, None, {})):
                self.assertEqual(cmd_render(args), 1)
            self.assertEqual(index.read_text(encoding="utf-8"), "live")
            self.assertFalse((root / "dist.new").exists())

    def test_cli_refuses_render_output_overlapping_live_site(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            with patch("tidewatch.cli.resolve", side_effect=lambda path: root / path), \
                    patch("tidewatch.cli._build") as build:
                for out in ("dist", "dist/inner", "."):
                    args = SimpleNamespace(date=TARGET, lang="all", out=out, publish=False)
                    self.assertEqual(cmd_render(args), 1)
                build.assert_not_called()

    def test_refuse_when_too_few_pages(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "new"
            d.mkdir()
            (d / "a.html").write_text("x", encoding="utf-8")
            ok, msg = publish(d, Path(t) / "dist", min_pages=6)
            self.assertFalse(ok)
            self.assertIn("refused", msg)
            # 原目录未被创建/替换
            self.assertFalse((Path(t) / "dist").exists())

    def test_publish_atomic(self):
        with tempfile.TemporaryDirectory() as t:
            new, final = Path(t) / "new", Path(t) / "dist"
            new.mkdir()
            for i in range(8):
                (new / f"{i}.html").write_text("x", encoding="utf-8")
            final.mkdir()
            (final / "old.html").write_text("old", encoding="utf-8")
            ok, msg = publish(new, final, min_pages=6)
            self.assertTrue(ok)
            self.assertEqual(count_pages(final), 8)
            self.assertFalse((final / "old.html").exists())

    def test_publish_preserves_versioned_assets(self):
        with tempfile.TemporaryDirectory() as t:
            new, final = Path(t) / "new", Path(t) / "dist"
            for d in (new, final):
                (d / "assets").mkdir(parents=True)
            old = final / "assets/style.0123456789abcdef.css"
            old.write_text("old", encoding="utf-8")
            (new / "assets/style.fedcba9876543210.css").write_text("new", encoding="utf-8")
            (new / "index.html").write_text("new", encoding="utf-8")
            inode = final.stat().st_ino
            ok, _ = publish(new, final, min_pages=1)
            self.assertTrue(ok)
            self.assertEqual(final.stat().st_ino, inode)
            self.assertEqual(old.read_text(encoding="utf-8"), "old")
            self.assertTrue((final / "assets/style.fedcba9876543210.css").exists())


if __name__ == "__main__":
    unittest.main()
