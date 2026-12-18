import json
import sqlite3
from pathlib import Path

import pytest

from tidewatch import report_data, report_studio
from tidewatch.render.publish import publish
from tidewatch.store.db import Store


@pytest.fixture
def report_inputs(tmp_path, monkeypatch):
    database = tmp_path / "data.db"
    store = Store(database)
    store.init_schema()
    history = tmp_path / "history"
    history.mkdir()
    for day in ("2026-12-04", "2026-12-07"):
        item = {"code": "000001", "ladder": 2, "name": "<script>测试甲</script>"}
        payload = {"version": 1, "date": day, "observed_at": f"{day}T18:00:00+08:00",
                   "phase": "close", "status": "ok", "source": "fixture",
                   "pools": {"up": [item], "break": [], "down": []}}
        (history / f"{day}.json").write_text(json.dumps(payload), encoding="utf-8")
    for code, name, alias in (("11", "测试原始营业部甲", "社区甲"), ("22", "测试原始营业部乙", "社区乙")):
        store.upsert_seat(operatedept_code=code, seat_name=name)
    for stock, code, side, amount in (("000001", "11", "buy", 10_000_000), ("000001", "22", "sell", 5_000_000),
                                      ("000002", "11", "buy", 1_000_000_000)):
        store.upsert_lhb_record(trade_date="2026-12-07", stock_code=stock, operatedept_code=code,
                                side=side, amount=amount, reason="测试口径", source_provider="fixture", input_hash="hash")
    store.conn.commit()
    store.close()
    monkeypatch.setattr(report_data, "_load_seat_meta", lambda: {
        "11": {"classification": "hot_money", "alias": "社区甲", "alias_source": "community"},
        "22": {"classification": "hot_money", "alias": "社区乙", "alias_source": "community"},
    })
    monkeypatch.setattr(report_data, "_load_stock_name_map", lambda: {})
    return database, history


def test_heat_rank_is_independent_from_net_and_alias_is_attributed(report_inputs):
    reports, raw = report_data.collect(*report_inputs, "2026-12-07")
    heat, mood, theme, ladder, flow = reports
    assert heat["rows"][0]["detail"] == "000001"
    assert heat["rows"][0]["cells"] == ("2", "2", "+0.05")
    assert heat["rows"][1]["label"] == "000002"
    assert heat["rows"][1]["detail"] == ""
    assert flow["rows"][0]["label"] == "社区甲"
    assert flow["rows"][0]["detail"] == "测试原始营业部甲"
    assert raw["seat_mapping"]["11"]["alias_source"] == "community"
    assert raw["lhb"][0]["input_hash"] == "hash"
    assert [row["label"] for row in mood["rows"]] == ["最高板", "连板晋级率", "封板率"]
    assert mood["rows"][-1]["cells"] == ("100.0%",)
    assert mood["metrics"] == [("涨停", "1"), ("炸板", "0"), ("跌停池", "0")]
    assert ladder["rows"][0]["cells"] == ("1",)
    assert theme["status"] == "missing"
    html = report_studio._render_html(heat, "2026-12-07", "2026-12-07 23:00:00", 1080, "research", "test")
    assert b"&lt;script&gt;" in html and b"<script>\xe6" not in html


def test_missing_and_stale_data_are_never_filled(report_inputs):
    db, history = report_inputs
    path = history / "2026-12-07.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["observed_at"] = "2026-12-04T18:00:00+08:00"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM lhb_record WHERE side='sell'")
    reports, _ = report_data.collect(db, history, "2026-12-07")
    assert reports[0]["rows"][0]["cells"][-1] == "—"
    assert [r["status"] for r in reports[1:]] == ["missing"] * 4


