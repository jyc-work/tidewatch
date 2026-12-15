"""静态站构建：SQLite → dist/（中英双语，DESIGN §7.4 / §8）。

页面：
    /                     首页（中文）
    /en/                  首页（英文）
    /sectors/             板块图谱
    /en/sectors/
    /sectors/{code}/      板块详情
    /en/sectors/{code}/
    /assets/style.css
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from functools import lru_cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

import yaml

from ..store.db import Store
from ..pipeline.members import SOURCE as MEMBER_SOURCE
from .i18n import DEFAULT, SUPPORTED, I18n, locale_prefix
from .intraday import read_intraday

_HERE = Path(__file__).resolve().parent
_TEMPLATES = _HERE / "templates"
_ASSETS = _HERE / "assets"
_SEATS_YAML = _HERE.parents[2] / "mapping" / "seats.yaml"
_STOCK_NAMES_YAML = _HERE.parents[2] / "mapping" / "stock_names.yaml"

STAGE_CLS = {"持续领涨": "s1", "高位回落": "s2", "超跌反弹": "s3", "持续走弱": "s4"}


def _minify_html(html: str) -> str:
    """去掉标签间空白与缩进（可减 15-30% 体积）。

    安全措施：先保护 <script>/<style>/<pre>/<textarea> 内容，
    再压缩，最后还原——避免破坏内嵌代码里的空白语义。
    """
    saved: list[str] = []

    def _stash(m: re.Match) -> str:
        saved.append(m.group(0))
        return f"\x00{len(saved) - 1}\x00"

    tmp = re.sub(r"<(script|style|pre|textarea)\b[^>]*>.*?</\1>", _stash, html,
                 flags=re.S | re.I)
    tmp = re.sub(r">\s+<", "><", tmp)
    tmp = re.sub(r"\n\s*", " ", tmp)
    tmp = re.sub(r"\s{2,}", " ", tmp)
    for i, s in enumerate(saved):
        tmp = tmp.replace(f"\x00{i}\x00", s)
    return tmp


@lru_cache(maxsize=4)
def _load_seat_meta_cached(path: str, mtime: float) -> dict[str, dict]:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    out: dict[str, dict] = {}
    for s in data.get("seats", []):
        code = s.get("operatedept_code")
        if code:
            out[str(code)] = s
    return out


def _load_seat_meta() -> dict[str, dict]:
    """从 mapping/seats.yaml 读席位元信息（别名/分类/风格/介绍）。

    带缓存：以 (路径, mtime) 为 key，文件变更自动失效。
    """
    if not _SEATS_YAML.exists():
        return {}
    try:
        mtime = _SEATS_YAML.stat().st_mtime
    except OSError:
        mtime = 0.0
    return _load_seat_meta_cached(str(_SEATS_YAML), mtime)


@lru_cache(maxsize=4)
def _load_stock_name_map_cached(path: str, mtime: float) -> dict[str, str]:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    return {str(k): str(v) for k, v in (data.get("names") or {}).items()}


def _load_stock_name_map() -> dict[str, str]:
    """mapping/stock_names.yaml：席位相关个股名称兜底（东财批量抓取）。

    带缓存（路径 + mtime）。缺失或读取失败时返回空字典，不阻断渲染。
    """
    if not _STOCK_NAMES_YAML.exists():
        return {}
    try:
        mtime = _STOCK_NAMES_YAML.stat().st_mtime
    except OSError:
        mtime = 0.0
    return _load_stock_name_map_cached(str(_STOCK_NAMES_YAML), mtime)


# ----------------------------------------------------------------
# 席位自动分类（行为特征推断，非身份认定）
# 仅基于可观察特征：名称关键词 + 当日买卖结构。
# 无法判定一律返回 unknown，不臆造。
# ----------------------------------------------------------------
_QUANT_NUM = re.compile(r"总部|分公司\b")


def classify_seat(name: str, buy: float, sell: float, records: int,
                  *, manual: str | None = None) -> str:
    """返回 hot_money / quant_like / foreign / northbound / institution / unknown。

    manual（来自 seats.yaml）优先，其次按规则推断。

    原则：**宁可标 unknown，不可滥标**。把普通营业部说成「游资」是误导，
    把散户聚集通道说成游资同样是误导，所以二者单独归类。
    """
    n = name or ""
    # 散户聚集通道（东财拉萨系等）——名称即客观特征，优先于手工/规则分类
    if "拉萨" in n:
        return "retail"
    if manual:
        return manual
    if "沪股通" in n or "深股通" in n:
        return "northbound"
    if "机构专用" in n:
        return "institution"
    if any(k in n for k in ("高盛", "瑞银", "摩根", "摩根大通", "摩根士丹利",
                            "美林", "德意志", "野村", "汇丰", "花旗")):
        return "foreign"

    total = buy + sell
    if total <= 0:
        return "unknown"
    balance = abs(buy - sell) / total        # 0 = 完全均衡，1 = 完全单向
    peak = max(buy, sell)

    # 量化特征：买卖接近均衡 + 上榜频繁
    if records >= 20 and balance < 0.15:
        return "quant_like"
    if records >= 30 and balance < 0.30:
        return "quant_like"
    if "总部" in n:
        return "quant_like"

    # 游资特征（严格）：单向明显 + 有规模（>= 5000 万）+ 上榜不频繁
    if records <= 20 and balance > 0.70 and peak >= 5e7:
        return "hot_money"
    return "unknown"


def _cls(v: float | None) -> str:
    if v is None:
        return "flat"
    return "up" if v > 0 else ("down" if v < 0 else "flat")


def _market_prefix(code: str) -> str:
    """股票代码 → 交易所前缀（sh/sz/bj），用于行情/K线链接。"""
    c = code or ""
    if c.startswith(("6", "9", "5")):
        return "sh"
    if c.startswith(("0", "3", "2")):
        return "sz"
    if c.startswith(("4", "8")):
        return "bj"
    return "sh"


def _ev(i18n: I18n, value: str | None, group: str) -> str:
    """证据原始值 → 可读文本（i18n 缺失时回退原值）。"""
    if not value:
        return ""
    path = f"people.ev.{group}.{value}"
    txt = i18n.t(path)
    return value if txt == path else txt


def _pct(v: float | None) -> str:
    return f"{v * 100:+.2f}%" if v is not None else "-"


def _short_seat_name(name: str) -> str:
    """Shorten broker legal names for display; callers retain the original name."""
    value = (name or "").strip()
    if not value:
        return value
    legal_forms = (
        "证券股份有限公司", "证券有限责任公司", "证券有限公司",
        "股份有限公司", "有限责任公司", "有限公司",
    )
    for marker in legal_forms:
        index = value.find(marker)
        if index <= 0:
            continue
        broker = value[:index].strip()
        branch = value[index + len(marker):].strip(" ·-—")
        branch = re.sub(r"(?:证券)?营业部$", "", branch)
        branch = re.sub(r"分公司$", "", branch)
        branch = re.sub(r"证券$", "", branch).strip(" ·-—")
        return f"{broker} · {branch}" if branch else broker
    return value


def _num(v: float | None, nd: int = 2) -> str:
    return f"{v:.{nd}f}" if v is not None else "-"


class SiteBuilder:
    def __init__(self, store: Store, out_dir, *, base_url: str = "https://localhost",
                 base_path: str = "", top_stocks: int = 800,
                 show_lang_switch: bool = False, concept_top_n: int = 100) -> None:
        self.store = store
        local_tgb_url = Path(__file__).resolve().parents[3] / "config/tgb_archive_url.local"
        self.tgb_archive_url = os.environ.get("TIDEWATCH_TGB_ARCHIVE_URL", "")
        if not self.tgb_archive_url and local_tgb_url.is_file():
            self.tgb_archive_url = local_tgb_url.read_text(encoding="utf-8").strip()
        if not self.tgb_archive_url.startswith("https://"):
            self.tgb_archive_url = ""
        local_follow_url = local_tgb_url.with_name("follow_archive_url.local")
        self.follow_archive_url = os.environ.get("TIDEWATCH_FOLLOW_ARCHIVE_URL", "").strip()
        if not self.follow_archive_url and local_follow_url.is_file():
            self.follow_archive_url = local_follow_url.read_text(encoding="utf-8").strip()
        if not self.follow_archive_url.startswith("https://"):
            self.follow_archive_url = ""
        self.out = Path(out_dir)
        self.base_url = base_url.rstrip("/")
        # GitHub Pages 项目站点挂在 /<repo>/ 子路径下，需带上前缀
        bp = (base_path or "").strip()
        self.base_path = "" if bp in ("", "/") else "/" + bp.strip("/")
        self.top_stocks = top_stocks
        self.concept_top_n = concept_top_n
        # 暂时屏蔽英文切换入口（页面仍然生成，SEO hreflang 保留）
        self.show_lang_switch = show_lang_switch
        # 构建内查询结果缓存：避免跨语言/跨页面重复查 SQLite
        self._cache: dict = {}
        self.asset_urls: dict[str, str] = {}
        self.env = Environment(
            loader=FileSystemLoader(str(_TEMPLATES)),
            autoescape=select_autoescape(["html"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )

    # ---------------- 数据准备 ----------------
    def _rows(self, trade_date: str, i18n: I18n) -> list[dict]:
        rows = self._q(
            "SELECT sd.sector_code, sd.close, sd.ret_1d, sd.ret_5d, sd.ret_20d, sd.stage, "
            "sd.amount, s.name FROM sector_daily sd JOIN sector s USING(sector_code) "
            "WHERE sd.trade_date=? ORDER BY COALESCE(sd.amount, 0) DESC",
            (trade_date,),
        )
        out = []
        for r in rows:
            out.append({
                "code": r["sector_code"],
                "name": i18n.sector_name(r["sector_code"], r["name"]),
                "close_text": _num(r["close"]),
                "ret1_text": _pct(r["ret_1d"]), "cls1": _cls(r["ret_1d"]),
                "ret5_text": _pct(r["ret_5d"]), "cls5": _cls(r["ret_5d"]),
                "ret20_text": _pct(r["ret_20d"]), "cls20": _cls(r["ret_20d"]),
                "stage_text": i18n.stage(r["stage"]),
                "stage_cls": STAGE_CLS.get(r["stage"] or "", ""),
                "amount_text": _num((r["amount"] or 0) / 1e8),
                "spark": self._spark_svg(f"sector:{r['sector_code']}", trade_date),
            })
        return out

    def _spark_svg(self, symbol: str, trade_date: str, days: int = 20) -> str:
        """内联 SVG 迷你走势（收盘价归一化）。无数据返回空串。"""
        key = ("spark", symbol, trade_date, days)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        rows = self._q(
            "SELECT close FROM kline WHERE symbol=? AND trade_date<=? "
            "ORDER BY trade_date DESC LIMIT ?",
            (symbol, trade_date, days),
        )
        closes = [r["close"] for r in reversed(rows) if r["close"] is not None]
        if len(closes) < 2:
            svg = ""
        else:
            lo, hi = min(closes), max(closes)
            rng = (hi - lo) or 1.0
            w, h, pad = 96, 28, 2
            step = (w - 2 * pad) / (len(closes) - 1)
            pts = " ".join(
                f"{pad + i * step:.1f},{h - pad - (c - lo) / rng * (h - 2 * pad):.1f}"
                for i, c in enumerate(closes)
            )
            cls = "up" if closes[-1] >= closes[0] else "down"
            svg = (f'<svg class="spark {cls}" viewBox="0 0 {w} {h}" '
                   f'width="{w}" height="{h}" preserveAspectRatio="none">'
                   f'<polyline points="{pts}"/></svg>')
        self._cache[key] = svg
        return svg

    def _sector_data(self, trade_date: str, i18n: I18n, prefix: str) -> list[dict]:
        """工作台一份数据：同时驱动左栏列表 / SVG 图谱 / Inspector / 内联 JSON。"""
        key = ("sector_data_raw", trade_date)
        raw = self._cache.get(key)
        if raw is None:
            raw = self._q(
                "SELECT sd.sector_code sector_code, s.name name, s.category category, "
                "sd.ret_1d, sd.ret_5d, sd.ret_20d, sd.stage, sd.amount "
                "FROM sector_daily sd JOIN sector s USING(sector_code) "
                "WHERE sd.trade_date=? ORDER BY COALESCE(sd.amount,0) DESC",
                (trade_date,))
            self._cache[key] = raw
        out: list[dict] = []
        for r in raw:
            code = r["sector_code"]
            out.append({
                "code": code,
                "name": i18n.sector_name(code, r["name"]),
                "cat": r["category"],
                "stage": i18n.stage(r["stage"] or ""),
                "stage_cls": STAGE_CLS.get(r["stage"] or "", ""),
                "r1": r["ret_1d"], "r5": r["ret_5d"], "r20": r["ret_20d"],
                "_amt": r["amount"] or 0,
                "ret1": _pct(r["ret_1d"]), "cls1": _cls(r["ret_1d"]),
                "ret5": _pct(r["ret_5d"]), "cls5": _cls(r["ret_5d"]),
                "ret20": _pct(r["ret_20d"]), "cls20": _cls(r["ret_20d"]),
                "amount": _num((r["amount"] or 0) / 1e8),
                "spark": self._spark_svg(f"sector:{code}", trade_date),
                "href": f"{prefix}/sectors/{code}/",
            })
        return out

    def _kline_svg(self, symbol: str, trade_date: str, w: int = 720, h: int = 240,
                   days: int = 60) -> str:
        """自绘暗色蜡烛图（数据来自 kline 表）。无数据返回空串。"""
        key = ("kline_svg", symbol, trade_date, w, h, days)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        rows = self._q(
            "SELECT trade_date, open, high, low, close FROM kline WHERE symbol=? "
            "AND trade_date<=? ORDER BY trade_date DESC LIMIT ?", (symbol, trade_date, days))
        rows = list(reversed(rows))
        if len(rows) < 2:
            self._cache[key] = ""
            return ""

        def val(r, k, alt):
            v = r[k]
            return v if v is not None else (r[alt] or 0)

        lo = min(val(r, "low", "close") for r in rows)
        hi = max(val(r, "high", "close") for r in rows)
        rng = (hi - lo) or 1.0
        n = len(rows)
        pad_l, pad_r, pad_t, pad_b = 6, 48, 10, 16
        plot_w = w - pad_l - pad_r
        plot_h = h - pad_t - pad_b
        step = plot_w / n
        bw = max(1.4, step * 0.62)

        def y(v: float) -> float:
            return pad_t + (hi - v) / rng * plot_h

        parts = [f'<svg class="kline" viewBox="0 0 {w} {h}" role="img">']
        for i, r in enumerate(rows):
            cx = pad_l + step * i + step / 2
            o, c = r["open"] or 0, r["close"] or 0
            hh = val(r, "high", "close")
            ll = val(r, "low", "close")
            cls = "up" if c >= o else "down"   # 红涨绿跌
            parts.append(f'<line class="wk {cls}" x1="{cx:.1f}" y1="{y(hh):.1f}" '
                         f'x2="{cx:.1f}" y2="{y(ll):.1f}"/>')
            yo, yc = y(o), y(c)
            top, bh = min(yo, yc), max(1.0, abs(yc - yo))
            parts.append(f'<rect class="bd {cls}" x="{cx - bw / 2:.1f}" y="{top:.1f}" '
                         f'width="{bw:.1f}" height="{bh:.1f}"/>')
        for frac in (0.0, 0.5, 1.0):
            v = hi - (hi - lo) * frac
            yy = pad_t + plot_h * frac
            parts.append(f'<text class="axis" x="{w - pad_r + 5:.0f}" y="{yy + 3:.0f}">'
                         f'{v:.2f}</text>')
        parts.append("</svg>")
        svg = "".join(parts)
        self._cache[key] = svg
        return svg

    def _sector_map(self, rows: list[dict], i18n: I18n) -> str:
        """板块四象限图谱（SSR 内联 SVG）：x=20日动量，y=5日动量。

        与 OpenBit 一致：位置是象限内排名（非原始收益坐标），
        圆点大小=成交额，颜色=当日涨跌（红涨绿跌）。
        """
        quads: dict[str, list[dict]] = {"持续领涨": [], "高位回落": [],
                                        "超跌反弹": [], "持续走弱": []}
        for d in rows:
            a, b = d["r20"], d["r5"]
            if a is None or b is None:
                continue
            if a >= 0 and b >= 0:
                q = "持续领涨"
            elif a >= 0:
                q = "高位回落"
            elif b >= 0:
                q = "超跌反弹"
            else:
                q = "持续走弱"
            quads[q].append(d)

        W, H, pad, gap = 760, 440, 18, 16
        qw = (W - 2 * pad - gap) / 2
        qh = (H - 2 * pad - gap) / 2
        pos = {
            "持续领涨": (pad + qw + gap, pad),             # 右上
            "高位回落": (pad + qw + gap, pad + qh + gap),  # 右下
            "超跌反弹": (pad, pad + qh + gap),             # 左下
            "持续走弱": (pad, pad),                        # 左上
        }
        rmax = max((d["_amt"] for d in rows), default=1) or 1
        parts = [f'<svg class="smap" viewBox="0 0 {W} {H}" role="img">']
        for q, (qx, qy) in pos.items():
            parts.append(f'<rect class="qbox" x="{qx:.0f}" y="{qy:.0f}" '
                         f'width="{qw:.0f}" height="{qh:.0f}"/>')
            parts.append(f'<text class="qlabel" x="{qx + 10:.0f}" y="{qy + 18:.0f}">'
                         f'{i18n.stage(q)} · {len(quads[q])}</text>')
            rs = quads[q]
            if not rs:
                continue
            by20 = sorted(rs, key=lambda d: d["r20"] or 0)
            by5 = sorted(rs, key=lambda d: d["r5"] or 0)
            xrank = {id(d): i for i, d in enumerate(by20)}
            yrank = {id(d): i for i, d in enumerate(by5)}
            n = len(rs)
            for d in rs:
                fx = xrank[id(d)] / (n - 1) if n > 1 else 0.5
                fy = yrank[id(d)] / (n - 1) if n > 1 else 0.5
                cx = qx + 12 + fx * (qw - 24)
                cy = qy + 24 + (1 - fy) * (qh - 40)
                rr = 2 + 4 * (d["_amt"] / rmax) ** 0.5
                cls = "up" if (d["r1"] or 0) >= 0 else "down"
                t = (f'{d["name"]} 20d {(d["r20"] or 0) * 100:+.1f}% / '
                     f'5d {(d["r5"] or 0) * 100:+.1f}%')
                parts.append(
                    f'<circle class="pt {cls}" data-code="{d["code"]}" '
                    f'data-cat="{d["cat"]}" data-amt="{d["_amt"]:.0f}" '
                    f'data-r1="{d["r1"] if d["r1"] is not None else ""}" '
                    f'data-r5="{d["r5"] if d["r5"] is not None else ""}" '
                    f'data-r20="{d["r20"] if d["r20"] is not None else ""}" '
                    f'cx="{cx:.1f}" cy="{cy:.1f}" r="{rr:.1f}">'
                    f'<title>{t}</title></circle>')
        parts.append("</svg>")
        return "".join(parts)

    # ---------------- 首页数据看板 ----------------
    def _dashboard(self, trade_date: str, i18n: I18n) -> dict:
        key = ("dashboard_raw", trade_date)
        raw = self._cache.get(key)
        if raw is None:
            dates = {
                key: self._q(f"SELECT MAX(trade_date) AS day FROM {table} WHERE trade_date<=?",
                             (trade_date,))[0]["day"]
                for key, table in {
                    "sectors": "sector_daily", "radar": "limit_up",
                    "seats": "lhb_record", "stocks": "stock_daily",
                }.items()
            }
            raw = {
                "dates": dates,
                "stage": self._q(
                    "SELECT stage, COUNT(*) n FROM sector_daily WHERE trade_date=? "
                    "GROUP BY stage", (dates["sectors"],)),
                "pools": self._q(
                    "SELECT pool_type, COUNT(*) n FROM limit_up WHERE trade_date=? "
                    "GROUP BY pool_type", (dates["radar"],)),
                "ladder": self._q(
                    "SELECT ladder, COUNT(*) n FROM limit_up WHERE trade_date=? "
                    "AND pool_type='up' GROUP BY ladder ORDER BY ladder DESC LIMIT 6",
                    (dates["radar"],)),
                "sectors": self._q(
                    "SELECT sd.sector_code, s.name, sd.amount, sd.ret_1d "
                    "FROM sector_daily sd JOIN sector s USING(sector_code) "
                    "WHERE sd.trade_date=? ORDER BY COALESCE(sd.amount,0) DESC LIMIT 8",
                    (dates["sectors"],)),
                "seats": self._q(
                    "SELECT r.operatedept_code, s.seat_name, "
                    "SUM(CASE WHEN r.side='buy' THEN r.amount ELSE 0 END) buy "
                    "FROM lhb_record r LEFT JOIN seat s USING(operatedept_code) "
                    "WHERE r.trade_date=? AND COALESCE(s.seat_name,'') NOT IN ('自然人') "
                    "GROUP BY r.operatedept_code ORDER BY buy DESC LIMIT 8",
                    (dates["seats"],)),
                "stocks": self._q(
                    "SELECT stock_code, name, amount, pct_chg FROM stock_daily "
                    "WHERE trade_date=? ORDER BY COALESCE(amount,0) DESC, stock_code LIMIT 8",
                    (dates["stocks"],)),
            }
            self._cache[key] = raw

        stage_n = {r["stage"]: r["n"] for r in raw["stage"]}
        mx_stage = max(stage_n.values(), default=1) or 1
        stages = [{
            "label": i18n.stage(s), "n": stage_n.get(s, 0),
            "pct": round(stage_n.get(s, 0) / mx_stage * 100, 1),
            "cls": STAGE_CLS.get(s, ""),
        } for s in ("持续领涨", "高位回落", "超跌反弹", "持续走弱")]

        pool_n = {r["pool_type"]: r["n"] for r in raw["pools"]}
        mx_pool = max(pool_n.values(), default=1) or 1
        pool_cls = {"up": "up", "break": "amber", "down": "down", "strong": ""}
        pools = [{
            "label": i18n.t(f"index.dash.pool_{p}"), "n": pool_n.get(p, 0),
            "pct": round(pool_n.get(p, 0) / mx_pool * 100, 1),
            "cls": pool_cls[p],
        } for p in ("up", "break", "down", "strong")]

        mx_lad = max((r["n"] for r in raw["ladder"]), default=1) or 1
        ladder = [{
            "label": i18n.t("index.dash.ladder_label", n=r["ladder"]),
            "n": r["n"], "pct": round(r["n"] / mx_lad * 100, 1),
        } for r in raw["ladder"]]

        mx_amt = max((r["amount"] or 0 for r in raw["sectors"]), default=1) or 1
        sectors = [{
            "name": i18n.sector_name(r["sector_code"], r["name"]),
            "code": r["sector_code"],
            "v_text": _num((r["amount"] or 0) / 1e8),
            "ret_text": _pct(r["ret_1d"]), "cls": _cls(r["ret_1d"]),
            "pct": round((r["amount"] or 0) / mx_amt * 100, 1),
        } for r in raw["sectors"]]

        meta = _load_seat_meta()
        mx_buy = max((r["buy"] or 0 for r in raw["seats"]), default=1) or 1
        seats = []
        for r in raw["seats"]:
            code = str(r["operatedept_code"])
            m = meta.get(code, {})
            full_name = r["seat_name"] or code
            display_name = m.get("alias") or full_name
            seats.append({
                "name": _short_seat_name(display_name), "full_name": full_name, "code": code,
                "v_text": _num((r["buy"] or 0) / 1e8),
                "pct": round((r["buy"] or 0) / mx_buy * 100, 1),
            })

        mx_stk = max((r["amount"] or 0 for r in raw["stocks"]), default=1) or 1
        stocks = [{
            "name": r["name"] or r["stock_code"], "code": r["stock_code"],
            "v_text": _num((r["amount"] or 0) / 1e8),
            "pct_text": f"{(r['pct_chg'] or 0):+.2f}%", "cls": _cls(r["pct_chg"]),
            "pct": round((r["amount"] or 0) / mx_stk * 100, 1),
        } for r in raw["stocks"]]

        metrics = [
            {"k": i18n.t("index.dash.m_sector"), "v": sum(stage_n.values())},
            {"k": i18n.t("index.dash.m_up"), "v": pool_n.get("up", 0)},
            {"k": i18n.t("index.dash.m_break"), "v": pool_n.get("break", 0)},
            {"k": i18n.t("index.dash.m_down"), "v": pool_n.get("down", 0)},
            {"k": i18n.t("index.dash.m_strong"), "v": pool_n.get("strong", 0)},
        ]
        return {"metrics": metrics, "stages": stages, "pools": pools,
                "ladder": ladder, "sectors": sectors, "seats": seats,
                "stocks": stocks, "dates": raw["dates"]}

    # ---------------- URL / i18n ----------------
    def _url(self, locale: str, path: str) -> str:
        return f"{self.base_url}{self.base_path}{locale_prefix(locale)}{path}"

    def _ctx(self, locale: str, i18n: I18n, *, title: str, desc: str, path: str,
             trade_date: str, locales: tuple[str, ...], current: str = "") -> dict:
        other = "en" if locale == DEFAULT else DEFAULT
        return {
            "lang": locale,
            "page_title": title,
            "description": desc,
            "canonical": self._url(locale, path),
            "hreflangs": [
                {"hreflang": loc, "href": self._url(loc, path)} for loc in locales
            ],
            "alt_url": f"{self.base_path}{locale_prefix(other)}{path}",
            "prefix": f"{self.base_path}{locale_prefix(locale)}",
            "base_path": self.base_path,
            "assets": self.asset_urls,
            "tgb_archive_url": self.tgb_archive_url,
            "t": i18n.flat,
            "trade_date": trade_date,
            "current": current,
            # 暂时屏蔽语言切换（用户要求）；hreflang 仍保留以便 SEO
            "show_lang_switch": self.show_lang_switch,
        }

    # ---------------- 游资席位 ----------------
    def _q(self, sql: str, params: tuple = ()) -> list:
        """本次构建内的查询缓存：同一 SQL 只查一次，跨语言/跨页面复用。"""
        key = (sql, params)
        hit = self._cache.get(key)
        if hit is None:
            hit = self.store.conn.execute(sql, params).fetchall()
            self._cache[key] = hit
        return hit

    def _all_stock_names(self, trade_date: str) -> dict[str, str]:
        """当日 stock_daily + limit_up 的 stock_code → name（构建内缓存一次）。"""
        key = ("stock_names", trade_date)
        hit = self._cache.get(key)
        if hit is None:
            out: dict[str, str] = dict(_load_stock_name_map())  # 兼底：批量抓取名称
            for table in ("stock_daily", "limit_up"):
                for r in self._q(
                    f"SELECT stock_code, name FROM {table} "
                    f"WHERE trade_date=? AND name IS NOT NULL AND name != ''",
                    (trade_date,),
                ):
                    out[r["stock_code"]] = r["name"]   # 当日数据优先
            self._cache[key] = out
            hit = out
        return hit

    def _lhb_stock_codes(self, trade_date: str) -> set[str]:
        """当日龙虎榜出现过的股票代码集合（席位相关个股）。"""
        key = ("lhb_stock_codes", trade_date)
        hit = self._cache.get(key)
        if hit is None:
            rows = self._q(
                "SELECT DISTINCT stock_code FROM lhb_record WHERE trade_date=?",
                (trade_date,),
            )
            hit = {r["stock_code"] for r in rows}
            self._cache[key] = hit
        return hit

    def _stock_detail_rows(self, trade_date: str) -> list[dict]:
        """个股详情页数据：成交额 Top N ∪ 全部席位相关个股。

        席位相关个股即使当日无 stock_daily 快照，也生成页面（走势图 +
        从涨跌停池补充的行情），保证「相关个股」点击后站内可见走势。
        """
        key = ("stock_detail_rows", trade_date)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        rows = self._stock_rows(trade_date, self.top_stocks)
        have = {r["code"] for r in rows}
        names = self._all_stock_names(trade_date)
        lu = {
            r["stock_code"]: r
            for r in self._q(
                "SELECT stock_code, name, pct_chg, turnover, amount FROM limit_up "
                "WHERE trade_date=?",
                (trade_date,),
            )
        }
        for c in sorted(self._lhb_stock_codes(trade_date) - have):
            r = lu.get(c)
            pct = r["pct_chg"] if r else None
            rows.append({
                "code": c,
                "name": names.get(c) or (r["name"] if r else "") or c,
                "close_text": "-",
                "pct_text": f"{pct:+.2f}%" if pct is not None else "-",
                "cls": _cls(pct),
                "amount_text": f"{(r['amount'] or 0) / 1e8:.2f}" if r else "-",
                "turnover_text": f"{(r['turnover'] or 0):.2f}%" if r else "-",
                "pe_text": "-",
                "pb_text": "-",
                "mcap_text": "-",
                "market": _market_prefix(c),
                "snapshot_missing": True,
            })
        self._cache[key] = rows
        return rows

    def _people_rows(self, trade_date: str, i18n: I18n) -> list[dict]:
        meta = _load_seat_meta()
        rows = self._q(
            "SELECT r.operatedept_code code, s.seat_name name, "
            "SUM(CASE WHEN r.side='buy' THEN r.amount ELSE 0 END) buy, "
            "SUM(CASE WHEN r.side='sell' THEN r.amount ELSE 0 END) sell, "
            "COUNT(*) n FROM lhb_record r LEFT JOIN seat s USING(operatedept_code) "
            "WHERE r.trade_date=? "
            "  AND COALESCE(s.seat_name, '') NOT IN ('自然人') "   # 汇总项，非真实席位
            "GROUP BY r.operatedept_code, s.seat_name "
            "ORDER BY buy DESC",
            (trade_date,),
        )
        out = []
        for r in rows:
            raw_buy = r["buy"] or 0
            raw_sell = r["sell"] or 0
            buy, sell = raw_buy / 1e8, raw_sell / 1e8
            net = buy - sell
            code = str(r["code"])
            m = meta.get(code, {})
            alias = m.get("alias", "")
            full = r["name"] or code
            cls = classify_seat(full, raw_buy, raw_sell, r["n"],
                                manual=m.get("classification"))
            if cls == "retail":
                intro = m.get("note") or i18n.t("people.detail.retail_intro")
                tags = m.get("tags") or ["散户聚集", "互联网开户"]
                style = m.get("style") or i18n.t("people.detail.retail_style")
            else:
                intro = m.get("note") or (
                    i18n.t("people.detail.inferred", cls=i18n.t(f"people.cls.{cls}"))
                    if m.get("tags") else ""
                )
                tags = m.get("tags") or []
                style = m.get("style") or ""
            evidence = []
            if m.get("activity_evidence"):
                evidence.append({"k": i18n.t("people.ev.label_activity"),
                                 "v": _ev(i18n, m["activity_evidence"], "activity")})
            if m.get("identity_evidence"):
                evidence.append({"k": i18n.t("people.ev.label_identity"),
                                 "v": _ev(i18n, m["identity_evidence"], "identity")})
            if m.get("classification_method"):
                evidence.append({"k": i18n.t("people.ev.label_method"),
                                 "v": _ev(i18n, m["classification_method"], "method")})
            if m.get("confidence"):
                evidence.append({"k": i18n.t("people.ev.label_confidence"),
                                 "v": _ev(i18n, m["confidence"], "confidence")})
            stats = m.get("stats") or {}
            if stats.get("window"):
                evidence.append({"k": i18n.t("people.ev.label_window"),
                                 "v": str(stats["window"])})
            if m.get("alias_source"):
                evidence.append({"k": i18n.t("people.ev.label_source"),
                                 "v": _ev(i18n, m["alias_source"], "alias_source")})
            out.append({
                "code": code,
                "name": alias or full,          # 列表页优先显示社区别名
                "full_name": full,
                "short_name": alias or _short_seat_name(full),
                "alias": alias,
                "cls": cls,
                "cls_text": i18n.t(f"people.cls.{cls}"),
                "cls_css": f"seat-{cls}",
                "intro": intro,
                "tags": tags,
                "style": style,
                "evidence": evidence,
                "note": m.get("note", ""),
                "confidence": m.get("confidence", ""),
                "identity_evidence": m.get("identity_evidence", ""),
                "activity_evidence": m.get("activity_evidence", ""),
                "buy_text": f"{buy:.2f}",
                "sell_text": f"{sell:.2f}",
                "net_text": f"{net:+.2f}",
                "net_cls": "up" if net > 0 else ("down" if net < 0 else "flat"),
                "records": r["n"],
            })
        return out

    def _person_stocks(self, code: str, trade_date: str) -> list[dict]:
        rows = self._q(
            "SELECT stock_code, "
            "SUM(CASE WHEN side='buy' THEN amount ELSE 0 END) buy, "
            "SUM(CASE WHEN side='sell' THEN amount ELSE 0 END) sell "
            "FROM lhb_record WHERE operatedept_code=? AND trade_date=? "
            "GROUP BY stock_code ORDER BY buy DESC LIMIT 30",
            (code, trade_date),
        )
        if not rows:
            return []
        names = self._all_stock_names(trade_date)
        # 所有席位相关个股都会生成站内详情页（含走势图），链接不再外跳
        have = self._lhb_stock_codes(trade_date)
        out = []
        for r in rows:
            sc = r["stock_code"]
            mkt = _market_prefix(sc)
            out.append({
                "stock_code": sc,
                "stock_name": names.get(sc, ""),
                "market": mkt,
                "has_page": sc in have,
                "trend_url": f"https://quote.eastmoney.com/{mkt}{sc}.html",
                "buy_text": f"{(r['buy'] or 0) / 1e8:.2f}",
                "sell_text": f"{(r['sell'] or 0) / 1e8:.2f}",
            })
        return out

    # ---------------- 资金雷达 ----------------
    def _radar_data(self, trade_date: str) -> tuple[dict, list[dict]]:
        """返回 (按池分组的股票, 连板梯队分布)。"""
        rows = self._q(
            "SELECT stock_code, pool_type, ladder, amount, name, pct_chg, turnover, industry, "
            "first_seal, last_seal, seal_fund, break_times "
            "FROM limit_up WHERE trade_date=? ORDER BY COALESCE(amount, 0) DESC",
            (trade_date,),
        )
        pools: dict[str, list[dict]] = {"up": [], "break": [], "down": [], "strong": []}
        for r in rows:
            pct = r["pct_chg"]
            pools.setdefault(r["pool_type"], []).append({
                "code": r["stock_code"],
                "name": r["name"] or r["stock_code"],
                "pct_text": f"{pct:+.2f}%" if pct is not None else "-",
                "cls": _cls(r["pct_chg"]),
                "amount_text": f"{(r['amount'] or 0) / 1e8:.2f}",
                "turnover_text": f"{(r['turnover'] or 0):.2f}%",
                "ladder": r["ladder"],
                "industry": r["industry"] or "",
                "first_seal": r["first_seal"],
                "last_seal": r["last_seal"],
                "seal_fund": f"{r['seal_fund'] / 1e8:.2f}" if r["seal_fund"] is not None else None,
                "break_times": r["break_times"],
            })
        ladder = [
            {"ladder": r["ladder"], "n": r["n"]}
            for r in self._q(
                "SELECT ladder, COUNT(*) n FROM limit_up "
                "WHERE trade_date=? AND pool_type='up' "
                "GROUP BY ladder ORDER BY ladder DESC",
                (trade_date,),
            )
        ]
        return pools, ladder

    # ---------------- 个股 ----------------
    def _stock_rows(self, trade_date: str, top_n: int) -> list[dict]:
        rows = self._q(
            "SELECT * FROM stock_daily WHERE trade_date=? "
            "ORDER BY COALESCE(amount, 0) DESC, stock_code LIMIT ?",
            (trade_date, top_n),
        )
        out = []
        for r in rows:
            pe, pb = r["pe_ttm"], r["pb"]
            out.append({
                "code": r["stock_code"],
                "name": r["name"] or r["stock_code"],
                "close_text": f"{(r['close'] or 0):.2f}",
                "pct_text": f'{(r["pct_chg"] or 0):+.2f}%',
                "cls": _cls(r["pct_chg"]),
                "amount_text": f"{(r['amount'] or 0) / 1e8:.2f}",
                "turnover_text": f"{(r['turnover'] or 0):.2f}%",
                "pe_text": f"{pe:.1f}" if pe else "-",
                "pb_text": f"{pb:.2f}" if pb else "-",
                "mcap_text": f"{(r['total_mcap'] or 0) / 1e8:.0f}",
                "market": _market_prefix(r["stock_code"]),
                "spark": self._spark_svg(f"stock:{r['stock_code']}", trade_date),
            })
        return out

    def _render(self, template: str, out_path: Path, ctx: dict) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        scripts = {
            "sectors.html": ("sort.js", "filter.js", "map.js"),
            "stocks.html": ("sort.js", "filter.js"),
            "people.html": ("sort.js", "filter.js"),
            "radar.html": ("sort.js", "filter.js", "radar_live.js"),
            "sector.html": ("sort.js",) if ctx.get("members") else (),
            "person.html": ("sort.js",),
        }
        # Cache only self-contained detail pages with explicit data dependencies.
        cache = None
        if template in ("sector.html","stock.html","person.html"):
            import json
            key = json.dumps([self._render_version, template, ctx], ensure_ascii=False,
                             default=lambda obj: dict(obj) if hasattr(obj,"keys") else str(obj))
            cache = self._detail_cache / (hashlib.sha256(key.encode()).hexdigest()+".html")
            if cache.is_file():
                shutil.copyfile(cache,out_path)
                self.reused += 1
                return
        html = self.env.get_template(template).render(
            **ctx, scripts=scripts.get(template, ()))
        from .site_chrome import adapt, hub
        english = ctx["lang"] == "en"
        relative = out_path.relative_to(self.out).parts
        path = "/" + "/".join(relative[1:] if english else relative)
        path = path.removesuffix("index.html")
        if template == "index.html":
            for route in ("/research/", "/workbench/", "/follow/", "/taoguba/"):
                target = out_path.parent / route.strip("/") / "index.html"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(_minify_html(hub(html, route, self.base_path, english,
                                                   self.tgb_archive_url,
                                                   follow=self.follow_archive_url)), encoding="utf-8")
        html = adapt(html, path, self.base_path, english=english, tgb=self.tgb_archive_url)
        out_path.write_text(_minify_html(html), encoding="utf-8")
        if cache:
            from ..operations import atomic
            atomic(cache,out_path.read_bytes())

    def render_seat_lists(self, locale, i18n, trade_date, locales, current_rows):
        rows = self._q("SELECT DISTINCT trade_date FROM lhb_record WHERE trade_date < ? "
                       "ORDER BY trade_date DESC LIMIT 29", (trade_date,))
        routes = [(trade_date, "/people/")] + [
            (row["trade_date"], f'/people/history/{row["trade_date"]}/') for row in rows
        ]
        choices = [(day, self.base_path + locale_prefix(locale) + route) for day, route in routes]
        seat_links = {row["code"] for row in current_rows}
        for day, route in routes:
            context = self._ctx(locale, i18n, title=i18n.t("people.title"),
                                desc=i18n.t("people.subtitle"), path=route,
                                trade_date=day, locales=locales, current="people")
            context.update(seats=current_rows if day == trade_date else self._people_rows(day, i18n),
                           seat_dates=choices, seat_links=seat_links)
            out = self.out / locale_prefix(locale).lstrip("/") / route.strip("/") / "index.html"
            self._render("people.html", out, context)
        return len(routes)

    def render_radar(self, locale, i18n, trade_date, locales, intraday):
        base = self.out / locale_prefix(locale).lstrip("/")
        pools, ladder = self._radar_data(trade_date)
        rctx = self._ctx(locale, i18n, title=i18n.t("radar.title"),
                         desc=i18n.t("radar.subtitle"), path="/radar/",
                         trade_date=trade_date, locales=locales, current="radar")
        rctx["pools"] = pools
        rctx["ladder"] = ladder
        rctx["radar_live_url"] = f"{self.base_path}/radar/live.json"
        radar_run = self._q(
            "SELECT finished_at FROM run_ledger WHERE task='radar' AND trade_date=? "
            "AND status='success' AND schema_version IN ('em-pool-v2','em-pool-v3') "
            "ORDER BY finished_at DESC LIMIT 1", (trade_date,),
        )
        rctx["radar_received_at"] = (
            radar_run[0]["finished_at"][:19].replace("T", " ")
            if radar_run and radar_run[0]["finished_at"] else ""
        )
        down_checks = self._q(
            "SELECT observed_at,eligible,hits_json FROM radar_limit_down_check WHERE trade_date=?",
            (trade_date,),
        )
        if down_checks:
            rctx["down_check"] = {"observed_at": down_checks[0]["observed_at"],
                                  "eligible": down_checks[0]["eligible"],
                                  "hits": json.loads(down_checks[0]["hits_json"])}
        rctx["seal_details"] = {
            pool for pool in ("up", "break")
            if any(row[field] is not None for row in pools[pool]
                   for field in ("first_seal", "last_seal", "seal_fund", "break_times"))
        }
        if intraday:
            names = self._all_stock_names(trade_date)
            detail_codes = {stock["code"] for stock in self._stock_detail_rows(trade_date)}
            status = {}
            for pool in ("up", "break", "down", "strong"):
                for stock in pools[pool]:
                    status.setdefault(stock["code"], pool)
            rctx["intraday"] = {
                **intraday,
                "events": [
                    {**event, "name": names.get(event["code"]) or event["code"],
                     "has_page": event["code"] in detail_codes,
                     "close_pool": status.get(event["code"])}
                    for event in intraday["events"]
                ],
            }
        self._render("radar.html", base / "radar" / "index.html", rctx)

    # ---------------- 构建 ----------------
    def build(self, trade_date: str, locales: tuple[str, ...] = SUPPORTED) -> dict:
        self._cache.clear()
        self.reused = 0
        self._detail_cache = self.out.parent / (".render-cache-" + self.out.name)
        root = Path(__file__).parent
        files = [*root.glob("*.py"), *(root/"templates").glob("*.html")]
        self._render_version = hashlib.sha256(b"".join(
            p.read_bytes() for p in sorted(files) if ".sync-conflict-" not in p.name)).hexdigest()
        if self.out.exists():
            shutil.rmtree(self.out)
        (self.out / "assets").mkdir(parents=True, exist_ok=True)
        self.asset_urls.clear()
        for asset in sorted(_ASSETS.glob("*")):
            if not asset.is_file() or ".sync-conflict-" in asset.name:
                continue
            content = asset.read_bytes()
            digest = hashlib.sha256(content).hexdigest()[:16]
            versioned = f"{asset.stem}.{digest}{asset.suffix}"
            (self.out / "assets" / versioned).write_bytes(content)
            # Keep the legacy URL for pre-upgrade pages and manual diagnostics.
            (self.out / "assets" / asset.name).write_bytes(content)
            self.asset_urls[asset.name] = f"{self.base_path}/assets/{versioned}"
        # GitHub Pages 需要 .nojekyll，否则下划线开头的文件被忽略
        (self.out / ".nojekyll").write_text("", encoding="utf-8")
        # 根目录重定向（项目站点入口）
        (self.out / "index.html").exists() or None

        pages = 0
        intraday = read_intraday(os.environ.get("TIDEWATCH_INTRADAY_DIR", ""), trade_date)
        for loc in locales:
            pages += self._build_locale(loc, I18n(loc), trade_date, locales, intraday)
        return {"pages": pages, "out": str(self.out), "reused": self.reused}

    def _build_locale(self, locale: str, i18n: I18n, trade_date: str,
                      locales: tuple[str, ...], intraday: dict | None) -> int:
        base = self.out / (locale_prefix(locale).lstrip("/") or "")
        rows = self._rows(trade_date, i18n)
        n = 0

        # 首页（数据看板）
        ictx = self._ctx(locale, i18n, title=i18n.t("index.title"),
                         desc=i18n.t("index.lead"), path="/",
                         trade_date=trade_date, locales=locales, current="")
        ictx["dash"] = self._dashboard(trade_date, i18n)
        self._render("index.html", base / "index.html", ictx)
        n += 5

        # 列表页
        ctx = self._ctx(locale, i18n, title=i18n.t("sectors.title"),
                        desc=i18n.t("sectors.subtitle"), path="/sectors/",
                        trade_date=trade_date, locales=locales, current="sectors")
        ctx["sectors"] = rows
        prefix = f"{self.base_path}{locale_prefix(locale)}"
        sdata = self._sector_data(trade_date, i18n, prefix)
        ctx["scope"] = {
            "industry": sum(s["cat"] == "industry" for s in sdata),
            "concept": sum(s["cat"] == "concept" for s in sdata),
            "total": len(sdata),
        }
        ctx["wb"] = sdata
        ctx["wb_json"] = json.dumps(sdata, ensure_ascii=False).replace("<", "\\u003c")
        ctx["map_svg"] = self._sector_map(sdata, i18n)
        ctx["wb_default"] = max(sdata, key=lambda x: x["_amt"]) if sdata else None
        self._render("sectors.html", base / "sectors" / "index.html", ctx)
        n += 1

        # 详情页
        for s in rows:
            dctx = self._ctx(locale, i18n, title=s["name"],
                             desc=f'{s["name"]} {s["ret1_text"]} / {s["ret5_text"]} / {s["ret20_text"]}',
                             path=f'/sectors/{s["code"]}/', trade_date=trade_date,
                             locales=locales, current="sectors")
            s["kline"] = self._kline_svg(f"sector:{s['code']}", trade_date)
            dctx["s"] = s
            member_snapshot = self._q(
                "SELECT snapshot_id,trade_date FROM sector_member_snapshot WHERE sector_code=? "
                "AND source_provider=? ORDER BY trade_date DESC LIMIT 1", (s["code"], MEMBER_SOURCE),
            )
            if member_snapshot:
                dctx["member_date"] = member_snapshot[0]["trade_date"]
                dctx["members"] = self._q(
                    "SELECT stock_code,stock_name FROM sector_member WHERE snapshot_id=? "
                    "ORDER BY stock_code", (member_snapshot[0]["snapshot_id"],),
                )
            self._render("sector.html", base / "sectors" / s["code"] / "index.html", dctx)
            n += 1

        # 游资席位
        prows = self._people_rows(trade_date, i18n)
        n += self.render_seat_lists(locale, i18n, trade_date, locales, prows)

        for s in prows:
            dctx = self._ctx(locale, i18n, title=s["name"],
                             desc=f'{s["name"]} buy {s["buy_text"]} / sell {s["sell_text"]}',
                             path=f'/people/{s["code"]}/', trade_date=trade_date,
                             locales=locales, current="people")
            s["stocks"] = self._person_stocks(s["code"], trade_date)
            dctx["s"] = s
            self._render("person.html", base / "people" / s["code"] / "index.html", dctx)
            n += 1

        # 资金雷达
        self.render_radar(locale, i18n, trade_date, locales, intraday)
        n += 1

        # 个股研究
        srows = self._stock_rows(trade_date, self.top_stocks)
        sctx = self._ctx(locale, i18n, title=i18n.t("stocks.title"),
                         desc=i18n.t("stocks.subtitle"), path="/stocks/",
                         trade_date=trade_date, locales=locales, current="stocks")
        sctx["stocks"] = srows
        self._render("stocks.html", base / "stocks" / "index.html", sctx)
        n += 1
        for s in self._stock_detail_rows(trade_date):
            dctx = self._ctx(locale, i18n, title=f'{s["name"]} {s["code"]}',
                             desc=f'{s["name"]} {s["pct_text"]} PE:{s["pe_text"]}',
                             path=f'/stocks/{s["code"]}/', trade_date=trade_date,
                             locales=locales, current="stocks")
            s["kline"] = self._kline_svg(f"stock:{s['code']}", trade_date)
            dctx["s"] = s
            self._render("stock.html", base / "stocks" / s["code"] / "index.html", dctx)
            n += 1
        return n
