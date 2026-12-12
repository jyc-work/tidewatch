"""Date-scoped data adapters for Report Studio. No provider requests."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .calendar import prev_trading_day
from .render.builder import _load_seat_meta, _load_stock_name_map, _short_seat_name
from .utils import TZ

YI = 100_000_000
CODE = re.compile(r"\d{6}")
DISCLAIMER = "席位净额 = 已披露买入额 − 已披露卖出额；不等于个股全市场资金净流入。"


def _num(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _money(value, signed=False):
    if value is None:
        return "—"
    scaled = value / YI
    if abs(scaled) < 0.005:
        return "0.00"
    return format(scaled, "+.2f" if signed else ".2f")


def _percent(value):
    return "—" if value is None else f"{value:+.2%}"


def _row(label, detail, *values):
    return {"label": label, "detail": detail, "cells": values}


def _report(key, title, subtitle, columns, rows, source, method, *, chart=(), issues=(), metrics=()):
    return dict(key=key, title=title, subtitle=subtitle, columns=columns, rows=rows,
                source=source, method=method, chart=list(chart), issues=list(issues), metrics=list(metrics),
                status="missing" if not rows and not any(v != "—" for _, v in metrics)
                else "partial" if issues else "ready")


def _load_radar(folder, day):
    try:
        payload = json.loads((folder / f"{day}.json").read_text(encoding="utf-8"))
        stamp = datetime.fromisoformat(payload["observed_at"])
        if stamp.tzinfo is None:
            return None
        stamp = stamp.astimezone(TZ)
        if (payload["version"] != 1 or payload["date"] != day or payload["phase"] != "close"
                or payload["status"] != "ok" or stamp.date().isoformat() != day or stamp.hour < 15):
            return None
        pools = {}
        for kind in ("up", "break", "down"):
            rows = payload["pools"][kind]
            by_code = {row["code"]: row for row in rows}
            if len(rows) != len(by_code) or any(not CODE.fullmatch(code) for code in by_code):
                return None
            pools[kind] = by_code
        if pools["up"].keys() & (pools["break"].keys() | pools["down"].keys()):
            return None
        return dict(pools=pools, raw=payload)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _lhb_cache(raw_dir, day):
    """Read date-matched upstream responses already retained by HttpClient."""
    envelopes, seat_names, stock_names = [], defaultdict(set), defaultdict(set)
    for path in sorted(raw_dir.glob("*.json")):
        try:
            with path.open("rb") as stream:
                head = stream.read(512)
                if day.encode() not in head or b"RPT_BILLBOARD_DAILYDETAILS" not in head:
                    continue
                stream.seek(0)
                cached = json.load(stream)
            params = parse_qs(urlsplit(cached["url"]).query)
            if (params.get("reportName") not in (["RPT_BILLBOARD_DAILYDETAILSBUY"], ["RPT_BILLBOARD_DAILYDETAILSSELL"])
                    or params.get("filter") != [f"(TRADE_DATE='{day}')"] or cached["status"] != 200):
                continue
            rows = (json.loads(cached["text"]).get("result") or {}).get("data") or []
            envelopes.append(cached)
            for row in rows:
                if str(row.get("TRADE_DATE", ""))[:10] != day:
                    continue
                seat, name = row.get("OPERATEDEPT_CODE"), row.get("OPERATEDEPT_NAME")
                if seat and name:
                    seat_names[str(seat)].add(name)
                code, stock = row.get("SECURITY_CODE"), row.get("SECURITY_NAME_ABBR")
                if code and stock:
                    stock_names[str(code)].add(stock)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return (envelopes, {k: next(iter(v)) for k, v in seat_names.items() if len(v) == 1},
            {k: next(iter(v)) for k, v in stock_names.items() if len(v) == 1})


def _seat_reports(raw, names, mappings):
    usable, issues = [], []
    for row in raw:
        if (row["side"] in ("buy", "sell") and CODE.fullmatch(row["stock_code"])
                and _num(row["amount"]) is not None and row["amount"] >= 0):
            usable.append(row)
        else:
            issues.append("存在金额、方向或证券代码异常的记录，已从汇总排除。")
    issues = list(dict.fromkeys(issues))
    sides = {r["side"] for r in usable}
    complete = sides == {"buy", "sell"}
    if not complete:
        issues.append("当日龙虎榜买入或卖出侧缺失，无法确认净额。")
    providers = "、".join(sorted({row["source_provider"] for row in usable})) or "龙虎榜（当日数据缺失）"
    by_stock = defaultdict(list)
    by_seat = defaultdict(list)
    codes = set()
    for row in usable:
        code = row["operatedept_code"]
        meta = mappings.get(code, {})
        if meta.get("classification") != "hot_money" or not row["seat_name"] or row["seat_name"] == "自然人":
            continue
        codes.add(code)
        by_stock[row["stock_code"]].append(row)
        by_seat[code].append(row)
    if not codes:
        issues.append("当日无可用于统计的游资席位映射记录。")

    def totals(records):
        buy = sum(r["amount"] for r in records if r["side"] == "buy")
        sell = sum(r["amount"] for r in records if r["side"] == "sell")
        return buy, sell, buy - sell

    ranking = sorted(by_stock.items(), key=lambda x: (-len({r["operatedept_code"] for r in x[1]}),
                     -len(x[1]), x[0]))[:20]
    heat_rows, heat_chart = [], []
    for code, records in ranking:
        hits = len({r["operatedept_code"] for r in records})
        mapped_name = str(names.get(code) or "").strip()
        known_name = mapped_name and mapped_name != code and mapped_name not in {"名称未收录", "未知", "未知证券"}
        name = mapped_name if known_name else code
        heat_rows.append(_row(name, code if known_name else "", str(hits), str(len(records)),
                              _money(totals(records)[2] if complete else None, True)))
        heat_chart.append((name, hits))
    heat = _report("lhb-top20", "游资龙虎榜 TOP20", "按覆盖席位数排名",
                   ("证券", "席位数", "披露记录", "席位净额(亿元)"), heat_rows, providers,
                   "覆盖席位数为去重营业部代码数，同分按披露记录数、证券代码排序。"
                   "仅统计现有映射标记为游资的席位。"+DISCLAIMER,
                   chart=heat_chart[:5], issues=issues)
    net_rank = sorted(by_seat.items(), key=lambda x: (-totals(x[1])[2], x[0]))[:20] if complete else []
    flow_rows, flow_chart = [], []
    for code, records in net_rank:
        buy, sell, net = totals(records)
        full_name = records[0]["seat_name"]
        alias = (mappings[code].get("alias") or "").strip()
        display_name = alias or _short_seat_name(full_name)
        chart_value = net / YI
        flow_rows.append(_row(display_name, full_name, _money(buy), _money(sell), _money(net, True)))
        flow_chart.append((display_name, 0.0 if abs(chart_value) < 0.005 else round(chart_value, 4)))
    flow = _report("seat-flows", "游资席位资金动向", "按披露席位净额由高到低",
                   ("游资席位", "买入(亿元)", "卖出(亿元)", "净额(亿元)"), flow_rows,
                   providers + " · 观潮席位映射", "营业部按原始代码汇总。主标题优先采用社区别名或规范简称，"
                   "副标题保留当日披露的完整营业部名称。" + DISCLAIMER,
                   chart=flow_chart[:5], issues=issues)
    return heat, flow, {code: mappings[code] for code in sorted(codes)}


def _market_reports(radar, prior):
    source = "资金雷达 · 东财收盘快照"
    if radar is None:
        issue = ["当日经过时点核验的收盘快照缺失。"]
        mood = _report("market-mood", "市场情绪日报", "涨跌停与接力表现", (), [], source, "", issues=issue)
        ladder = _report("limit-ladder", "涨停连板梯队", "按连续封板高度", (), [], source, "", issues=issue)
        return mood, ladder
    pools = radar["pools"]
    up = pools["up"]
    known = {code: row for code, row in up.items()
             if type(row.get("ladder")) is int and row["ladder"] >= 1}
    counts = Counter(row["ladder"] for row in known.values())
    gaps = [f"{len(up) - len(known)} 只涨停股缺连板高度。"] if len(up) != len(known) else []
    ladder_rows = []
    for height, count in sorted(counts.items(), reverse=True):
        members = sorted(((code, row) for code, row in known.items() if row["ladder"] == height),
                         key=lambda x: (x[1].get("first_seal") or "99", x[0]))
        sample = "、".join(row.get("name") or code for code, row in members[:4])
        if count > 4:
            sample += f" 等 {count} 只"
        ladder_rows.append(_row(f"{height} 板", sample, str(count)))
    ladder = _report("limit-ladder", "涨停连板梯队", "按连续封板高度",
                     ("连板高度与代表股", "家数"), ladder_rows, source,
                     "按收盘涨停池连板高度分组。每档最多列前四只，按首封时间及代码排序。",
                     chart=[(f"{h} 板", n) for h, n in sorted(counts.items(), reverse=True)[:7]],
                     issues=gaps, metrics=(("收盘涨停", str(len(up))), ("最高板", str(max(counts)) if counts else "—")))
    metrics = [("涨停", str(len(up))), ("炸板", str(len(pools["break"]))),
               ("跌停池", str(len(pools["down"])))]
    prior_known = ({code for code, row in prior["pools"]["up"].items() if (
        type(row.get("ladder")) is int and row["ladder"] >= 2)} if prior else set())
    prior_complete = prior and all(type(row.get("ladder")) is int and row["ladder"] >= 1
                                   for row in prior["pools"]["up"].values())
    rate = f"{len(prior_known & up.keys()) / len(prior_known):.1%}" if prior_complete and prior_known else "—"
    seal_total = len(up) + len(pools["break"])
    seal_rate = f"{len(up) / seal_total:.1%}" if seal_total else "—"
    summary_metrics = [
        ("最高板", str(max(counts)) if counts else "—"),
        ("连板晋级率", rate),
        ("封板率", seal_rate),
    ]
    mood_gaps = [*gaps]
    if not seal_total:
        mood_gaps.append("涨停与炸板池均为空，封板率无法计算。")
    check = radar["raw"].get("down_check", {})
    if not check.get("eligible"):
        mood_gaps.append("跌停池暂无独立校验。")
    elif {row["code"] for row in check.get("hits", [])} != pools["down"].keys():
        mood_gaps.append("跌停池与独立抽查结果不完全一致，跌停数按快照口径展示。")
    if rate == "—":
        mood_gaps.append("上一交易日收盘梯队缺失、不完整或无二板以上样本。")
    summary = [_row(label, "", value) for label, value in summary_metrics]
    mood = _report("market-mood", "市场情绪日报", "涨跌停与接力表现", ("补充指标", "当日值"), summary,
                   source, "晋级率分母为上一交易日收盘二板以上股票，分子为其中本日仍在收盘涨停池的股票。"
                   "池内家数按证券去重；封板率=收盘涨停家数/(收盘涨停家数+炸板家数)。跌停为来源池口径。",
                   chart=[("涨停", len(up)), ("炸板", len(pools["break"])), ("跌停池", -len(pools["down"]))],
                   issues=mood_gaps, metrics=metrics)
    return mood, ladder


def _theme_report(raw):
    ranked = sorted((r for r in raw if _num(r["ret_1d"]) is not None),
                    key=lambda r: (-r["ret_1d"], -(_num(r["amount"]) or 0), r["sector_code"]))
    rows = [_row(r["name"], r["sector_code"], _percent(r["ret_1d"]), _money(_num(r["amount"])))
            for r in ranked[:20]]
    issues = []
    if not ranked:
        issues.append("当日概念板块可排名行情缺失。")
    if len(ranked) != len(raw) or any(_num(r["amount"]) is None for r in ranked[:20]):
        issues.append("部分概念缺涨幅或成交额，缺涨幅项未参与排名。")
    providers = "、".join(sorted({r["source_provider"] for r in ranked})) or "观潮概念板块快照"
    return _report("hot-themes", "热门题材排行榜", "概念板块当日涨跌幅 TOP20",
                   ("概念", "涨跌幅", "成交额(亿元)"), rows, providers,
                   f"按当日涨跌幅降序，同分按成交额排序。可排名概念 {len(ranked)} 个。关联成分股可能重叠。",
                   chart=[(r["name"], round(r["ret_1d"] * 100, 2)) for r in ranked[:5]], issues=issues)


def collect(database: Path, history: Path, day: str):
    """Return a deterministic report payload and auditable, date-scoped input."""
    previous = prev_trading_day(date.fromisoformat(day)).isoformat()
    radar, prior = _load_radar(history, day), _load_radar(history, previous)
    mappings = _load_seat_meta()
    names = dict(_load_stock_name_map())
    responses, historical_seats, historical_names = _lhb_cache(database.parent / "raw", day)
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        def query(sql):
            return [dict(r) for r in db.execute(sql, (day,))]
        raw = query("SELECT r.*,s.seat_name,s.source_query FROM lhb_record r LEFT JOIN seat s "
                    "USING(operatedept_code) WHERE r.trade_date=? ORDER BY r.stock_code,r.operatedept_code,r.side")
        concepts = query("SELECT d.*,s.name FROM sector_daily d JOIN sector s USING(sector_code) "
                         "WHERE d.trade_date=? AND s.category='concept' ORDER BY d.sector_code")
        for table in ("stock_daily", "limit_up"):
            names.update({r["stock_code"]: r["name"] for r in query(
                f"SELECT stock_code,name FROM {table} WHERE trade_date=? AND name IS NOT NULL AND name!='' "
                "ORDER BY stock_code,name")})
    names.update(historical_names)
    for item in raw:
        name = historical_seats.get(item["operatedept_code"])
        item["seat_name_source"] = "dated_upstream" if name else "seat_registry"
        if name:
            item["registry_seat_name"] = item["seat_name"]
            item["seat_name"] = name
    heat, flow, used_mapping = _seat_reports(raw, names, mappings)
    mood, ladder = _market_reports(radar, prior)
    return [heat, mood, _theme_report(concepts), ladder, flow], dict(
        date=day, lhb=raw, lhb_responses=responses, seat_mapping=used_mapping, concepts=concepts, radar=radar,
        prior_trading_date=previous, prior_radar=prior)
