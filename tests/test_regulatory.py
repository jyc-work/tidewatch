from copy import deepcopy
import json
from decimal import Decimal
from pathlib import Path

from tidewatch.regulatory import ASSETS, Session, deviation, evaluate, market_of, rule_for
from tidewatch.regulatory_radar import archive, exchange_days, render
from tidewatch.regulatory_radar import build_sessions

D = Decimal


def series(day, count, stock="1.10", baseline="1"):
    return [Session(d, D(stock), D(1), D(baseline), D(1), "normal")
            for d in exchange_days(day, count)]


def test_rule_versions_and_market_boundaries():
    assert rule_for("SH", "2026-07-03")["id"] == "SSE-main-2023"
    assert rule_for("SH", "2026-07-06")["id"] == "SSE-main-2026"
    assert rule_for("SZ", "2026-07-06")["benchmark"] == "sz399107"
    assert rule_for("SH", "2026-07-06")["benchmark"] == "sh000002"
    assert market_of("600156", "华升股份") == "SH"
    assert market_of("002696", "百洋股份") == "SZ"
    assert market_of("000001", "*ST测试") is None
    assert market_of("688001", "科创板") is None
    assert exchange_days("2026-10-09", 3) == ["2026-09-30", "2026-10-08", "2026-10-09"]
    assert exchange_days("2026-05-06", 2) == ["2026-04-30", "2026-05-06"]


def test_compounded_stock_and_index_and_ex_right_reference():
    days = series("2026-07-09", 2)
    days[1] = Session(days[1].day, D("5.50"), D(5), D("1.03"), D(1), "normal")
    assert deviation(days) == D(18)
    # A separate daily price reference is authoritative even after an ex-right.
    days[1] = Session(days[1].day, D("5.50"), D(5), D(1), D(1), "normal")
    assert deviation(days) == D(21)
    rule = rule_for("SH", days[-1].day)
    assert evaluate(days, rule, [])["windows"]["3"]["hit"]


def test_threshold_inclusive_and_version_boundary():
    sessions = series("2026-07-08", 4, "1.20")
    sessions = [Session(r.day, D("1.20") if r.day == "2026-07-08" else D(1), D(1),
                        D(1), D(1), "normal") for r in sessions]
    result = evaluate(sessions, rule_for("SH", sessions[-1].day), [])
    assert result["windows"]["3"]["hit"]
    assert result["windows"]["3"]["distance"] == "0"
    assert result["windows"]["10"]["days"] == 3
    assert result["windows"]["10"]["start"] == "2026-07-06"


def test_point_in_time_reset_known_special_sessions_and_gap():
    days = series("2026-12-08", 7)
    rule = rule_for("SH", days[-1].day)
    event = dict(kind="abnormal", authority="exchange", published=days[-2].day,
                 end=days[-2].day, basis="price", direction="up")
    result = evaluate(days, rule, [event])
    assert result["windows"]["3"]["days"] == 1
    assert result["windows"]["10"]["days"] == 7
    assert result["same_direction"] == {"up": 1, "down": 0}
    future = dict(event, published="2026-12-09")
    assert evaluate(days, rule, [future])["windows"]["3"]["days"] == 3
    assert evaluate(days, rule, [dict(event, authority="issuer")])["windows"]["3"]["days"] == 3
    for status, expected in [("unknown", 1), ("suspended", 3), ("no_limit", 3), ("special", 1)]:
        interrupted = deepcopy(days)
        interrupted[-2] = Session(days[-2].day, None, None, None, None, status)
        assert evaluate(interrupted, rule, [])["windows"]["3"]["days"] == expected
    resumed = dict(event, kind="resume", published=days[-1].day, end=days[-1].day)
    assert evaluate(days, rule, [resumed])["windows"]["30"]["days"] == 1


def test_severe_windows_and_duplicate_same_direction_publications():
    days = series("2026-12-08", 30, "1")
    rule = rule_for("SZ", days[-1].day)
    pricing = series("2026-12-08", 30, "1.049")
    checks = evaluate(pricing, rule, [])
    assert not checks["windows"]["10"]["hit"]
    assert checks["windows"]["30"]["hit"]
    assert checks["risk"] == "severe"
    events = [dict(kind="abnormal", authority="issuer", published=row.day, end=row.day,
                   basis="price", direction="up") for row in days[-9:-1:2]]
    duplicated = [*events, dict(events[-1], authority="exchange")]
    checks = evaluate(days, rule, duplicated)
    assert checks["same_direction"]["up"] == 4
    assert checks["risk"] == "severe"
    assert evaluate(days, rule, duplicated[:-2])["risk"] == "below"


def test_shorter_severe_window_can_cross_when_full_window_does_not():
    days = series("2026-12-08", 10)
    days[:2] = [Session(row.day, D("0.90"), D(1), D(1), D(1), "normal") for row in days[:2]]
    window = evaluate(days, rule_for("SZ", days[-1].day), [])["windows"]["10"]
    assert D(window["value"]) < D(100) < D(window["closest_value"])
    assert window["closest_start"] == days[2].day
    assert window["hit"]


def test_turnover_conditions_and_archive_idempotence(tmp_path):
    days = series("2026-12-08", 8, "1")
    sessions = [Session(row.day, row.close, row.reference, row.index_close, row.index_reference,
                        "normal", D("0.25") if i < 5 else D("7.5"))
                for i, row in enumerate(days)]
    rule = rule_for("SZ", days[-1].day)
    result = evaluate(sessions, rule, [])
    assert result["turnover"] == {"total": "22.5", "ratio": "3E+1", "hit": True}
    assert result["risk"] == "abnormal"
    db = tmp_path / "event.sqlite3"
    events = archive(db, ASSETS / "notices.json")
    assert archive(db, ASSETS / "notices.json") == events
    assert {market_of(e["code"], e["name"]) for e in events} == {"SH", "SZ"}
    render(tmp_path / "dist", "2026-12-08", [], 0, events, [])
    assert "异动监管雷达" in (tmp_path / "dist/index.html").read_text(encoding="utf-8")
    assert (tmp_path / "dist/history/2026-12-08.json").exists()


