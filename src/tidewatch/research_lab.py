"""Replay a frozen board-event study and archive its private outputs."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import os
import random
import subprocess
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .utils import ROOT, now_beijing

TEMPLATE = Path(__file__).with_name("research_assets") / "study.html"
GROUPS = ("1", "2", "3", "4", "5+")
FIELDS = {"事件日期", "股票代码", "所属板块", "是否ST", "板序", "入场收盘价", "涨停价",
          "T1日期", "T1是否停牌", "T1是否涨停", "T1最高", "T1最低", "T1开盘", "T1收盘"}
SAMPLE_FIELDS = ("date", "security", "board", "next_date", "status", "promoted",
                 "close_change", "open_gap", "one_price_up")


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _session(raw):
    if not (len(raw) == 8 and raw.isascii() and raw.isdigit()):
        raise ValueError(f"invalid session {raw!r}")
    return date.fromisoformat(raw).isoformat()


def _positive(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def read_sources(source: Path, protocol: dict):
    events, next_days = {}, {}
    sources = protocol["sources"]
    if len(sources) != 8 or len({item["file"] for item in sources}) != 8:
        raise ValueError("expected eight distinct, hash-pinned board exports")
    for expected_board, item in enumerate(sources, 1):
        name = item["file"]
        if Path(name).name != name:
            raise ValueError("source filenames must be local basenames")
        path = source / name
        if _hash(path) != item["sha256"]:
            raise ValueError(f"source hash mismatch: {name}")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not FIELDS <= set(reader.fieldnames or ()):
                raise ValueError(f"missing columns in {name}")
            rows = 0
            for row in reader:
                day = _session(row["事件日期"])
                key = (day, row["股票代码"])
                board = int(row["板序"])
                if key in events:
                    raise ValueError(f"duplicate event {key}")
                if not key[1] or min(board, 8) != expected_board:
                    raise ValueError(f"invalid board file membership {key}")
                if row["T1日期"]:
                    next_day = _session(row["T1日期"])
                    if next_day <= day or next_days.setdefault(day, next_day) != next_day:
                        raise ValueError(f"conflicting T1 dates for {day}")
                events[key] = row
                rows += 1
        if rows != item["rows"]:
            raise ValueError(f"unexpected row count in {name}: {rows}")
    return events, next_days


def sample_events(events, calendar, protocol):
    dates_with_events = {day for day, _ in events}
    for (day, code), row in sorted(events.items()):
        if (row["所属板块"] != "主板" or row["是否ST"] != "否"
                or not protocol["start"] <= day <= protocol["end"]):
            continue
        board = int(row["板序"])
        close = _positive(row["入场收盘价"])
        if close is None or close != _positive(row["涨停价"]):
            raise ValueError(f"T close/limit disagreement: {day} {code}")
        tomorrow = _session(row["T1日期"]) if row["T1日期"] else None
        item = dict(zip(SAMPLE_FIELDS, (day, code, board, tomorrow, "missing", None, None, None, None)))
        if tomorrow and tomorrow != calendar.get(day):
            raise ValueError(f"T1 calendar mismatch: {day} {code}")
        if tomorrow is None or tomorrow not in dates_with_events or tomorrow > protocol["end"]:
            item["status"] = "no_followup"
        elif row["T1是否停牌"] == "是":
            item["status"] = "suspended"
        elif row["T1是否停牌"] == "否" and row["T1是否涨停"] in ("是", "否"):
            close1, open1 = _positive(row["T1收盘"]), _positive(row["T1开盘"])
            if close1 is not None and open1 is not None:
                promoted = row["T1是否涨停"] == "是"
                successor = events.get((tomorrow, code))
                joined = successor is not None and int(successor["板序"]) == board + 1
                if promoted != joined:
                    raise ValueError(f"T1 outcome disagrees with successor: {day} {code}")
                high1, low1 = _positive(row["T1最高"]), _positive(row["T1最低"])
                item.update(status="evaluated", promoted=promoted, close_change=close1 / close - 1,
                            open_gap=open1 / close - 1, one_price_up=(promoted and high1 == low1 == close1)
                            if high1 is not None and low1 is not None else None)
        yield item


def _rate(numerator, denominator):
    return numerator / denominator if denominator else None


def _quantile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * p
    left = math.floor(index)
    return ordered[left] + (ordered[math.ceil(index)] - ordered[left]) * (index - left)


def _summary(rows):
    counts = Counter(r["status"] for r in rows)
    evaluated = [r for r in rows if r["status"] == "evaluated"]
    failed = [r for r in evaluated if not r["promoted"]]
    losses = [r["close_change"] for r in failed]
    opens = [r["open_gap"] for r in failed]
    wins = len(evaluated) - len(failed)
    return dict(candidates=len(rows), counts=dict(sorted(counts.items())), evaluated=len(evaluated),
                promoted=wins, promotion_rate=_rate(wins, len(evaluated)),
                failed=len(failed), failed_close_mean=mean(losses) if losses else None,
                failed_close_p10=_quantile(losses, .1), failed_close_median=median(losses) if losses else None,
                failed_open_median=median(opens) if opens else None,
                failed_tail_rate=_rate(sum(v <= -.05 + 1e-12 for v in losses), len(losses)),
                one_price_up=sum(r["one_price_up"] is True for r in evaluated),
                one_price_unknown=sum(r["one_price_up"] is None for r in evaluated))


def _comparison(sample, draws, seed):
    daily = defaultdict(lambda: [0, 0, 0, 0])
    for row in sample:
        if row["status"] != "evaluated" or (row["board"] != 2 and row["board"] < 4):
            continue
        offset = 0 if row["board"] == 2 else 2
        daily[row["date"]][offset] += int(row["promoted"])
        daily[row["date"]][offset + 1] += 1
    blocks = [daily[day] for day in sorted(daily)]
    if not blocks:
        return dict(status="insufficient", difference=None, ci95=None, dates=0, draws=0, valid_draws=0)
    w2, n2, wh, nh = map(sum, zip(*blocks))
    difference = wh / nh - w2 / n2 if n2 and nh else None
    if difference is None or len(blocks) < 30:
        return dict(status="insufficient", difference=difference, ci95=None,
                    dates=len(blocks), draws=0, valid_draws=0)
    rng = random.Random(seed)
    values = []
    for _ in range(draws):
        a, b, c, d = map(sum, zip(*rng.choices(blocks, k=len(blocks))))
        if b and d:
            values.append(c / d - a / b)
    interval = [_quantile(values, .025), _quantile(values, .975)] if len(values) >= .95 * draws else None
    status = ("supported_in_batch" if interval[0] > 0 else "not_supported") if interval else "insufficient"
    return dict(status=status, difference=difference, ci95=interval, dates=len(blocks),
                draws=draws, valid_draws=len(values))


def analyze(sample, protocol):
    group_rows = {group: [] for group in GROUPS}
    annual = defaultdict(lambda: defaultdict(list))
    for row in sample:
        group = "5+" if row["board"] >= 5 else str(row["board"])
        group_rows[group].append(row)
        annual[row["date"][:4]][group].append(row)
    return dict(groups={key: _summary(rows) for key, rows in group_rows.items()},
                annual={year: {key: _summary(rows) for key, rows in by_group.items()}
                        for year, by_group in sorted(annual.items())},
                primary=_comparison(sample, protocol["draws"], protocol["seed"]),
                population=_summary(sample))


def _write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def generate(source: Path, protocol_file: Path, output: Path):
    output = output.resolve()
    public = (ROOT / "dist").resolve()
    if output == public or public in output.parents:
        raise ValueError("research archive must remain outside the published dist tree")
    protocol = json.loads(protocol_file.read_text(encoding="utf-8"))
    if (protocol["study_id"] != "TW-LAB-001" or protocol["schema"] != 1
            or not 1 <= protocol["draws"] <= 20_000):
        raise ValueError("unsupported research protocol")
    events, calendar = read_sources(source, protocol)
    sample = list(sample_events(events, calendar, protocol))
    result = analyze(sample, protocol)
    hashes = {"protocol": _hash(protocol_file), "engine": _hash(Path(__file__)), "template": _hash(TEMPLATE)}
    version = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()[:16]
    target = output / protocol["study_id"] / version
    if target.is_dir():
        saved = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        if saved["hashes"] != hashes or any(_hash(target / name) != value for name, value in saved["outputs"].items()):
            raise ValueError("archived run failed integrity check")
        return target
    try:
        git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=False, capture_output=True, text=True)
        git_head = git.stdout.strip() if git.returncode == 0 else None
    except FileNotFoundError:
        git_head = None
    manifest = dict(schema=1, study=protocol["study_id"], version=version, visibility="private",
                    generated_at=now_beijing().isoformat(timespec="seconds"), hashes=hashes,
                    git_head=git_head,
                    dataset=protocol["dataset"], files=protocol["sources"],
                    raw_events=len(events), mapped_sessions=len(calendar))
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        # NAS default ACLs may broaden a newly created directory before chmod.
        target.parent.chmod(0o700)
    with TemporaryDirectory(dir=target.parent, prefix=".study-") as temp:
        stage = Path(temp) / version
        stage.mkdir(mode=0o700)
        if os.name == "posix":
            stage.chmod(0o700)
        (stage / "protocol.json").write_bytes(protocol_file.read_bytes())
        _write_json(stage / "results.json", result)
        with (stage / "sample.csv.gz").open("wb") as raw:
            with gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0) as gz:
                with io.TextIOWrapper(gz, encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=SAMPLE_FIELDS)
                    writer.writeheader()
                    writer.writerows(sample)
        env = Environment(loader=FileSystemLoader(TEMPLATE.parent), autoescape=select_autoescape(("html",)))
        env.filters["pct"] = lambda val: "—" if val is None else f"{val:.2%}"
        env.filters["pp"] = lambda val: "—" if val is None else f"{val * 100:+.2f}"
        page = env.get_template(TEMPLATE.name).render(protocol=protocol, manifest=manifest,
                                                       result=result, groups=GROUPS)
        (stage / "index.html").write_text(page, encoding="utf-8")
        manifest["outputs"] = {p.name: _hash(p) for p in sorted(stage.iterdir())}
        _write_json(stage / "manifest.json", manifest)
        os.rename(stage, target)
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Directory of the eight fixed CSV exports.")
    parser.add_argument("--protocol", type=Path, default=ROOT / "docs/research/TW-LAB-001.protocol.json")
    parser.add_argument("--out", type=Path, default=ROOT / "data/research")
    args = parser.parse_args(argv)
    try:
        print(generate(args.source, args.protocol, args.out))
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        parser.exit(1, f"research run failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
