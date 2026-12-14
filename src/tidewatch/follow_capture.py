"""Read saved Fiddler responses locally through a reviewed field mapping."""
from __future__ import annotations

import base64
import gzip
from http.client import HTTPResponse
import json
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

ENDPOINTS = {
    "/notebook/pageFeedByFollow", "/notebook/getNotebookInfoById",
    "/wechat/user/getUserProfile", "/sys/umsRate/getInComeCalendar",
    "/sys/umsExplodeOrder/getRankInfoByNoteBookId",
    "/notebook/pageNotebookPersonal", "/sys/umsExplodeOrder/getRankInfo",
    "/follow/following", "/gameConfig/getMyGameConfigListByOpenId",
}
HOST = "www.fuyinkeji.top"
MAX_RESPONSE = 8 * 1024 * 1024
IMAGE_HOSTS = {"fulicupdev.fulibiji.com.cn", "fulicupdev.oss-cn-hangzhou.aliyuncs.com"}
DETAIL = "/notebook/getNotebookInfoById"
CALENDAR = "/sys/umsRate/getInComeCalendar"
FEED = "/notebook/pageFeedByFollow"
PROFILE = "/wechat/user/getUserProfile"
RANK = "/sys/umsExplodeOrder/getRankInfoByNoteBookId"
PERSONAL_POSTS = "/notebook/pageNotebookPersonal"
CONTEST_RANK = "/sys/umsExplodeOrder/getRankInfo"
FOLLOWING = "/follow/following"
CONTEST_CONFIG = "/gameConfig/getMyGameConfigListByOpenId"


class _ArchiveResponse:
    def __init__(self, stream):
        self.stream = stream

    def makefile(self, *_args, **_kwargs):
        return self.stream


def read_saz(path) -> dict:
    """Read supported responses and their URLs in memory, without request headers."""
    entries = []
    with ZipFile(path) as archive:
        for member in sorted(archive.namelist()):
            if not member.startswith("raw/") or not member.endswith("_c.txt"):
                continue
            with archive.open(member) as stream:
                parts = stream.readline(16_384).decode("ascii", errors="replace").split()
            if len(parts) < 3:
                continue
            url = urlsplit(parts[1])
            if url.hostname != HOST or url.scheme != "https" or url.path not in ENDPOINTS:
                continue
            with archive.open(member[:-6] + "_s.txt") as stream, closing(HTTPResponse(_ArchiveResponse(stream))) as response:
                response.begin()
                if response.status != 200:
                    continue
                encoding = response.getheader("Content-Encoding", "identity").lower()
                if encoding == "gzip":
                    with gzip.GzipFile(fileobj=response) as expanded:
                        body = expanded.read(MAX_RESPONSE + 1)
                elif encoding == "identity":
                    body = response.read(MAX_RESPONSE + 1)
                else:
                    raise ValueError(f"Unsupported captured response encoding: {encoding}")
                if len(body) > MAX_RESPONSE:
                    raise ValueError("Captured response exceeds the archive import size limit")
                entries.append({"request": {"url": parts[1]},
                                "response": {"status": 200, "content": {"text": body.decode("utf-8-sig")}}})
    return {"log": {"entries": entries}}


def _responses(har: dict, *, with_query: bool = False):
    for index, entry in enumerate(har["log"]["entries"]):
        url = urlsplit(entry["request"]["url"])
        response = entry["response"]
        if url.hostname != HOST or url.scheme != "https" or url.path not in ENDPOINTS:
            continue
        if response["status"] != 200:
            continue
        content = response.get("content", {})
        text = content.get("text")
        if not text:
            continue
        if content.get("encoding") == "base64":
            text = base64.b64decode(text, validate=True).decode("utf-8-sig")
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict) and str(payload.get("code")) == "200" and "data" in payload:
            item = (index, url.path, payload["data"])
            yield (*item, parse_qs(url.query)) if with_query else item


def _shape(value):
    if isinstance(value, dict):
        return {key: _shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_shape(value[0])] if value else []
    return type(value).__name__


def inventory(har: dict) -> list[dict]:
    return [{"entry": index, "endpoint": endpoint, "data_shape": _shape(data)}
            for index, endpoint, data in _responses(har)]


