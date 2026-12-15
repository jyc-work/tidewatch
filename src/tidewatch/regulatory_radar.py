"""Generate a static closing radar and archive regulatory evidence on the NAS."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .calendar import is_trading_day, prev_trading_day
from .http import FetchError, HttpClient
from .radar_live import write_json
from .regulatory import ASSETS, RULES, Session, deviation, evaluate, market_of, rule_for
from .render.publish import _replace_file
from .utils import get_logger, now_beijing

log = get_logger("regulatory")
SINA = "money.finance.sina.com.cn"
QQ = "web.ifzq.gtimg.cn"
RISK = {"severe": "严重异动阈值已达", "abnormal": "异动阈值已达", "near": "接近阈值",
        "partial": "窗口不足", "below": "已算窗口未达"}
EVENTS = {"abnormal": "异常波动", "severe": "严重异常波动", "suspend": "停牌核查",
          "resume": "复牌", "warning": "风险提示", "measure": "监管措施"}


def archive(path: Path, manifest: Path) -> list[dict]:
    path.parent.mkdir(parents=True, exist_ok=True)
    records = json.loads(manifest.read_text(encoding="utf-8"))
    with sqlite3.connect(path, timeout=20) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS regulatory_event (
            code TEXT NOT NULL, kind TEXT NOT NULL, end_date TEXT NOT NULL,
            published_date TEXT NOT NULL, url TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY (code, kind, end_date, url))""")
        for event in records:
            for field in ("url", "document_url"):
                if field not in event:
                    continue
                src = urlsplit(event[field])
                if src.scheme != "https" or src.netloc not in (
                    "static.sse.com.cn", "www.sse.com.cn", "big5.sse.com.cn",
                    "disc.static.szse.cn", "www.szse.cn"
                ):
                    raise ValueError("公告须链接到沪深交易所披露域名")
            if not (market_of(event["code"], event["name"]) and event["kind"] in EVENTS
                    and event["authority"] in ("issuer", "exchange")
                    and date.fromisoformat(event["start"]) <= date.fromisoformat(event["end"])
                    and (event["kind"] in ("resume", "suspend")
                         or event["end"] <= date.fromisoformat(event["published"]).isoformat())):
                raise ValueError(f"公告字段异常：{event['url']}")
            if event.get("suspended_from") or event.get("suspended_through"):
                if event["kind"] != "resume" or not (
                    date.fromisoformat(event["suspended_from"])
                    <= date.fromisoformat(event["suspended_through"]) < date.fromisoformat(event["end"])
                ):
                    raise ValueError(f"停牌区间异常：{event['url']}")
            db.execute("""INSERT INTO regulatory_event VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (code, kind, end_date, url) DO UPDATE SET
                published_date=excluded.published_date,payload=excluded.payload""",
                (event["code"], event["kind"], event["end"], event["published"], event["url"],
                 json.dumps(event, ensure_ascii=False)))
        return [json.loads(row[0]) for row in db.execute(
            "SELECT payload FROM regulatory_event ORDER BY published_date DESC, code, url")]


def exchange_days(day: str, count: int) -> list[str]:
    current = date.fromisoformat(day)
    if not is_trading_day(current):
        raise ValueError(f"{day} 非交易日")
    days = [current]
    while len(days) < count:
        current = prev_trading_day(current)
        days.append(current)
    return [value.isoformat() for value in reversed(days)]


def sina_closes(http: HttpClient, symbol: str, limit: int = 1023) -> dict:
    rows = http.get_json([SINA], "/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
                         params={"symbol": symbol, "scale": 240, "ma": "no", "datalen": limit})
    if not isinstance(rows, list):
        raise ValueError("新浪未提供日线")
    return {row["day"]: Decimal(row["close"]) for row in rows}


