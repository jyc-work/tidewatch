import json
import sqlite3

from tidewatch.operations import audit
from tidewatch.render.publish import publish, plan, rollback
from tidewatch.store.db import Store
from tidewatch.sync_close import sync


def test_delta(tmp_path):
    src, dst = tmp_path / "stage", tmp_path / "live"
    src.mkdir()
    dst.mkdir()
    page = src / "index.html"
    page.write_text("one")
    assert publish(src, dst, min_pages=1)[0]
    assert plan(src, dst)["writes"] == []
    page.write_text("two")
    assert publish(src, dst, min_pages=1)[0]
    assert (
        next(tmp_path.glob(".releases-live/*/before/index.html")).read_text() == "one"
    )
    (src / "reports").mkdir()
    (src / "reports/index.html").write_text("wrong")
    assert not publish(src, dst, min_pages=1)[0]
    assert (dst / "index.html").read_text() == "two"
    revision = next(tmp_path.glob(".releases-live/*/before/index.html")).parents[1].name
    assert rollback(dst, revision)[0]
    assert (dst / "index.html").read_text() == "one"


def test_close_revision(tmp_path):
    day = "2026-12-14"
    store = Store(tmp_path / "data/tidewatch.db")
    store.init_schema()
    store.close()
    file = tmp_path / f"dist/radar/history/{day}.json"
    file.parent.mkdir(parents=True)
    row = dict(code="600001", name="example", ladder=1)
    doc = dict(
        date=day,
        observed_at=day + "T18:00:00+08:00",
        source="eastmoney",
        phase="close",
        status="ok",
        version=1,
        pools={"up": [row], "down": [], "break": [], "strong": []},
    )
    file.write_text(json.dumps(doc))
    assert sync(tmp_path)["candidates"] == [day]
    assert sync(tmp_path, True)["inserted"] == {day: 1}
    assert not sync(tmp_path, True)["inserted"]
    assert not audit(day, tmp_path, True)["issues"]
    row["code"] = "600002"
    file.write_text(json.dumps(doc))
    assert "up_difference" in audit(day, tmp_path, True)["issues"]
    with sqlite3.connect(tmp_path / "data/evidence/registry.sqlite") as db:
        versions = db.execute(
            "select digest,previous from revision order by rowid"
        ).fetchall()
    assert len(versions) == 2 and versions[1][1] == versions[0][0]


def test_daily_cache(tmp_path):
    from tidewatch.http import HttpClient, Fetched
    from tidewatch.datasource.sina import SinaSource
    from unittest.mock import patch

    bars = [
        dict(day=f"2026-12-0{i}", open=10, close=10, high=10, low=10) for i in (1, 2)
    ]
    with patch.object(
        HttpClient,
        "_one",
        return_value=Fetched("url", "host", 200, json.dumps(bars), 1),
    ) as call:
        SinaSource(HttpClient(daily_cache=tmp_path)).stock_kline("600001", 2)
        second = HttpClient(daily_cache=tmp_path)
        assert SinaSource(second).stock_kline("600001", 1)[0].date == "2026-12-02"
        assert call.call_count == 1 and second.daily_hits == 1
        SinaSource(second).stock_kline("600002", 1)
        assert call.call_count == 2
