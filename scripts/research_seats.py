"""联网调研游资席位风格（DuckDuckGo HTML，无 API key）。

用途：给 seats.yaml 补充「交易风格」描述提供原始素材。
产出：data/seat_research/{key}.txt（原始搜索摘要，含来源标题）

⚠️ 搜索结果仅为社区讨论，**未经证实**。请人工/AI 整理后再写入 seats.yaml，
   并保留 sources 字段以便追溯。禁止把搜索结果直接当作事实展示。

用法：
    python scripts/research_seats.py            # 调研 seats.yaml 全部席位
    python scripts/research_seats.py --limit 5  # 只跑前 5 个
    python scripts/research_seats.py --query "北京知春路"
"""
from __future__ import annotations

import argparse
import html as htmllib
import pathlib
import re
import sys
import time
import urllib.parse

import requests
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
SEATS = ROOT / "mapping" / "seats.yaml"
OUT = ROOT / "data" / "seat_research"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")


def _clean(s: str) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def _parse_bing(t: str) -> list[tuple[str, str]]:
    out = []
    for it in re.findall(r'<li class="b_algo".*?</li>', t, re.S):
        m = re.search(r'<h2[^>]*>.*?<a[^>]*>(.*?)</a>', it, re.S)
        p = re.search(r'<p[^>]*>(.*?)</p>', it, re.S)
        title = _clean(m.group(1)) if m else ""
        snip = _clean(p.group(1)) if p else ""
        if title:
            out.append((title, snip))
    return out


def _parse_ddg(t: str) -> list[tuple[str, str]]:
    pairs = re.findall(
        r'result__a[^>]*>(.*?)</a>.*?result__snippet[^>]*>(.*?)</a>', t, re.S)
    return [(_clean(a), _clean(b)) for a, b in pairs]


def _parse_so(t: str) -> list[tuple[str, str]]:
    out = []
    for it in re.findall(r'<li class="res-list".*?</li>', t, re.S):
        m = re.search(r'<h3[^>]*>.*?<a[^>]*>(.*?)</a>', it, re.S)
        d = (re.search(r'<p[^>]*class="res-desc"[^>]*>(.*?)</p>', it, re.S)
             or re.search(r'class="res-desc"[^>]*>(.*?)</div>', it, re.S))
        title = _clean(m.group(1)) if m else ""
        snip = _clean(d.group(1)) if d else ""
        if title:
            out.append((title, snip))
    return out


def search(q: str, engine: str = "so") -> list[tuple[str, str]]:
    """返回 [(标题, 摘要)]。默认 360 搜索（国内可访问、结果质量好）；失败返回空。"""
    if engine == "ddg":
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q)
        try:
            r = requests.post(url, headers={"User-Agent": UA}, data={"q": q},
                              timeout=15, proxies={"http": None, "https": None})
        except Exception as e:
            print(f"   ! 请求失败: {type(e).__name__}", file=sys.stderr)
            return []
        return _parse_ddg(r.text) if r.status_code == 200 else []

    if engine == "bing":
        url = ("https://cn.bing.com/search?setlang=zh-CN&q="
               + urllib.parse.quote(q))
        parse = _parse_bing
    else:
        url = "https://www.so.com/s?q=" + urllib.parse.quote(q)
        parse = _parse_so
    try:
        r = requests.get(url, headers={"User-Agent": UA,
                                       "Accept-Language": "zh-CN,zh;q=0.9"},
                         timeout=15, proxies={"http": None, "https": None})
    except Exception as e:
        print(f"   ! 请求失败: {type(e).__name__}", file=sys.stderr)
        return []
    if r.status_code != 200:
        print(f"   ! HTTP {r.status_code}", file=sys.stderr)
        return []
    return parse(r.text)


def queries_for(name: str, alias: str) -> list[str]:
    key = alias or name
    # 去掉"证券/营业部/股份有限公司"等噪音词，提高命中率
    short = re.sub(r"(证券|股份|有限|公司|营业部|责任)", "", name)
    short = short.replace("国泰海通", "国泰君安")
    return [
        f"{key} 游资 席位 风格 特点",
        f"{short} 龙虎榜 操作风格",
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--query", default="")
    ap.add_argument("--cls", default="hot_money",
                    help="只调研该分类（默认 hot_money；传 all 为全部）")
    ap.add_argument("--engine", default="so", choices=["so", "bing", "ddg"])
    ap.add_argument("--sleep", type=float, default=3.0)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)

    if args.query:
        targets = [{"name": args.query, "alias": args.query, "operatedept_code": None}]
    else:
        data = yaml.safe_load(SEATS.read_text(encoding="utf-8")) or {}
        targets = [s for s in data.get("seats", []) if s.get("alias")]
        if args.cls != "all":
            targets = [s for s in targets
                       if (s.get("classification") or "") == args.cls]
        if args.limit:
            targets = targets[:args.limit]

    total = 0
    for i, s in enumerate(targets, 1):
        key = s.get("operatedept_code") or s.get("alias")
        print(f"[{i}/{len(targets)}] {s.get('alias')} ...")
        blocks = []
        for q in queries_for(s["name"], s.get("alias", "")):
            res = search(q, engine=args.engine)
            print(f"   {q!r} -> {len(res)} 条")
            for title, snip in res[:8]:
                blocks.append(f"### {title}\n{snip}\n")
            time.sleep(args.sleep)
        if blocks:
            f = OUT / f"{key}.txt"
            f.write_text(
                f"# 席位: {s.get('alias')}\n# 全名: {s['name']}\n"
                f"# code: {s.get('operatedept_code')}\n"
                f"# ⚠️ 以下为社区讨论摘要，未经证实，仅供整理参考\n\n"
                + "\n".join(blocks),
                encoding="utf-8")
            total += 1
    print(f"\n完成：{total} 个席位有素材 -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
