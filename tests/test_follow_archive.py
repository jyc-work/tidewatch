import base64
import json
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from tidewatch.follow_archive import _in_main_shell, build, ingest, integrate_site, main, sync_captures
from tidewatch.follow_capture import inventory, prepare
from tidewatch.render.site_chrome import adapt, hub


def batch():
    authors = [{"id": "a", "name": "示例甲"}, {"id": "b", "name": "示例乙"}]
    notes = []
    calendar = []
    for author in authors:
        for day in ("2026-12-09", "2026-12-10", "2026-12-11"):
            key = author["id"] + day
            notes.append({
                "id": key, "author_id": author["id"], "trade_date": day,
                "published_at": day + "T16:00:00+08:00",
                "title": key, "body": "<script>do not execute</script>",
                "daily_return": "-0.67%", "Cookie": "excluded-secret",
            })
            calendar.append({
                "author_id": author["id"], "contest_id": "sample",
                "trade_date": day, "daily_return": "-0.67%", "note_id": key,
            })
    return {"version": 1, "source": "fulibiji", "observed_at": "2026-12-12T09:00:00+08:00",
            "authors": authors, "notes": notes, "calendar": calendar}


def test_capture_inbox_preserves_details_and_deduplicates_files(tmp_path, monkeypatch):
    database, site = tmp_path / "archive.sqlite3", tmp_path / "site"
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    old = batch()
    original = old["notes"][0]
    original.update(source_reference="复利笔记 /notebook/getNotebookInfoById", body="完整正文", position="41%")
    ingest(database, old)
    update = batch()
    note = update["notes"][0]
    note.update(body="列表摘要", position="", net_assets="800")
    update["list_only_notes"] = [note["id"]]
    loaded = []

    def load_capture(path, observed_at):
        loaded.append(path.name)
        return update | {"observed_at": observed_at}

    monkeypatch.setattr("tidewatch.follow_archive._load_fulibiji_capture", load_capture)
    for name in ("capture.saz", "renamed.saz"):
        path = inbox / name
        path.write_bytes(b"same capture")
        os.utime(path, (1797080000, 1797080000))

    assert sync_captures(inbox, database, site, research_url="/follow/") == 0
    assert sync_captures(inbox, database, site, research_url="/follow/") == 0
    assert loaded == ["capture.saz"]
    html = (site / "index.html").read_text(encoding="utf-8")
    assert "完整正文" in html and "列表摘要" not in html
    assert "41%" in html and "800" in html


def test_atomic_capture_without_fulibiji_responses_is_skipped(tmp_path, capsys):
    from hashlib import sha256
    from io import BytesIO
    from zipfile import ZipFile

    database, site = tmp_path / "archive.sqlite3", tmp_path / "site"
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    raw = BytesIO()
    with ZipFile(raw, "w"):
        pass
    data = raw.getvalue()
    capture = inbox / f"fiddler-{sha256(data).hexdigest()}.saz"
    capture.write_bytes(data)
    assert sync_captures(inbox, database, site, research_url="/follow/", identity_capture=capture) == 0
    assert "Skipped capture without Fulibiji responses" in capsys.readouterr().out
    assert not database.exists()
    assert not site.exists()
    assert sync_captures(inbox, database, site, research_url="/follow/", identity_capture=capture) == 0
    assert not capsys.readouterr().out


def test_original_image_survives_later_detail_and_renders_as_an_asset(tmp_path, monkeypatch):
    from io import BytesIO

    from PIL import Image

    from tidewatch import follow_images

    buffer = BytesIO()
    Image.new("RGB", (6, 9)).save(buffer, format="PNG")
    image = buffer.getvalue()
    uri = "data:image/png;base64," + base64.b64encode(image).decode()
    database, site = tmp_path / "archive.sqlite3", tmp_path / "site"
    initial = batch()
    note = initial["notes"][0].copy()
    ingest(database, initial)
    image_patch = {"version": 1, "source": "fulibiji",
        "notes": [note | {"screenshot": uri, "screenshot_original": "1"}],
        "observed_at": "2026-12-12T10:00:00+08:00",
    }
    ingest(database, image_patch, screenshots_only=True)
    update = initial | {"notes": [note | {"title": "更新后的报单"}],
                        "observed_at": "2026-12-12T11:00:00+08:00"}
    ingest(database, update)
    html = build(database, site).read_text(encoding="utf-8")
    filename = next((site / "screens").glob("*.png"))
    assert filename.read_bytes() == image
    assert "更新后的报单" in html and "data:image/" not in html
    assert f'src="screens/{filename.name}"' in html
    profile = next(page for page in (site / "authors").glob("*/index.html")
                   if "更新后的报单" in page.read_text(encoding="utf-8"))
    assert f'src="../../screens/{filename.name}"' in profile.read_text(encoding="utf-8")

    payload = {"id": note["id"], "notebookDate": note["trade_date"],
               "picture": ["https://fulicupdev.fulibiji.com.cn/test.png?x-oss-process=image%2Fresize"]}
    monkeypatch.setattr(follow_images, "_responses", lambda _: [(0, follow_images.DETAIL, payload)])
    assert follow_images._origin_urls({}, {note["id"]: note}) == {
        note["id"]: ["https://fulicupdev.fulibiji.com.cn/test.png"],
    }
    payload["picture"][0] += "&signature=example"
    assert not follow_images._origin_urls({}, {note["id"]: note})