def equity_prices(http: HttpClient, symbol: str, days: list[str]) -> tuple[dict, Decimal | None]:
    response = http.get_json([QQ], "/appstock/app/fqkline/get",
                             params={"param": f"{symbol},day,{days[0]},"
                                              f"{date.fromisoformat(days[-1]) + timedelta(days=1)},"
                                              f"{len(days) + 6},qfq"})
    payload = response["data"][symbol]
    rows = payload.get("qfqday") or payload.get("day")
    if not rows:
        raise ValueError("股票日线响应缺失")
    # The current quote supplies the unadjusted close tied to its actual trading date.
    quote = payload.get("qt", {}).get(symbol, [])
    latest_close = Decimal(quote[3]) if len(quote) > 30 and quote[30][:8] == days[-1].replace("-", "") else None
    return {row[0]: (Decimal(row[2]), Decimal(row[5])) if len(row) > 5
            and str(row[5]).replace(".", "", 1).isdigit() else (Decimal(row[2]), None)
            for row in rows}, latest_close


def historical_close(http: HttpClient, symbol: str, day: str) -> Decimal | None:
    age = (now_beijing().date() - date.fromisoformat(day)).days
    return sina_closes(http, symbol, min(1023, max(20, age + 4))).get(day)


def build_sessions(days: list[str], prices: dict, index: dict, rule: dict,
                   turnover: dict | None = None, events: tuple | list = ()) -> list[Session]:
    sessions = []
    cap = Decimal(rule["limit"]) / 100
    confirmed_resumes = {e["end"]: e for e in events if e["kind"] == "resume"
                         and e["published"] <= days[-1] and e["end"] <= days[-1]
                         and e.get("suspended_from")}
    day_before_suspension = {
        resume: prev_trading_day(date.fromisoformat(e["suspended_from"])).isoformat()
        for resume, e in confirmed_resumes.items()
    }
    for previous, day in zip(days, days[1:]):
        close, _ = prices.get(day, (None, None))
        if any(e["suspended_from"] <= day <= e["suspended_through"] for e in confirmed_resumes.values()):
            sessions.append(Session(day, None, None, None, None, "suspended"))
            continue
        reference, _ = prices.get(day_before_suspension.get(day, previous), (None, None))
        # The public historical feed has adjusted prices but lacks historical stock status.
        # Unexpected jumps and breaks remain unknown instead of inferring suspension.
        plausible = close is not None and reference is not None and reference > 0 and close > 0
        within_limit = plausible and abs(close - reference) <= reference * cap + Decimal("0.012")
        sessions.append(Session(day, close, reference, index.get(day), index.get(previous),
                                "normal" if within_limit else "unknown",
                                turnover.get(day) if turnover else None, estimated=True))
    return sessions


def backcheck(http: HttpClient, events: list[dict]) -> list[dict]:
    indexes = {}
    results = []
    for event in events:
        if event["kind"] not in ("abnormal", "severe") or event["basis"] != "price":
            continue
        market = market_of(event["code"], event["name"])
        rule = rule_for(market, event["end"])
        try:
            size = int(event.get("window", 3))
            if size not in ((3,) if event["kind"] == "abnormal" else (10, 30)):
                raise ValueError("公告缺少适用的价格偏离窗口")
            benchmark = rule["benchmark"]
            if benchmark not in indexes:
                indexes[benchmark] = sina_closes(http, benchmark)
            days = exchange_days(event["end"], max(8, size + 1))
            prices, _ = equity_prices(http, market.lower() + event["code"], days)
            window = [s for s in build_sessions(days, prices, indexes[benchmark], rule)
                      if event["start"] <= s.day <= event["end"]]
            if not window or len(window) > size or window[0].day != event["start"] or not all(s.usable() for s in window):
                raise ValueError("公告区间日线或参考价不全")
            number = deviation(window)
            upper, lower = rule["windows"][str(size)]
            matches = number >= upper if event["direction"] == "up" else number <= lower
            exact = event.get("official_value")
            difference = number - Decimal(exact) if exact is not None else None
            precise_match = exact is None or number.quantize(Decimal("0.01")) == Decimal(exact)
            diagnostic = None if matches and precise_match else (
                "方向或阈值不一致" if not matches else "阈值一致，公开行情与披露数值未对齐")
            results.append(dict(event, rule=rule["id"],
                                value=str(number), threshold=upper if event["direction"] == "up" else lower,
                                result="match" if matches and precise_match else "mismatch", window=size,
                                difference=str(difference) if difference is not None else None,
                                diagnostic=diagnostic))
        except (FetchError, ValueError, KeyError, TypeError, InvalidOperation) as error:
            log.warning("%s 公告回放缺失：%s", event["code"], error)
            results.append(dict(event, rule=rule["id"], result="missing", value=None))
    return results


