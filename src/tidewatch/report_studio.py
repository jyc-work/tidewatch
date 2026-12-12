"""Generate and publish date-scoped financial posters and their archive."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import struct
import sys
import uuid
from contextlib import closing
from datetime import date, time
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .calendar import is_trading_day
from .report_data import collect
from .utils import ROOT, now_beijing

ASSETS = Path(__file__).with_name("report_assets")
HEIGHTS = (1920, 1440, 1080)
THEMES = ("research", "social")
WIDTH = 1080


def _json(doc):
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def _write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".report-", delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        temp.chmod(0o644)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _index(output: Path):
    dates = sorted((p.parent.name for p in output.glob("????-??-??/manifest.json")), reverse=True)
    jobs = [_read(p) for p in sorted((output / "jobs").glob("????-??-??.json"), reverse=True)]
    _write(output / "index.json", _json({"dates": dates, "jobs": [job for job in jobs if job]}))


def _setup_assets(output: Path, echarts: Path):
    files = {p.name: p.read_bytes() for p in sorted(ASSETS.glob("*")) if p.is_file()}
    files["echarts.min.js"] = echarts.read_bytes()
    license_path = echarts.parent.parent / "LICENSE"
    notice_path = echarts.parent.parent / "NOTICE"
    for path in (license_path, notice_path):
        if path.is_file():
            files[f"echarts-{path.name}.txt"] = path.read_bytes()
    digest = hashlib.sha256()
    for name, content in files.items():
        digest.update(name.encode() + b"\0" + content)
    version = digest.hexdigest()[:16]
    for name in ("echarts.min.js", "poster.css", "poster.js", "studio.css", "studio.js",
                 "echarts-LICENSE.txt", "echarts-NOTICE.txt"):
        if name in files:
            target = output / "assets" / version / name
            if not target.is_file():
                _write(target, files[name])
    index = files["studio.html"].decode().replace("__ASSET_VERSION__", version)
    home = output.parent / "index.html"
    if home.is_file() and output.name == "reports":
        from .render.site_chrome import adapt_studio, install_assets
        install_assets(output.parent)
        index = adapt_studio(index, home.read_text(encoding="utf-8"))
    _write(output / "index.html", index.encode())
    return version


def _render_html(report, day, generated, height, theme, version):
    env = Environment(loader=FileSystemLoader(ASSETS), autoescape=select_autoescape(("html",)))
    return env.get_template("poster.html").render(
        report=report, day=day, generated=generated, height=height, theme=theme,
        assets=f"../../assets/{version}").encode("utf-8")


def screenshot_batch(folder: Path, variants: list[dict]):
    from playwright.sync_api import sync_playwright

    engine = os.environ.get("TIDEWATCH_REPORT_BROWSER", "chromium")
    executable = os.environ.get("TIDEWATCH_REPORT_BROWSER_EXECUTABLE") or None
    if engine not in ("chromium", "firefox"):
        raise ValueError("report browser must be chromium or firefox")
    with sync_playwright() as playwright, getattr(playwright, engine).launch(executable_path=executable) as browser:
        context = browser.new_context(viewport={"width": WIDTH, "height": HEIGHTS[0]},
                                      device_scale_factor=1, locale="zh-CN")
        context.route("http*", lambda route: route.abort())
        page = context.new_page()
        page.set_default_timeout(12000)
        for item in variants:
            page.set_viewport_size({"width": WIDTH, "height": item["height"]})
            page.goto((folder / item["html"]).resolve().as_uri(), wait_until="load")
            page.locator("html[data-ready=true]").wait_for(state="attached")
            layout = page.evaluate("""() => {
              const poster = document.querySelector('#poster');
              const content = poster.querySelector('main').getBoundingClientRect();
              const footer = poster.querySelector('footer').getBoundingClientRect();
              return {width:poster.scrollWidth, height:poster.scrollHeight,
                overflow:content.bottom > footer.top + 1};
            }""")
            if layout["overflow"] or layout["width"] > WIDTH or layout["height"] > item["height"]:
                raise ValueError(f"poster content overflows: {item['html']}: {layout}")
            png = page.screenshot(animations="disabled", scale="css")
            if not png.startswith(b"\x89PNG\r\n\x1a\n") or struct.unpack(">II", png[16:24]) != (WIDTH, item["height"]):
                raise ValueError(f"unexpected PNG dimensions: {item['png']}")
            _write(folder / item["png"], png)


def generate(day, *, database, history, output, archive, echarts, force=False, capture=screenshot_batch):
    """Publish only a complete revision. Prior successful revisions remain available."""
    day = date.fromisoformat(day).isoformat()
    archive.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(archive / "studio.lock.sqlite3", timeout=0)) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        return _generate(day, database, history, output, archive, echarts, force, capture)


def _generate(day, database, history, output, archive, echarts, force, capture):
    pointer = output / day / "manifest.json"
    job = output / "jobs" / f"{day}.json"
    now = now_beijing()
    running = {"date": day, "started_at": now.isoformat(timespec="seconds"), "status": "running"}
    _write(job, _json(running))
    _index(output)
    try:
        version = _setup_assets(output, echarts)
        reports, inputs = collect(database, history, day)
        fingerprint = hashlib.sha256(_json([version, reports, inputs,
            hashlib.sha256(Path(__file__).read_bytes()).hexdigest()])).hexdigest()
        existing = _read(pointer)
        if not force and existing.get("fingerprint") == fingerprint and all(
            (output / day / existing["revision"] / v[fmt]).is_file()
            for v in existing["variants"] for fmt in ("html", "png")
        ):
            manifest = existing
        else:
            revision = now.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
            variants = []
            day_folder = output / day
            day_folder.mkdir(exist_ok=True)
            with TemporaryDirectory(prefix=".render-", dir=day_folder) as temp:
                folder = Path(temp) / revision
                folder.mkdir()
                for report in reports:
                    for theme in THEMES:
                        for height in HEIGHTS:
                            stem = f"{report['key']}-{theme}-{WIDTH}x{height}"
                            item = dict(template=report["key"], title=report["title"], theme=theme,
                                        width=WIDTH, height=height, html=stem+".html", png=stem+".png",
                                        status=report["status"])
                            # Relative asset paths match the published depth via a temporary sibling.
                            html = _render_html(report, day, now.strftime("%Y-%m-%d %H:%M:%S"), height,
                                                theme, version).replace(b"../../assets/", b"../../../assets/")
                            _write(folder / item["html"], html)
                            variants.append(item)
                capture(folder, variants)
                for item in variants:
                    path = folder / item["html"]
                    _write(path, path.read_bytes().replace(b"../../../assets/", b"../../assets/"))
                    if not (folder / item["png"]).is_file():
                        raise OSError(f"capture missing: {item['png']}")
                _write(archive / day / revision / "inputs.json", _json(inputs))
                manifest = dict(date=day, generated_at=now.isoformat(timespec="seconds"),
                                revision=revision, fingerprint=fingerprint, variants=variants,
                                coverage={r["key"]: r["status"] for r in reports})
                _write(folder / "manifest.json", _json(manifest))
                shutil.move(str(folder), str(day_folder / revision))
            _write(pointer, _json(manifest))
        _write(job, _json({**running, "status": "published", "revision": manifest["revision"],
                           "finished_at": now_beijing().isoformat(timespec="seconds")}))
        _index(output)
        return manifest
    except Exception as exc:
        _write(job, _json({**running, "status": "failed", "error": type(exc).__name__,
                           "finished_at": now_beijing().isoformat(timespec="seconds")}))
        _index(output)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--date", type=date.fromisoformat)
    target.add_argument("--auto", action="store_true", help="Generate for today's trading session after close.")
    target.add_argument("--retry", type=date.fromisoformat, metavar="DATE", help="Retry a failed attempt.")
    parser.add_argument("--force", action="store_true", help="Archive a new revision even when inputs match.")
    parser.add_argument("--database", type=Path, default=ROOT / "data/tidewatch.db")
    parser.add_argument("--radar-history", type=Path, default=ROOT / "dist/radar/history")
    parser.add_argument("--out", type=Path, default=ROOT / "dist/reports")
    parser.add_argument("--archive", type=Path, default=ROOT / "data/reports")
    parser.add_argument("--echarts", type=Path, default=ROOT / "data/report-runtime/node_modules/echarts/dist/echarts.min.js")
    args = parser.parse_args(argv)
    now = now_beijing()
    day = args.date or args.retry or now.date()
    if day > now.date() or not is_trading_day(day) or day == now.date() and now.time() < time(15):
        if args.auto:
            return 0
        parser.error("choose a trading day for which the market has closed")
    key = day.isoformat()
    if args.retry and _read(args.out / "jobs" / f"{key}.json").get("status") not in ("failed", "running"):
        parser.error("no failed or interrupted generation found for that date")
    try:
        manifest = generate(key, database=args.database, history=args.radar_history, output=args.out,
                            archive=args.archive, echarts=args.echarts, force=args.force or bool(args.retry))
    except Exception as exc:
        print(f"{key} report generation failed: {exc}", file=sys.stderr)
        return 1
    print(key, manifest["revision"], len(manifest["variants"]), manifest["coverage"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
