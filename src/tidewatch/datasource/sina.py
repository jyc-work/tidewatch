"""新浪财经：个股日 K（备用源，避开东财 push2his 的限流）。

接口：
    /quotes_service/api/json_v2.php/CN_MarketData.getKLineData
        ?symbol=sh600000&scale=240&ma=no&datalen=60
    返回标准 JSON：[{day, open, high, low, close, volume}, ...]，按时间升序。

注意：本接口只给 OHLCV，没有成交额（amount），故 amount 置 0。
"""
from __future__ import annotations

from ..http import HttpClient
from .base import Kline

_HOSTS = ["money.finance.sina.com.cn"]


def _prefix(code: str) -> str:
    if code.startswith(("6", "9", "5")):
        return "sh"
    if code.startswith(("4", "8")):
        return "bj"
    return "sz"


class SinaSource:
    name = "sina"

    def __init__(self, http: HttpClient) -> None:
        self.http = http
        self.last_host = _HOSTS[0]

    def stock_kline(self, code: str, days: int = 60) -> list[Kline]:
        path = ("/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
                f"?symbol={_prefix(code)}{code}&scale=240&ma=no&datalen={days}")
        f = self.http.get_with_fallback(_HOSTS, path)
        self.last_host = f.host
        rows = f.json() or []
        out: list[Kline] = []
        for r in rows:
            try:
                out.append(Kline(
                    date=str(r["day"]),
                    open=float(r["open"]), high=float(r["high"]),
                    low=float(r["low"]), close=float(r["close"]),
                    volume=float(r.get("volume") or 0), amount=0.0,
                ))
            except (KeyError, TypeError, ValueError):
                continue
        return out