def topic_members(path: Path, day: str) -> dict:
    topics = {}
    if not path.is_file():
        return topics
    try:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            for code, topic in db.execute("""SELECT DISTINCT m.stock_code, s.name
                FROM sector_member m JOIN sector_member_snapshot ms USING (snapshot_id)
                JOIN sector s USING (sector_code) WHERE ms.trade_date = ? AND s.category = 'concept'
                ORDER BY s.name""", (day,)):
                topics.setdefault(code, []).append(topic)
    except sqlite3.Error as error:
        log.warning("题材成分暂缺：%s", error)
    return topics


def archived_turnover(history: Path, days: list[str]) -> dict:
    result = {}
    for day in days:
        path = history / f"{day}.json"
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if snapshot.get("date") != day or snapshot.get("phase") != "close" or snapshot.get("status") != "ok":
            continue
        for pool in snapshot["pools"].values():
            for row in pool:
                if row.get("turnover") is not None:
                    value = Decimal(str(row["turnover"]))
                    if value.is_finite() and value >= 0:
                        result.setdefault(row["code"], {})[day] = value
    return result


def radar_rows(http: HttpClient, snapshot: dict, events: list[dict], maximum: int,
               topics: dict, history: Path) -> tuple[list[dict], int]:
    day = snapshot["date"]
    days = exchange_days(day, 41)
    turnover = archived_turnover(history, days[-8:])
    candidates = {}
    for pool in ("up", "down", "break", "strong"):
        for row in snapshot["pools"].get(pool, []):
            if market_of(row["code"], row["name"]):
                candidates.setdefault(row["code"], dict(row, pool=pool))
    ordered = sorted(candidates.values(), key=lambda row: (
        row["pool"] in ("up", "down"), row.get("ladder") or 0, row.get("amount") or 0), reverse=True)
    indexes = {}
    rows = []
    for candidate in ordered[:maximum]:
        code, name = candidate["code"], candidate["name"]
        market = market_of(code, name)
        rule = rule_for(market, day)
        benchmark = rule["benchmark"]
        if benchmark not in indexes:
            try:
                indexes[benchmark] = sina_closes(http, benchmark)
            except (FetchError, ValueError, KeyError, TypeError, InvalidOperation) as error:
                indexes[benchmark] = {}
                log.warning("%s 基准缺失：%s", benchmark, error)
        try:
            prices, close = equity_prices(http, market.lower() + code, days)
        except (FetchError, ValueError, KeyError, TypeError, InvalidOperation) as error:
            prices, close = {}, None
            log.warning("%s 日线缺失：%s", code, error)
        if close is None and day in prices:
            try:
                close = historical_close(http, market.lower() + code, day)
            except (FetchError, ValueError, KeyError, TypeError, InvalidOperation) as error:
                log.warning("%s 原始收盘价缺失：%s", code, error)
        eligible_events = [e for e in events if e["code"] == code and e["published"] <= day]
        result = evaluate(build_sessions(days, prices, indexes[benchmark], rule,
                                        turnover.get(code), eligible_events),
                          rule, eligible_events)
        rows.append(dict(result, code=code, name=name, market=market, rule=rule,
                         price=str(close) if close is not None else None, industry=candidate.get("industry"),
                         ladder=candidate.get("ladder") or None, events=eligible_events,
                         topics=topics.get(code, []),
                         today_notices=[e for e in eligible_events if e["published"] == day]))
    rank = {name: index for index, name in enumerate(RISK)}
    rows.sort(key=lambda row: (rank[row["risk"]], Decimal(row["nearest"] or "Infinity")))
    return rows, len(candidates)


def write_market_summary(out: Path, day: str, updated: str, total: int, rows: list[dict]) -> None:
    write_json(out / "summary.json", {
        "date": day, "updated": updated, "candidate_count": total,
        "reached": sum(row["risk"] in ("abnormal", "severe") for row in rows),
        "near": sum(row["risk"] == "near" for row in rows),
        "rows": [{"code": row["code"], "windows": row["windows"]} for row in rows],
    }, 0o644)