class FollowArchiveTest(unittest.TestCase):
    def test_chain_and_escaping(self):
        with tempfile.TemporaryDirectory() as root:
            db, site = Path(root) / "data.sqlite3", Path(root) / "site"
            ingest(db, batch())
            ingest(db, batch())
            html = build(db, site).read_text(encoding="utf-8")
            self.assertEqual(len(re.findall(r'<article id="note-', html)), 6)
            for anchor in re.findall(r'<article id="(note-[a-f0-9]+)"', html):
                self.assertEqual(html.count(f'href="#{anchor}"'), 2)
            self.assertIn("&lt;script&gt;", html)
            self.assertNotIn("excluded-secret", html)
            with closing(sqlite3.connect(db)) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM revisions").fetchone()[0], 14)

    def test_revision_and_atomic_rejection(self):
        with tempfile.TemporaryDirectory() as root:
            db, site = Path(root) / "data.sqlite3", Path(root) / "site"
            ingest(db, batch())
            newer = batch()
            newer["observed_at"] = "2026-12-13T09:00:00+08:00"
            newer["notes"][0]["title"] = "修订版报单"
            ingest(db, newer)
            ingest(db, batch())
            html = build(db, site).read_text(encoding="utf-8")
            self.assertIn("修订版报单", html)
            newer["observed_at"] = "2026-12-14T09:00:00+08:00"
            newer["calendar"][0]["note_id"] = newer["notes"][3]["id"]
            with self.assertRaisesRegex(ValueError, "author and trade date"):
                ingest(db, newer)
            self.assertEqual(build(db, site).read_text(encoding="utf-8"), html)

    def test_calendar_source_id_resolves_after_later_note_import(self):
        with tempfile.TemporaryDirectory() as root:
            db, site = Path(root) / "data.sqlite3", Path(root) / "site"
            original = batch()
            later_note = original["notes"].pop(0)
            point = original["calendar"][0]
            point["source_note_id"] = point.pop("note_id")
            ingest(db, original)
            self.assertIn("仅有收益数据", build(db, site).read_text(encoding="utf-8"))
            ingest(db, {"source": "fulibiji", "version": 1,
                        "observed_at": "2026-12-13T09:00:00+08:00", "notes": [later_note]})
            self.assertNotIn("仅有收益数据", build(db, site).read_text(encoding="utf-8"))

    def test_mismatched_source_reference_preserves_report_and_calendar(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            initial = batch()
            candidate = initial["notes"][1]
            point = initial["calendar"][0]
            del point["note_id"]
            point["source_note_id"] = candidate["id"]
            ingest(root / "archive.sqlite3", initial)
            output = build(root / "archive.sqlite3", root / "site").read_text(encoding="utf-8")
            self.assertIn("仅有收益数据", output)
            self.assertIn(candidate["title"], output)

    def test_private_archive_keeps_shared_navigation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "rendered"
            source.mkdir()
            home = root / "home.html"
            home.write_text('<html><head><title>观潮</title><link rel="stylesheet" href="/assets/style.css">'
                            '</head><body><header class="site"><nav class="main site-nav"></nav></header>'
                            '<main></main></body></html>', encoding="utf-8")
            (source / "index.html").write_text('<style id="follow-module-style">.x{}</style>'
                                              '<main class="follow-archive">私有归档</main>', encoding="utf-8")
            main_url = "https://tidewatch.example.test"
            tgb = "https://archive.example.test/"
            self.assertEqual(integrate_site(source, root / "private", home, main_url, tgb), 1)
            page = (root / "private/index.html").read_text(encoding="utf-8")
            self.assertIn('href="/follow/" class="active" aria-current="page"', page)
            self.assertIn(f'href="{tgb}">淘股吧档案</a>', page)
            self.assertIn(f'href="{main_url}/research/" class="active"', page)
            self.assertIn(f'href="{main_url}/assets/style.css"', page)
            self.assertIn('noindex,nofollow', page)
            self.assertIn('私有归档', page)
            self.assertIn(f'url={tgb}follow/', hub(home.read_text(encoding="utf-8"), "/research/", "",
                                                False, tgb, follow=tgb + "follow/"))

    def test_follow_is_a_research_module_with_optional_private_archive(self):
        shell = '<html><head></head><header class="site"><nav class="main site-nav"></nav></header></html>'
        target = "https://archive.example.test/follow/"
        self.assertNotIn("复利笔记", adapt(shell, "/people/"))
        self.assertIn('<a href="/follow/">复利笔记</a>', adapt(shell, "/research/"))
        self.assertIn('href="/follow/" class="active" aria-current="page"', hub(shell, "/follow/", "", False, ""))
        self.assertIn('<a href="/taoguba/">淘股吧档案</a>', hub(shell, "/follow/", "", False, ""))
        self.assertIn('href="/taoguba/" class="active" aria-current="page"',
                      hub(shell, "/taoguba/", "", False, ""))
        self.assertIn('content="0;url=/follow/"', hub(shell, "/research/", "", False, ""))
        self.assertIn(f'<a href="{target}">打开私有档案</a>',
                      hub(shell, "/follow/", "", False, "", follow=target))
        with tempfile.TemporaryDirectory() as root:
            db, site = Path(root) / "data.sqlite3", Path(root) / "site"
            ingest(db, batch())
            public_shell = hub(shell, "/follow/", "", False, "", follow=target)
            self.assertNotIn("示例甲", public_shell)
            integrated = _in_main_shell(public_shell, build(db, site).read_text(encoding="utf-8"))
            self.assertIn('<main class="follow-archive">', integrated)
            self.assertIn("示例甲", integrated)
            self.assertNotIn("打开私有档案", integrated)
            self.assertNotIn("color-scheme:light dark", integrated)

    def test_author_pages_keep_posts_and_format_fields(self):
        with tempfile.TemporaryDirectory() as root:
            db, site = Path(root) / "data.sqlite3", Path(root) / "site"
            sample = batch()
            sample["notes"][0].update(title="。", body=".", daily_return="0.97%", net_assets="80174226",
                                      source_reference="raw archive reference")
            sample["results"] = [{"author_id": "a", "contest_id": "sample", "trade_date": "2026-12-11",
                                  "rank": "1", "group_count": "64", "total_return": "88.08%"}]
            sample["post_pages"] = [{"author_id": "a", "page": "1", "total_pages": "15", "total_posts": "141"}]
            ingest(db, sample)
            build(db, site)
            authors = list((site / "authors").glob("*/index.html"))
            self.assertEqual(len(authors), 2)
            first = next(p.read_text(encoding="utf-8") for p in authors
                         if "示例甲 · 复利笔记" in p.read_text(encoding="utf-8"))
            self.assertNotIn("示例乙", first)
            self.assertIn("2026-12-09 报单记录", first)
            self.assertIn("2026-12-09 16:00", first)
            self.assertIn("+0.97%", first)
            self.assertIn("8,017.42 万", first)
            self.assertIn("1 / 64", first)
            self.assertIn("+88.08%", first)
            self.assertIn("已捕获 1 / 15 页", first)
            self.assertIn('<details class="provenance"><summary>来源：复利笔记', first)

    def test_har_maps_reviewed_response_without_request_credentials(self):
        endpoint = "/notebook/getNotebookInfoById"
        entry = {
            "request": {"url": "https://www.fuyinkeji.top" + endpoint + "?token=excluded-secret"},
            "response": {"status": 200, "content": {
                "text": '{"code":200,"data":{"note":17,"title":"示例"}}',
            }},
        }
        har = {"log": {"entries": [entry]}}
        self.assertEqual(inventory(har), [{
            "entry": 0, "endpoint": endpoint, "data_shape": {"note": "int", "title": "str"},
        }])
        recipe = {"observed_at": "2026-12-12T09:00:00+08:00", "records": [{
            "kind": "notes", "entry": 0, "endpoint": endpoint,
            "fields": {"id": "/note", "title": "/title"},
        }]}
        self.assertEqual(prepare(har, recipe)["notes"], [{"id": "17", "title": "示例"}])
        recipe["records"][0]["endpoint"] = "/notebook/pageFeedByFollow"
        with self.assertRaisesRegex(ValueError, "does not match"):
            prepare(har, recipe)

    def test_har_cli_builds_crosslinks_from_three_captured_endpoints(self):
        follow, detail, calendar = (
            "/notebook/pageFeedByFollow",
            "/notebook/getNotebookInfoById",
            "/sys/umsRate/getInComeCalendar",
        )
        payloads = [
            (follow, {"records": [{"creator": 42, "name": "示例博主"}]}),
            (detail, {"creator": 42, "id": 17, "date": "2026-12-11", "title": "样本报单",
                      "published": "2026-12-11T15:03:00+08:00"}),
            (calendar, [{"creator": 42, "season": "S18", "date": "2026-12-11",
                         "rate": "-0.67%", "note": 17}]),
        ]
        entries = []
        for endpoint, data in payloads:
            encoded = base64.b64encode(json.dumps({"code": 200, "data": data}).encode()).decode()
            entries.append({
                "request": {"url": "https://www.fuyinkeji.top" + endpoint},
                "response": {"status": 200, "content": {"text": encoded, "encoding": "base64"}},
            })
        recipe = {
            "observed_at": "2026-12-12T09:00:00+08:00",
            "records": [
                {"entry": 0, "endpoint": follow, "kind": "authors", "rows": "/records",
                 "fields": {"id": "/creator", "name": "/name"}},
                {"entry": 1, "endpoint": detail, "kind": "notes",
                 "fields": {"author_id": "/creator", "id": "/id", "trade_date": "/date",
                            "title": "/title", "published_at": "/published"}},
                {"entry": 2, "endpoint": calendar, "kind": "calendar",
                 "fields": {"author_id": "/creator", "contest_id": "/season",
                            "trade_date": "/date", "daily_return": "/rate", "note_id": "/note"}},
            ],
        }
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            capture_file, recipe_file = root / "capture.har", root / "mapping.json"
            capture_file.write_text(json.dumps({"log": {"entries": entries}}), encoding="utf-8")
            recipe_file.write_text(json.dumps(recipe), encoding="utf-8")
            args = ["--database", str(root / "archive.sqlite3"), "--site", str(root / "site")]
            self.assertEqual(main(args + ["import-har", str(capture_file), str(recipe_file)]), 0)
            self.assertEqual(main(args + ["build"]), 0)
            html = (root / "site" / "index.html").read_text(encoding="utf-8")
            anchor = re.search(r'<article id="(note-[a-f0-9]+)"', html)[1]
            self.assertEqual(html.count(f'href="#{anchor}"'), 2)
            self.assertIn("-0.67%", html)


def test_defer_capture_build_keeps_pending_until_publish(tmp_path, monkeypatch):
    database, site = tmp_path / "archive.sqlite3", tmp_path / "site"
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    capture = inbox / "reports.saz"
    capture.write_bytes(b"test")
    os.utime(capture, (1797080000, 1797080000))
    monkeypatch.setattr("tidewatch.follow_archive._load_fulibiji_capture",
                        lambda path, observed_at: batch())
    for _ in range(2):
        assert sync_captures(inbox, database, site, research_url="/follow/", defer_build=True) == 0
        assert database.exists() and not site.exists()
        assert (tmp_path / "follow-build.pending").is_file()


def test_calendar_recovery_requires_exact_author_and_day(tmp_path, monkeypatch):
    from scripts import recover_follow_notes as recovery
    source = batch()
    candidates = source.pop("notes")
    for row in source["calendar"]:
        row["source_note_id"] = row.pop("note_id")
    ingest(tmp_path / "archive.sqlite3", source)
    (tmp_path / "input").mkdir()
    (tmp_path / "input" / "saved.saz").touch()
    candidates[1]["author_id"] = "b"
    candidates[2]["trade_date"] = "2026-12-10"
    monkeypatch.setattr(recovery, "read_saz", lambda _: {})
    monkeypatch.setattr(recovery, "observed_batch",
                        lambda *a, **kw: dict(notes=candidates, list_only_notes=[]))
    assert recovery.recover(tmp_path, {}) == 4
    assert not (tmp_path / "follow-build.pending").exists()
    assert recovery.recover(tmp_path, {}, apply=True) == 4
    assert (tmp_path / "follow-build.pending").exists()
    assert recovery.recover(tmp_path, {}) == 0
