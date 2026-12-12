import csv
import json

import pytest

from tidewatch import research_lab as lab
from tidewatch.render.publish import publish


def event(board, next_day="20261208", flag="否", pause="否"):
    return {"所属板块": "主板", "是否ST": "否", "板序": str(board),
            "入场收盘价": "10", "涨停价": "10", "T1日期": next_day, "T1是否涨停": flag,
            "T1是否停牌": pause, "T1开盘": "10", "T1收盘": "9.5",
            "T1最高": "10", "T1最低": "9"}


def test_outcome_join_and_historical_boundary():
    day, next_day = "2026-12-07", "2026-12-08"
    events = {(day, "A"): event(2), (day, "B"): event(4, flag="是"),
              (day, "C"): event(2, pause="是"), (day, "D"): event(1, next_day=""),
              (next_day, "B"): event(5, next_day="")}
    protocol = {"start": day, "end": next_day, "draws": 10, "seed": 7}
    result = list(lab.sample_events(events, {day: next_day}, protocol))
    assert [r["status"] for r in result] == ["evaluated", "evaluated", "suspended", "no_followup", "no_followup"]
    summary = lab.analyze(result, protocol)
    assert summary["groups"]["2"]["failed_tail_rate"] == 1
    assert summary["groups"]["4"]["promotion_rate"] == 1
    assert summary["primary"]["status"] == "insufficient"
    events[(day, "A")]["T1是否涨停"] = "是"
    with pytest.raises(ValueError, match="disagrees"):
        list(lab.sample_events(events, {day: next_day}, protocol))


def test_fixed_seed_comparison_uses_aligned_signal_days():
    sample = [{"date": str(day), "board": board, "status": "evaluated", "promoted": board >= 4}
              for day in range(40) for board in (2, 4)]
    answer = lab._comparison(sample, 100, 55)
    assert answer == lab._comparison(sample, 100, 55)
    assert answer["ci95"] == [1.0, 1.0]
    assert answer["dates"] == 40


def test_source_hash_fails_closed(tmp_path):
    fake = tmp_path / "1.csv"
    fake.write_text("changed", encoding="utf-8")
    protocol = {"sources": [{"file": f"{n}.csv", "sha256": "x", "rows": 0} for n in range(1, 9)]}
    with pytest.raises(ValueError, match="hash mismatch"):
        lab.read_sources(tmp_path, protocol)


def test_archive_has_verified_artifacts(tmp_path):
    source = tmp_path / "inputs"
    source.mkdir()
    specs = []
    for board in range(1, 9):
        path = source / f"{board}.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=sorted(lab.FIELDS))
            writer.writeheader()
            writer.writerow({**event(board, next_day=""), "事件日期": "20261207", "股票代码": str(board)})
        specs.append({"file": path.name, "rows": 1, "sha256": lab._hash(path)})
    protocol = tmp_path / "protocol.json"
    protocol.write_text(json.dumps({"schema": 1, "version": 1, "study_id": "TW-LAB-001", "title": "QA",
                                    "start": "2026-12-07", "end": "2026-12-08", "dataset": "test",
                                    "draws": 2, "seed": 3, "sources": specs}), encoding="utf-8")
    result = lab.generate(source, protocol, tmp_path / "private")
    assert lab.generate(source, protocol, tmp_path / "private") == result
    manifest = json.loads((result / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["visibility"] == "private"
    assert (result / "sample.csv.gz").stat().st_size > 0
    (result / "index.html").write_text("damaged", encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        lab.generate(source, protocol, tmp_path / "private")


def test_site_publish_keeps_radar_watch(tmp_path):
    build = tmp_path / "new"
    build.mkdir()
    (build / "index.html").write_text("new", encoding="utf-8")
    live = tmp_path / "live"
    watch = live / "radar/watch/2026-12-07.json"
    watch.parent.mkdir(parents=True)
    watch.write_text("{}", encoding="utf-8")
    assert publish(build, live, min_pages=1)[0]
    assert watch.read_text(encoding="utf-8") == "{}"
