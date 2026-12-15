"""Shared TideWatch navigation and a reversible migration for published pages."""
from __future__ import annotations

import argparse
import json
import re
from html import escape, unescape
from pathlib import Path
from tempfile import NamedTemporaryFile

from .publish import _replace_file

ASSETS = Path(__file__).with_name("assets")
SHARED = ("site-ia.css", "site-ia.js")
PRIMARY = (
    ("market", "/", "市场", "Market"),
    ("themes", "/sectors/", "题材", "Themes"),
    ("funds", "/radar/", "资金", "Funds"),
    ("research", "/research/", "研究", "Research"),
    ("workbench", "/workbench/", "工作台", "Desk"),
)
SECTIONS = {
    "market": (("/", "市场总览", "Overview"), ("/stocks/", "个股", "Stocks"),
               ("/regulatory/", "异动监管", "Regulatory radar")),
    "themes": (("/sectors/", "题材与行业", "Themes and industries"),),
    "funds": (("/radar/", "资金雷达", "Capital radar"), ("/people/", "龙虎榜与席位", "Trading seats")),
    "research": (("/follow/", "复利笔记", "Followed trading journals"),
                 ("/taoguba/", "淘股吧档案", "Taoguba archive"),
                 ("/research/lab/", "策略实验室", "Strategy Lab")),
    "workbench": (("/workbench/", "工作台", "Workbench"), ("/reports/", "图报中心", "Report Studio")),
}
HEADER = re.compile(r'<header class="site"[^>]*>.*?</header>', re.S)
NAV = re.compile(r'<nav class="main site-nav"[^>]*>.*?</nav>', re.S)
SUBNAV = re.compile(r'<nav class="tw-subnav"[^>]*>.*?</nav>', re.S)
ARCHIVE = re.compile(r'<a\b[^>]*href="(https://[^"]+)"[^>]*>\s*(?:淘股吧档案|Taoguba[^<]*)</a>', re.I)
MAIN_OPEN = re.compile(r'<main(?:\s[^>]*)?>', re.I)


def section(path: str) -> str:
    root = path.strip("/").split("/")[0]
    return {"sectors": "themes", "people": "funds", "stocks": "market", "radar": "funds",
            "follow": "research", "taoguba": "research",
            "research": "research", "workbench": "workbench", "reports": "workbench"}.get(root, "market")


def archive_url(html: str) -> str:
    match = ARCHIVE.search(html)
    return unescape(match[1]) if match else ""


def link(url: str, title: str, current: bool = False, *, location: bool = False) -> str:
    active = f' class="active" aria-current="{"location" if location else "page"}"' if current else ""
    return f'<a href="{escape(url, quote=True)}"{active}>{escape(title)}</a>'


def site_url(prefix: str, path: str, english: bool) -> str:
    return prefix + ("/en" if english and path not in ("/reports/", "/regulatory/") else "") + path