def render(out: Path, day: str, rows: list[dict], total: int, events: list[dict], replay: list[dict]) -> None:
    from .render.site_chrome import adapt, install_assets
    def decimal_label(value, digits=2):
        return "—" if value is None else f"{Decimal(value):,.{digits}f}"

    env = Environment(loader=FileSystemLoader(ASSETS), autoescape=select_autoescape())
    env.filters["number"] = decimal_label
    history = out / "history"
    history.mkdir(parents=True, exist_ok=True)
    target = history / f"{day}.html"
    dates = sorted({day, *(path.stem for path in history.glob("????-??-??.html"))}, reverse=True)
    updated = now_beijing().isoformat(timespec="seconds")
    available = sum(row["windows"]["3"]["value"] is not None for row in rows)
    if rows and not available and target.exists():
        raise ValueError("所有偏离值均缺失，保留当天上一版")
    ui_assets = {}
    for filename in ("style.css", "theme.js"):
        source = ASSETS.parent / "render" / "assets" / filename
        fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
        asset_name = f"{source.stem}.{fingerprint}{source.suffix}"
        target_asset = out.parent / "assets" / asset_name
        if not target_asset.exists():
            _replace_file(source, target_asset)
        ui_assets[filename] = "/assets/" + asset_name
    write_json(history / f"{day}.json", dict(date=day, updated=updated, coverage=total, rows=rows), 0o644)
    html = env.get_template("radar.html").render(
        day=day, dates=dates, rows=rows, total=total, updated=updated, risk=RISK, kinds=EVENTS,
        events=events, replay=replay, ui_assets=ui_assets, rules=[r for r in RULES if r["start"] <= day
        and (r["end"] is None or r["end"] > day)], available=available)
    install_assets(out.parent)
    html = adapt(html, "/regulatory/")
    if dates[0] == day:
        write_market_summary(out, day, updated, total, rows)
    for path in [target, *([out / "index.html"] if dates[0] == day else [])]:
        with NamedTemporaryFile(dir=path.parent, prefix="." + path.name, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(html.encode("utf-8"))
        try:
            temporary.chmod(0o644)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date")
    parser.add_argument("--history", type=Path, default=Path("dist/radar/history"))
    parser.add_argument("--out", type=Path, default=Path("dist/regulatory"))
    parser.add_argument("--db", type=Path, default=Path("data/regulatory/events.sqlite3"))
    parser.add_argument("--market-db", type=Path, default=Path("data/tidewatch.db"))
    parser.add_argument("--manifest", type=Path, default=ASSETS / "notices.json")
    parser.add_argument("--replay", action="store_true", help="重新下载真实公告区间行情并交叉验证")
    parser.add_argument("--cache", action="store_true", help="离线回放已缓存的任务输入")
    parser.add_argument("--maximum", type=int, choices=range(1, 41), default=24, metavar="1–40")
    args = parser.parse_args()
    events = archive(args.db, args.manifest)
    day = args.date or max(p.stem for p in args.history.glob("????-??-??.json"))
    exchange_days(day, 1)
    snapshot = json.loads((args.history / f"{day}.json").read_text(encoding="utf-8"))
    if snapshot.get("date") != day or snapshot.get("phase") != "close" or snapshot.get("status") != "ok":
        parser.error(f"{day} 缺少状态正常的收盘池快照")
    http = HttpClient(retries=1, timeout=8, min_interval=0.8, daily_max_requests=2 * args.maximum + 12,
                      daily_cache=Path("data/daily-cache"), raw_dir=args.db.parent / "raw" / day, use_cache=args.cache)
    replay_path = args.db.parent / "replay.json"
    if args.replay:
        replay = backcheck(http, events)
        if any(row["result"] != "missing" for row in replay) or not replay_path.exists():
            write_json(replay_path, {"cases": replay}, 0o600)
    replay = json.loads(replay_path.read_text(encoding="utf-8"))["cases"] if replay_path.exists() else []
    rows, total = radar_rows(http, snapshot, events, args.maximum,
                             topic_members(args.market_db.resolve(), day), args.history)
    render(args.out, day, rows, total, [e for e in events if e["published"] <= day],
           [e for e in replay if e["published"] <= day])
    log.info("%s 计算 %s/%s，已归档公告 %s，交叉验证 %s", day, len(rows), total, len(events),
             ", ".join(f"{row['code']}={row['result']}:{row['value']}" for row in replay))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
