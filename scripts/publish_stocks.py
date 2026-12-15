"""Publish only validated stock pages and their assets on the dedicated NAS site."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from tidewatch.pipeline.sectors import resolve_target_date
from tidewatch.render.builder import SiteBuilder
from tidewatch.render.publish import publish
from tidewatch.store.db import Store


def main():
    day = resolve_target_date()
    store = Store(Path("data/tidewatch.db"))
    try:
        codes = {r["stock_code"] for r in store.top_stocks(day, 801)}
        if len(codes) != 800:
            raise ValueError(f"{day}: expected 800 stocks, got {len(codes)}")
        with TemporaryDirectory(dir="data", prefix="stocks-stage-") as tmp:
            root = Path(tmp)
            build, stage = root / "build", root / "public"
            SiteBuilder(store, build, base_url="https://tidewatch.tail0404f8.ts.net").build(day)
            for prefix in ("", "en"):
                stocks = build / prefix / "stocks"
                html = (stocks / "index.html").read_text("utf8")
                if day not in html or any(
                    f"/stocks/{code}/" not in html or not (stocks / code / "index.html").is_file()
                    for code in codes
                ):
                    raise ValueError("incomplete stock pages")
                (stage / prefix).mkdir(parents=True, exist_ok=True)
                stocks.rename(stage / prefix / "stocks")
            (build / "assets").rename(stage / "assets")
            ok, message = publish(stage, Path("dist"), min_pages=1602)
            print(day, message)
            if not ok:
                raise SystemExit(1)
    finally:
        store.close()


if __name__ == "__main__":
    os.umask(0o022)
    main()