def adapt(html: str, path: str, prefix: str = "", *, english: bool = False, tgb: str = "") -> str:
    if not HEADER.search(html):
        return html
    decorated = 'data-tw-ia="1"' in html
    if decorated:
        html = SUBNAV.sub("", html, count=1)
    group = section(path)
    language = 3 if english else 2
    primary = "".join(link(site_url(prefix, item[1], english), item[language], group == item[0],
                           location=path != item[1]) for item in PRIMARY)
    html, count = NAV.subn(f'<nav class="main site-nav" data-tw-ia="1" aria-label="'
                           f'{"Primary" if english else "一级导航"}">{primary}</nav>', html, count=1)
    if not count:
        return html
    secondary_links = [
        link(site_url(prefix, target, english), en if english else zh,
             path == target or (target != "/" and path.startswith(target)), location=path != target)
        for target, zh, en in SECTIONS[group]
        if target != "/research/lab/" or path.startswith("/research/lab/")
    ]
    if len(secondary_links) > 1:
        second = "Section" if english else "二级导航"
        html = html.replace("</header>", f'</header><nav class="tw-subnav" aria-label="{second}">'
                            + "".join(secondary_links) + "</nav>", 1)
    if decorated:
        return html
    assets = f'<link rel="stylesheet" href="{escape(prefix)}/assets/site-ia.css">'
    if path in ("/", "/workbench/") or re.fullmatch(r"/stocks/[0-9]{6}/", path):
        assets += f'<script defer src="{escape(prefix)}/assets/site-ia.js"></script>'
    html = re.sub(r"</head>", lambda _: assets + "</head>", html, count=1, flags=re.I)
    if path == "/":
        html = re.sub(r'(<main(?:\s[^>]*)?>)\s*<p class="eyebrow">.*?</p>\s*<h1>.*?</h1>'
                      r'\s*<p class="lead">.*?</p>', lambda match: match[1] +
                      ("<h1>Market overview</h1>" if english else "<h1>市场总览</h1>"), html,
                      count=1, flags=re.S)
        start = html.find('<div class="kpis">')
        end = html.find("</main>", start) if start >= 0 else -1
        if end > start:
            details = "More market data" if english else "展开更多市场数据"
            archive_note = " (historical archived snapshots)" if english else "（历史归档快照）"
            suffix = html[end:]
            old_date = re.search(r"<div>(?:快照交易日|Snapshot date)[:：]\s*(\d{4}-\d{2}-\d{2})</div>", suffix)
            date_note = ""
            if old_date:
                label = "Archived overview · " if english else "归档概况 · "
                date_note = f'<p class="tw-snapshot">{label}{old_date[1]}</p>'
                suffix = suffix[:old_date.start()] + suffix[old_date.end():]
            html = (html[:start] + '<details class="tw-market-more"><summary>' + details
                    + f'<span class="tw-archive-note">{archive_note}</span></summary>'
                    + date_note + html[start:end].strip() + "</details>" + suffix)
        anomaly = market_snapshot(prefix, english) + panel(prefix, english)
        before_details = html.find('<details class="tw-market-more">')
        if before_details >= 0:
            html = html[:before_details] + anomaly + html[before_details:]
        else:
            html = html.replace("</main>", anomaly + "</main>", 1)
    elif re.fullmatch(r"/stocks/[0-9]{6}/", path):
        html = html.replace("</main>", panel(prefix, english, path.split("/")[2]) + "</main>", 1)
    return html


def market_snapshot(prefix: str, english: bool) -> str:
    titles = ("Limit up", "Failed seal", "Limit down", "Strong") if english else ("涨停", "炸板", "跌停", "强势")
    fields = "".join(f'<div><dt>{label}</dt><dd data-pool="{key}">—</dd></div>'
                     for key, label in zip(("up", "break", "down", "strong"), titles))
    fallback = "Closing snapshot unavailable" if english else "暂无同日收盘快照"
    return (f'<section class="tw-market-snapshot" data-tw-home="2" lang="{"en" if english else "zh-CN"}" '
            f'data-tw-market="{escape(prefix)}/radar/history/">'
            f'<p class="tw-snapshot" data-tw-market-date>{fallback}</p><dl>{fields}</dl></section>')


def panel(prefix: str, english: bool, symbol: str = "") -> str:
    title = "Regulatory snapshot" if english else "异动监管"
    action = "Open radar" if english else "查看雷达"
    empty = "Snapshot unavailable" if english else "暂无可用快照"
    base = escape(prefix)
    target = f"{base}/regulatory/" + (f"?stock={symbol}" if symbol else "")
    info = (f'<p class="tw-snapshot" lang="{"en" if english else "zh-CN"}" '
            f'data-tw-snapshot="{base}/regulatory/summary.json" data-symbol="{symbol}">'
            f'{empty}</p><a class="tw-radar-link" href="{escape(target, quote=True)}">{escape(action)} →</a>')
    if symbol:
        return f'<details id="regulatory" class="tw-regulatory"><summary>{title}</summary>{info}</details>'
    return f'<section class="tw-regulatory" aria-label="{title}"><h2>{title}</h2>{info}</section>'