def _pointer(root, pointer: str):
    if pointer == "":
        return root
    if not pointer.startswith("/"):
        raise ValueError("Expected a JSON pointer beginning with /")
    for part in pointer[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(root, list):
            if not key.isdecimal():
                raise ValueError("Invalid list index in a JSON pointer")
            root = root[int(key)]
        else:
            root = root[key]
    return root


def prepare(har: dict, recipe: dict) -> dict:
    from .follow_archive import FIELDS, SOURCE

    responses = {index: (endpoint, data) for index, endpoint, data in _responses(har)}
    batch = {"version": 1, "source": SOURCE, "observed_at": recipe["observed_at"]}
    for rule in recipe["records"]:
        kind = rule["kind"]
        fields = rule["fields"]
        if kind not in FIELDS or not fields or not set(fields) <= set(FIELDS[kind]) - {"screenshot"}:
            raise ValueError("Mapping contains an unsupported record field")
        response = responses.get(rule["entry"])
        if not response or response[0] != rule["endpoint"]:
            raise ValueError("Mapped HAR entry does not match a captured successful response")
        rows = _pointer(response[1], rule.get("rows", ""))
        if not isinstance(rows, list):
            rows = [rows]
        for row in rows:
            record = {}
            for field, source in fields.items():
                if isinstance(source, dict) and set(source) == {"literal"}:
                    value = source["literal"]
                elif isinstance(source, str):
                    value = _pointer(row, source)
                else:
                    raise ValueError("Expected a JSON pointer or a literal")
                if value is None or isinstance(value, (str, int, float)) and not isinstance(value, bool):
                    record[field] = "" if value is None else str(value)
                else:
                    raise ValueError("Mapped fields must have scalar values")
            batch.setdefault(kind, []).append(record)
    return batch


def _percent(value) -> str:
    if value is None or value == "":
        return ""
    text = str(value)
    return text if text.endswith("%") else text + "%"


def _published(value: str) -> str:
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone(timedelta(hours=8)))
    return parsed.isoformat()


class NoFulibijiResponses(ValueError):
    """The capture has no successful response from an archive endpoint."""


def observed_batch(har: dict, observed_at: str, *, identity: dict | None = None) -> dict:
    """Join verified follow anchors to their authors' reports and contest calendars."""
    sessions = list(_responses(har, with_query=True))
    if not sessions:
        raise NoFulibijiResponses("No successful Fulibiji archive response in this capture")
    if identity is not None:
        # Reuse a full roster captured in the same account before a details-only batch.
        anchors = [row for row in _responses(identity, with_query=True) if row[1] in {PROFILE, FOLLOWING}]
        if not any(row[1] == FOLLOWING for row in sessions):
            sessions = [row for row in anchors if row[1] == FOLLOWING] + sessions
        sessions = [row for row in anchors if row[1] == PROFILE] + sessions
    feed_ids = set()
    profile_ids = {}
    profile_names = {}
    details = {}
    ranks = {}
    calendars = {}
    personal_pages = {}
    contest_results = {}
    roster_pages = {}
    contest_names = {}
    for index, endpoint, data, query in sessions:
        if endpoint == FEED:
            for item in data["list"]:
                source = item.get("sourceNote") or {}
                feed_ids.update(str(key) for key in (item.get("noteId"), item.get("id"), source.get("id"))
                                if key is not None)
        elif endpoint == PROFILE:
            account = query.get("openId", [""])[0]
            public_id = data["baseInfo"].get("oneId")
            if account and public_id:
                profile_ids[account] = str(public_id)
                name = data["baseInfo"].get("gameName") or data["baseInfo"].get("nickname")
                if name:
                    profile_names[account] = name
        elif endpoint == FOLLOWING and query.get("openId"):
            viewer = query["openId"][0]
            roster_pages.setdefault(viewer, {})[int(data["current"])] = data
        elif endpoint == CONTEST_CONFIG and query.get("openId"):
            for contest in data:
                if contest.get("gameSessionName") and contest.get("gameSession") is not None:
                    contest_names[str(contest["gameSession"])] = contest["gameSessionName"]
        elif endpoint == DETAIL:
            details[str(data["id"])] = (index, data)
        elif endpoint == PERSONAL_POSTS and query.get("openId"):
            account = query["openId"][0]
            personal_pages[account, str(data["pageNum"])] = (index, data)
        elif endpoint == CONTEST_RANK and query.get("openId") and query.get("gameSession") and data:
            account, contest = query["openId"][0], query["gameSession"][0]
            if data.get("openId") == account and str(data.get("gameSession")) == contest and data.get("holdDate"):
                contest_results[account, contest, data["holdDate"]] = (index, data)
        elif endpoint == RANK and query.get("notebookId"):
            ranks[query["notebookId"][0]] = data
        elif endpoint == CALENDAR and query.get("openId") and query.get("gameSession"):
            calendars[query["openId"][0], query["gameSession"][0]] = (index, data["inComeCalendarList"])
    if len(roster_pages) > 1:
        raise ValueError("Capture the following roster for only one signed-in account")
    roster_names = {
        row["openId"]: row["gameName"]
        for pages in roster_pages.values() for page in pages.values() for row in page["records"]
        if row.get("openId") and row.get("gameName")
    }
    followed = set(roster_names) or {details[key][1]["openid"] for key in feed_ids.intersection(details)}
    if not followed:
        raise ValueError("Capture the following feed and open at least one of its note details")
    authors = {profile_ids[account]: {"id": profile_ids[account],
                                     "name": profile_names.get(account) or roster_names[account],
                                     "roster_name": roster_names[account]}
               for account in roster_names if account in profile_ids}
    notes, days, pages, results = {}, [], [], []
    list_notes = {}
    for (account, number), (index, page) in personal_pages.items():
        if account not in followed or account not in profile_ids:
            continue
        pages.append({
            "author_id": profile_ids[account], "page": number, "total_pages": str(page["totalPage"]),
            "total_posts": str(page["total"]), "source_reference": f"{PERSONAL_POSTS} · 归档记录 {index}",
        })
        for item in page["list"]:
            if item.get("openid") == account and item.get("id") is not None:
                list_notes[str(item["id"])] = (index, item)
    for key, (index, item) in (list_notes | details).items():
        account = item["openid"]
        if account not in followed:
            continue
        if account not in profile_ids:
            raise ValueError("Capture the profile of each followed author along with the report")
        author = profile_ids[account]
        authors.setdefault(author, {"id": author, "name": profile_names.get(account) or item["gameName"]})
        rank = ranks.get(key, {})
        notes[key] = {
            "id": key, "author_id": author, "published_at": _published(item["createTime"]),
            "trade_date": item.get("notebookDate") or "",
            "contest_id": str(item.get("gameSession") or ""),
            "title": item.get("title") or "实盘报单",
            "body": item.get("content") or "",
            "daily_return": _percent(rank.get("todayEarningRate")),
            "net_assets": str(rank.get("totalAssets", "")),
            "position": _percent(rank.get("stockPercent")),
            "cash_flow": str(rank.get("todayDeposit", "")),
            "source_reference": f"复利笔记 {DETAIL if key in details else PERSONAL_POSTS} · 归档记录 {index}",
        }
    for (account, contest, day), (index, result) in contest_results.items():
        if account in followed and account in profile_ids:
            results.append({
                "author_id": profile_ids[account], "contest_id": contest, "trade_date": day,
                "rank": str(result.get("rank") or "—"), "group_count": str(result.get("groupCount") or ""),
                "contest_name": contest_names.get(contest, f"S{contest}"),
                "group_type": str(result.get("groupType", "")),
                "total_return": _percent(result.get("totalEarningRate")),
                "total_profit": str(result.get("totalProfitLoss", "")),
                "net_assets": str(result.get("totalAssets", "")),
                "source_reference": f"{CONTEST_RANK} · 归档记录 {index}",
            })
    for (account, contest), (index, calendar) in calendars.items():
        if account not in followed or account not in profile_ids:
            continue
        author = profile_ids[account]
        for point in calendar:
            rate = _percent(point.get("todayEarningRate"))
            if not rate:
                continue
            day = point["holdDate"]
            note_id = str(point.get("notebookId") or "")
            note = notes.get(note_id)
            if note and (note["author_id"] != author or note["trade_date"] != day):
                raise ValueError("Source calendar points to a report for a different author or date")
            if note:
                note["daily_return"] = note["daily_return"] or rate
            days.append({
                "author_id": author, "contest_id": contest, "contest_name": contest_names.get(contest, f"S{contest}"),
                "trade_date": day, "daily_return": rate, "source_note_id": note_id,
                "source_reference": f"复利笔记 {CALENDAR} · 归档记录 {index}",
            })
    if not roster_names and not any(day["source_note_id"] in notes for day in days):
        raise ValueError("Capture the earnings calendar for at least one of the sampled reports")
    if not authors:
        raise ValueError("Open at least one followed author's profile with the captured roster")
    return {"source": "fulibiji", "version": 1, "observed_at": observed_at,
            "authors": list(authors.values()), "notes": list(notes.values()), "calendar": days,
            "post_pages": pages, "results": results,
            "list_only_notes": sorted(key for key in notes if key not in details)}


