"""Observed Eastmoney F10 reference lists for manually verified sector mappings."""
from __future__ import annotations

import hashlib
import json
import re

from ..utils import now_beijing

SOURCE = "eastmoney-f10-reference"
MAPPINGS = {
    "881121": ("BK1036", "半导体"),
    "881155": ("BK0475", "银行Ⅱ"),
}


def collect_members(store, http, codes) -> dict[str, int]:
    day = now_beijing().date().isoformat()
    references = {}
    for code in codes:
        board, name = MAPPINGS[code]
        items = {}
        total = None
        page = 1
        while total is None or len(items) < total:
            fetched = http.get_with_fallback(
                ["datacenter-web.eastmoney.com"], "/api/data/v1/get",
                params={"reportName": "RPT_F10_CORETHEME_BOARDTYPE", "columns": "ALL",
                        "filter": f'(NEW_BOARD_CODE="{board}")',
                        "pageNumber": page, "pageSize": 100, "source": "HSF10", "client": "PC",
                        "sortColumns": "SECURITY_CODE", "sortTypes": "1"},
            )
            body = fetched.json()
            result = body.get("result") or {}
            count = result.get("count")
            rows = result.get("data")
            if (not body.get("success") or not isinstance(count, int) or count <= 0
                    or (total is not None and count != total)
                    or not isinstance(rows, list) or len(rows) != min(100, count - len(items))):
                raise ValueError(f"{board}: incomplete member list on page {page}")
            total = count
            for row in rows:
                stock = str(row.get("SECURITY_CODE", ""))
                if (row.get("NEW_BOARD_CODE") != board or row.get("BOARD_NAME") != name
                        or row.get("BOARD_TYPE") != "行业" or not re.fullmatch(r"[0-9]{6}", stock)
                        or stock in items):
                    raise ValueError(f"{board}: unexpected member or board identity on page {page}")
                items[stock] = row.get("SECURITY_NAME_ABBR") or stock
            page += 1
        references[code] = items
    with store.transaction():
        for code, items in references.items():
            digest = hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()
            store.conn.execute(
                "INSERT INTO sector_member_snapshot (sector_code,trade_date,source_provider,input_hash) "
                "VALUES (?,?,?,?) ON CONFLICT (sector_code,trade_date,source_provider) "
                "DO UPDATE SET input_hash=excluded.input_hash", (code, day, SOURCE, digest),
            )
            snapshot = store.conn.execute(
                "SELECT snapshot_id FROM sector_member_snapshot "
                "WHERE sector_code=? AND trade_date=? AND source_provider=?", (code, day, SOURCE),
            ).fetchone()[0]
            store.conn.execute("DELETE FROM sector_member WHERE snapshot_id=?", (snapshot,))
            store.conn.executemany(
                "INSERT INTO sector_member (snapshot_id,stock_code,stock_name) VALUES (?,?,?)",
                ((snapshot, stock, name) for stock, name in sorted(items.items())),
            )
    return {code: len(items) for code, items in references.items()}