def status_panel(prefix="", english=False):
    title = "Data availability" if english else "运行状态"
    return (f'<section class="tw-health" data-health="{escape(prefix)}/workbench/status.json">'
            f'<h2>{title}</h2><p role="status"></p><ul></ul></section>')


def hub(home: str, path: str, prefix: str, english: bool, tgb: str, *, follow: str = "") -> str:
    """Build an entry page with the home shell and only links to available features."""
    head = home[:re.search(r"</head>", home, re.I).end()]
    titles = {"/research/": ("研究", "Research"), "/workbench/": ("工作台", "Workbench"),
              "/follow/": ("复利笔记", "Followed trading journals"), "/taoguba/": ("淘股吧档案", "Taoguba archive")}
    title = titles[path][english]
    head = re.sub(r"<title>.*?</title>", f"<title>{title} · TideWatch</title>", head, count=1, flags=re.S)
    head = re.sub(r'<link\b[^>]*rel="(?:canonical|alternate)"[^>]*>', "", head)
    head = re.sub(r'<(?:link|script)\b[^>]*(?:site-ia\.css|site-ia\.js)"[^>]*>(?:</script>)?', "", head)
    header = NAV.sub('<nav class="main site-nav"></nav>', HEADER.search(home)[0], count=1)
    if path in ("/follow/", "/taoguba/"):
        text = ("Open private archive" if english else "打开私有档案")
        unavailable = ("The private archive has not been connected to this site."
                       if english else "此站点还未接入私有档案。")
        target = follow if path == "/follow/" else tgb
        content = link(target, text) if target.startswith("https://") else f"<p>{unavailable}</p>"
        document = f'{head}<body>{header}<main data-follow-module><h1>{title}</h1>{content}</main></body></html>'
        return adapt(document, path, prefix, english=english)
    if path == "/workbench/":
        base = escape(site_url(prefix, "/reports/", english), quote=True)
        if english:
            lead, recent, activity, open_studio, loading = (
                "Review closing reports and check the latest generation runs.", "Latest reports",
                "Recent runs", "Open Report Studio →", "Loading report archive…")
        else:
            lead, recent, activity, open_studio, loading = (
                "收盘后查看当期图报、回看历史归档，核对生成任务。", "最近一期图报",
                "近期生成记录", "打开图报中心 →", "正在读取图报归档…")
        content = (
            f'<h1>{title}</h1><p class="tw-desk-lead">{lead}</p>'
            f'<div class="tw-desk" data-tw-workbench="{base}" lang="{"en" if english else "zh-CN"}">'
            f'<section><div class="tw-desk-heading"><h2>{recent}</h2>{link(base, open_studio)}</div>'
            f'<p class="tw-desk-note" data-desk-reports-status role="status">{loading}</p>'
            '<ul class="tw-desk-rows" data-desk-reports></ul></section>'
            f'<section><div class="tw-desk-heading"><h2>{activity}</h2></div>'
            '<p class="tw-desk-note" data-desk-jobs-status role="status"></p>'
            '<ul class="tw-desk-rows" data-desk-jobs></ul></section></div>'
        )
        content += status_panel(prefix, english)
        return adapt(f'{head}<body>{header}<main>{content}</main></body></html>',
                     path, prefix, english=english, tgb=tgb)
    private_follow = follow.startswith("https://")
    only_archive = tgb.startswith("https://") and not private_follow
    destination = follow if private_follow else tgb if only_archive else site_url(prefix, "/follow/", english)
    label = title if only_archive else ("Followed trading journals" if english else "复利笔记")
    refresh = f'<meta http-equiv="refresh" content="0;url={escape(destination, quote=True)}">'
    return (head.replace("</head>", refresh + "</head>", 1)
            + f'<body>{link(destination, label)}</body></html>')