def attach_saz_screenshots(path, har: dict, batch: dict) -> None:
    notes = {note["id"]: note for note in batch["notes"]}
    wanted = {}
    for _, endpoint, data in _responses(har):
        candidates = [data] if endpoint == DETAIL else data["list"] if endpoint == PERSONAL_POSTS else []
        for detail in candidates:
            key = str(detail.get("id"))
            if key not in notes or not detail.get("picture"):
                continue
            url = urlsplit(detail["picture"][0])
            if url.scheme == "https" and url.hostname in IMAGE_HOSTS:
                wanted.setdefault((url.hostname, url.path), set()).add(key)
    if not wanted:
        return
    with ZipFile(path) as archive:
        for member in archive.namelist():
            if not member.startswith("raw/") or not member.endswith("_c.txt"):
                continue
            with archive.open(member) as stream:
                parts = stream.readline(16_384).decode("ascii", errors="replace").split()
            if len(parts) < 3:
                continue
            url = urlsplit(parts[1])
            key = url.hostname, url.path
            if url.scheme != "https" or key not in wanted:
                continue
            with archive.open(member[:-6] + "_s.txt") as stream, closing(HTTPResponse(_ArchiveResponse(stream))) as response:
                response.begin()
                mime = response.getheader("Content-Type", "").split(";")[0].strip().lower()
                if response.status != 200 or mime not in {"image/png", "image/jpeg"}:
                    continue
                body = response.read(5 * 1024 * 1024 + 1)
            if len(body) > 5 * 1024 * 1024:
                continue
            image = f"data:{mime};base64," + base64.b64encode(body).decode("ascii")
            for note_id in wanted.pop(key):
                notes[note_id]["screenshot"] = image