def test_real_exchange_disclosures_reproduced_from_price_fixtures():
    cases = json.loads(Path(__file__).with_name("fixtures").joinpath(
        "regulatory_notice_replay.json").read_text(encoding="utf-8"))
    assert len(cases) == 6
    for e in cases:
        dates, stock, index = zip(*e["prices"])
        market = market_of(e["code"], e["name"])
        rule = rule_for(market, e["end"])
        assert len(e["stock_sha256"]) == len(e["index_sha256"]) == 64
        assert rule["benchmark"] == e["benchmark"]
        assert list(dates) == exchange_days(e["end"], len(dates))
        sessions = build_sessions(dates, {d: (D(p), None) for d, p in zip(dates, stock)},
                                  {d: D(p) for d, p in zip(dates, index)}, rule)
        assert sessions[0].day == e["start"]
        result = deviation(sessions)
        upper, lower = rule["windows"][str(e.get("window", 3))]
        assert result <= lower if e["direction"] == "down" else result >= upper
        if "official_value" in e:
            assert result.quantize(D("0.01")) == D(e["official_value"])


def test_real_exchange_disclosure_retains_event_day_and_resets_next_session():
    cases = json.loads(Path(__file__).with_name("fixtures").joinpath(
        "regulatory_notice_replay.json").read_text(encoding="utf-8"))
    notice = next(e for e in cases if e["code"] == "600156" and e["authority"] == "exchange")
    next_date = "2026-05-28"
    dates, stock, index = zip(*notice["prices"], [next_date, "10.160", "4298.007"])
    rule = rule_for("SH", next_date)
    sessions = build_sessions(dates, {d: (D(p), None) for d, p in zip(dates, stock)},
                              {d: D(p) for d, p in zip(dates, index)}, rule)
    on_event = evaluate(sessions[:-1], rule, [notice])["windows"]["3"]
    assert on_event["days"] == 3 and on_event["reset_anchor"] is None
    assert D(on_event["value"]).quantize(D("0.01")) == D("-24.48")
    following = evaluate(sessions, rule, [notice])
    assert following["windows"]["3"]["start"] == next_date
    assert D(following["windows"]["3"]["value"]).quantize(D("0.01")) == D("-0.51")
    assert following["windows"]["10"]["start"] == notice["start"]


def test_verified_qinghuangdao_resumption_uses_last_traded_close():
    notices = json.loads((ASSETS / "notices.json").read_text(encoding="utf-8"))
    notice = next(e for e in notices if e["code"] == "601326")
    days = exchange_days("2026-11-05", 17)
    prices = {"2026-10-20": (D("3.570"), None), "2026-11-04": (D("3.540"), None),
              "2026-11-05": (D("3.420"), None)}
    index = {"2026-11-03": D("3783.023"), "2026-11-04": D("3864.936"), "2026-11-05": D("3868.849")}
    rule = rule_for("SH", days[-1])
    before = build_sessions(days[:-2], prices, index, rule, events=[notice])
    assert before[-1].status == "unknown"
    sessions = build_sessions(days, prices, index, rule, events=[notice])
    assert sessions[-3].status == "suspended"
    assert sessions[-2].reference == D("3.570")
    assert sessions[-2].index_reference == D("3783.023")
    assert evaluate(sessions[:-1], rule, [notice])["windows"]["3"]["days"] == 1
    result = evaluate(sessions, rule, [notice])
    assert result["windows"]["30"]["days"] == 2
    assert result["windows"]["30"]["reset_anchor"] == ("2026-11-04", False)


def test_regulatory_render_includes_shared_navigation_risk_and_notice_tags(tmp_path):
    def window(value, days):
        return {
            "value": value, "days": days, "lower": -20, "upper": 20,
            "distance": "0.90", "closest_start": "2026-12-10",
            "closest_value": value, "reset_anchor": None,
        }

    row = {
        "code": "600000", "name": "测试样本", "market": "SH", "ladder": 2,
        "industry": "旅游及景区", "topics": [], "risk": "abnormal", "nearest": "0.90",
        "price": "12.34",
        "windows": {"3": window("19.10", 3), "10": window("18.20", 10), "30": window("17.30", 30)},
        "same_direction": {"up": 1, "down": 0},
        "rule": {"benchmark_name": "上证A股指数", "source": "https://www.sse.com.cn/", "id": "SSE-main-2026"},
        "turnover": None, "events": [], "today_notices": [],
    }
    archived = {
        "name": "测试严重异常", "code": "600000", "kind": "severe",
        "start": "2026-12-01", "end": "2026-12-03", "published": "2026-12-04",
        "authority": "issuer", "url": "https://static.sse.com.cn/example.pdf",
    }
    replayed = {
        "name": "测试异常", "kind": "abnormal", "start": "2026-12-01", "end": "2026-12-03",
        "rule": "SSE-main-2026", "result": "match", "value": "20.00",
        "url": "https://static.sse.com.cn/replay.pdf", "diagnostic": None,
    }
    out = tmp_path / "regulatory"
    render(out, "2026-12-12", [row], 1, [archived], [replayed])
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "/assets/site-ia.css" in html
    assert 'class="tw-subnav"' in html
    assert 'data-risk="abnormal"' in html
    assert "reg-tag--severe" in html
    assert "reg-tag--abnormal" in html
    assert "reg-tag--rule" in html
    assert "SSE-main-2026" in html