def test_dated_provider_names_are_kept_separate_from_seat_registry(report_inputs):
    db, history = report_inputs
    cache = db.parent / "raw"
    cache.mkdir()
    payload = {"url": "https://example.com/?reportName=RPT_BILLBOARD_DAILYDETAILSBUY"
                      "&filter=%28TRADE_DATE%3D%272026-12-07%27%29",
               "status": 200, "raw_hash": "raw",
               "text": json.dumps({"result": {"data": [
                   {"TRADE_DATE": "2026-12-07 00:00:00", "OPERATEDEPT_CODE": "11",
                    "OPERATEDEPT_NAME": "当日披露营业部", "SECURITY_CODE": "000001",
                    "SECURITY_NAME_ABBR": "当日证券名称"},
                   {"TRADE_DATE": "2026-12-04", "OPERATEDEPT_CODE": "11",
                    "OPERATEDEPT_NAME": "其他日期营业部"},
               ]}}, ensure_ascii=False)}
    (cache / "upstream.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    summary = {**payload, "url": payload["url"].replace("RPT_BILLBOARD_DAILYDETAILSBUY", "RPT_DAILYBILLBOARD_DETAILS"),
               "text": json.dumps({"result": {"data": [{"TRADE_DATE": "2026-12-07", "SECURITY_CODE": "000002",
                                                         "SECURITY_NAME_ABBR": "龙虎榜汇总证券名称"}]}})}
    (cache / "upstream-summary.json").write_text(json.dumps(summary), encoding="utf-8")
    reports, inputs = report_data.collect(db, history, "2026-12-07")
    assert reports[0]["rows"][0]["label"] == "当日证券名称"
    assert reports[0]["rows"][1]["label"] == "龙虎榜汇总证券名称"
    assert reports[-1]["rows"][0]["detail"] == "当日披露营业部"
    assert inputs["lhb"][0]["registry_seat_name"] == "测试原始营业部甲"
    assert inputs["lhb_responses"][0]["raw_hash"] == "raw"


def test_historical_names_and_verified_radar_ledger(report_inputs):
    database, history = report_inputs
    day = "2026-12-07"
    (history / f"{day}.json").rename(history / "unstamped.json")
    store = Store(database)
    pool_fields = dict(pct_chg=None, turnover=None, industry=None)
    store.upsert_limit_up(trade_date=day, stock_code="000001", pool_type="up", name="当天池名称",
                         ladder=2, amount=200, source_provider="eastmoney", input_hash="today", **pool_fields)
    store.upsert_limit_up(trade_date="2026-12-04", stock_code="000002", pool_type="strong", name="此前证券名称",
                         ladder=0, amount=100, source_provider="eastmoney", input_hash="previous", **pool_fields)
    store.upsert_limit_up(trade_date="2026-12-08", stock_code="000002", pool_type="strong", name="后来更名",
                         ladder=0, amount=100, source_provider="eastmoney", input_hash="future", **pool_fields)
    store.conn.execute("INSERT INTO run_ledger (run_id, task, trade_date, provider, started_at, finished_at, "
                       "status, row_count, schema_version) VALUES (?,?,?,?,?,?,?,?,?)",
                       ("radar", "radar", day, "eastmoney", day + "T17:59:00+08:00",
                        day + "T18:00:00+08:00", "success", 1, "em-pool-v2"))
    store.conn.commit()
    store.close()
    reports, inputs = report_data.collect(database, history, day)
    assert [row["label"] for row in reports[0]["rows"]] == ["当天池名称", "此前证券名称"]
    assert inputs["stock_name_sources"] == {"000001": "dated_radar", "000002": "limit_up:2026-12-04"}
    assert reports[1]["status"] == "ready"
    assert reports[1]["notes"] and not reports[1]["issues"]
    assert inputs["radar"]["raw"]["run"]["run_id"] == "radar"

    with sqlite3.connect(database) as db:
        db.execute("UPDATE run_ledger SET schema_version='em-pool-v1'")
    reports, _ = report_data.collect(database, history, day)
    assert reports[1]["status"] == "missing"


def test_static_publish_preserves_report_archive(tmp_path):
    build, live = tmp_path / "build", tmp_path / "live"
    build.mkdir()
    (build / "index.html").write_text("new")
    archive = live / "reports/2026-12-07/revision/sample.png"
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"archive")
    assert publish(build, live, min_pages=1)[0]
    assert archive.read_bytes() == b"archive"