def install_assets(dist: Path) -> None:
    for name in SHARED:
        source, target = ASSETS / name, dist / "assets" / name
        if not target.exists() or target.read_bytes() != source.read_bytes():
            _replace_file(source, target)


def atomic_text(path: Path, html: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".ia-", delete=False) as handle:
        temp = Path(handle.name)
        handle.write(html.encode("utf-8"))
    try:
        temp.chmod(0o644)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def adapt_studio(html: str, home: str, tgb: str = "") -> str:
    if 'data-tw-ia="1"' in html:
        return adapt(html, "/reports/", tgb=tgb)
    if not HEADER.search(home):
        return html
    common = "".join(re.findall(r'<(?:link rel="stylesheet"|script src=)[^>]*(?:style\.[^"]*\.css|theme\.[^"]*\.js)"[^>]*>(?:</script>)?', home))
    html = html.replace("</head>", common + "</head>", 1)
    header = NAV.sub('<nav class="main site-nav"></nav>', HEADER.search(home)[0], count=1)
    html = re.sub(r"<header\b[^>]*>.*?</header>", lambda _: header, html, count=1, flags=re.S)
    return adapt(html, "/reports/", tgb=tgb)


def migrate(dist: Path, backup: Path) -> int:
    """Migrate the existing bind mount. Originals are kept on first write."""
    homes = {}
    for english, relative in [(False, Path("index.html")), (True, Path("en/index.html"))]:
        if (dist / relative).is_file():
            homes[english] = (dist / relative).read_text(encoding="utf-8")
    state = backup / "index.html"
    original = state.read_text(encoding="utf-8") if state.is_file() else homes[False]
    tgb = archive_url(original)
    install_assets(dist)
    changed = 0
    for english, page in homes.items():
        original_path = backup / ("en/index.html" if english else "index.html")
        shell = original_path.read_text(encoding="utf-8") if original_path.is_file() else page
        for route in ("/research/", "/workbench/", "/follow/", "/taoguba/"):
            destination = dist / ("en" if english else "") / route.strip("/") / "index.html"
            exists = destination.is_file()
            current = destination.read_text(encoding="utf-8") if exists else ""
            if (not exists or route == "/workbench/" and "data-tw-workbench=" not in current or
                    route == "/research/" and 'http-equiv="refresh"' not in current):
                if exists:
                    saved = backup / destination.relative_to(dist)
                    if not saved.exists():
                        _replace_file(destination, saved)
                atomic_text(destination, hub(shell, route, "", english, tgb))
                changed += 1
    for page in dist.rglob("*.html"):
        rel = page.relative_to(dist)
        parts = rel.parts
        english = parts[0] == "en"
        stem = parts[1:] if english else parts
        if stem[0] not in ("stocks", "sectors", "people", "radar", "regulatory", "reports", "index.html"):
            continue
        if stem[0] == "reports" and len(stem) != 2:
            continue  # Posters preserve their exported layout.
        path = "/" + "/".join(stem)
        if path.endswith("index.html"):
            path = path[:-len("index.html")]
        old = page.read_text(encoding="utf-8")
        saved = backup / rel
        source = old
        if path == "/" and 'data-tw-ia="1"' in old and 'data-tw-home="2"' not in old and saved.is_file():
            source = saved.read_text(encoding="utf-8")
        new = adapt_studio(source, original, tgb) if path == "/reports/" else adapt(source, path, english=english, tgb=tgb)
        if old != new:
            if not saved.exists():
                _replace_file(page, saved)
            atomic_text(page, new)
            changed += 1
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--backup", type=Path, default=Path("data/ia-rollback-v1"))
    args = parser.parse_args()
    last = max((args.dist / "regulatory" / "history").glob("????-??-??.json"), default=None)
    if last is not None:
        from ..regulatory_radar import write_market_summary
        data = json.loads(last.read_text(encoding="utf-8"))
        write_market_summary(last.parent.parent, data["date"], data["updated"], data["coverage"], data["rows"])
    print(f"Updated navigation on {migrate(args.dist, args.backup)} pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