def test_failed_regeneration_preserves_last_archive(report_inputs, tmp_path):
    db, history = report_inputs
    echarts = tmp_path / "echarts.min.js"
    echarts.write_text("fixture")
    options = dict(database=db, history=history, output=tmp_path / "public", archive=tmp_path / "private", echarts=echarts)

    def dummy(folder, variants):
        for item in variants:
            (folder / item["png"]).write_bytes(b"fixture")

    old = report_studio.generate("2026-12-07", **options, capture=dummy)
    assert len(old["variants"]) == 30

    def fail(folder, variants):
        raise RuntimeError("renderer down")

    with pytest.raises(RuntimeError):
        report_studio.generate("2026-12-07", **options, force=True, capture=fail)
    assert report_studio._read(options["output"] / "2026-12-07/manifest.json")["revision"] == old["revision"]
    assert report_studio._read(options["output"] / "jobs/2026-12-07.json")["status"] == "failed"
    assert (options["archive"] / "2026-12-07" / old["revision"] / "inputs.json").is_file()


def test_png_size_svg_and_layout(report_inputs, tmp_path):
    pytest.importorskip("playwright.sync_api")
    image = pytest.importorskip("PIL.Image")
    vendor = Path("data/report-runtime/node_modules/echarts/dist/echarts.min.js")
    if not vendor.is_file():
        pytest.skip("ECharts runtime has not been installed")
    output = tmp_path / "out"
    version = report_studio._setup_assets(output, vendor)
    report = report_data.collect(*report_inputs, "2026-12-07")[0][0]
    # Exercise full TOP20 and long Chinese labels in the tightest layout.
    report["rows"] *= 10
    report["rows"][0]["detail"] = "很长的中文营业部名称" * 6
    folder = output / "2026-12-07" / "sample"
    folder.mkdir(parents=True)
    variants = []
    for height in report_studio.HEIGHTS:
        stem = str(height)
        item = {"height": height, "html": stem + ".html", "png": stem + ".png"}
        (folder / item["html"]).write_bytes(report_studio._render_html(
            report, "2026-12-07", "2026-12-07 23:00:00", height, "social", version))
        variants.append(item)
    report_studio.screenshot_batch(folder, variants)
    for item in variants:
        with image.open(folder / item["png"]) as png:
            assert png.size == (1080, item["height"])
            assert png.getpixel((0, 0)) != png.getpixel((65, 500))


def test_money_normalizes_signed_near_zero_values():
    assert report_data._money(-100_000, signed=True) == "0.00"
    assert report_data._money(100_000, signed=True) == "0.00"
    assert report_data._money(-1_000_000, signed=True) == "-0.01"


def test_report_studio_toolbar_and_chart_presentation():
    assets = Path(report_studio.__file__).with_name("report_assets")
    studio_html = (assets / "studio.html").read_text(encoding="utf-8")
    studio_css = (assets / "studio.css").read_text(encoding="utf-8")
    poster_html = (assets / "poster.html").read_text(encoding="utf-8")
    poster_css = (assets / "poster.css").read_text(encoding="utf-8")
    poster_js = (assets / "poster.js").read_text(encoding="utf-8")

    assert 'class="studio-toolbar"' in studio_html
    assert 'id="state" role="status"' in studio_html
    assert "<h1>图报中心</h1>" in studio_html
    assert "Report Studio" not in studio_html
    assert 'id="jobs"' not in studio_html and "生成记录" not in studio_html
    studio_js = (assets / "studio.js").read_text(encoding="utf-8")
    assert "preview.src = base + variant.png" in studio_js
    assert 'name="height" value="1920" checked' in studio_html
    assert '手机竖屏' in studio_html
    assert studio_html.count('name="height"') == len(report_studio.HEIGHTS)
    assert 'get("preview-link").href = base + variant.html + "?studio-preview=1"' in studio_js
    assert 'get("jobs").querySelector' not in studio_js
    assert 'id="links" hidden' in studio_html
    assert "select:focus-visible" in studio_css and "var(--accent)" in studio_css
    assert "#download" in studio_css and "#preview-link" in studio_css
    assert 'data-report-key="{{ report.key }}"' in poster_html
    assert "REPORT STUDIO" not in poster_html
    assert "<footer>" in poster_html and "数据日期 {{ day }}" in poster_html
    assert 'data-report-key="seat-flows"' in poster_css
    assert "#poster.studio-preview footer{display:none}" in poster_css
    assert 'poster.classList.add("studio-preview")' in poster_js
    assert ".neutral{color:var(--muted)}" in poster_css
    assert "barMinHeight:6" in poster_js
    assert "borderRadius" in poster_js
    assert "label:{show:true" in poster_js
