"""天天基金 pingzhongdata 历史净值抓取。

数据源：https://fund.eastmoney.com/pingzhongdata/{code}.js（公开页面脚本）
- Data_netWorthTrend: [{x: 毫秒时间戳, y: 单位净值, equityReturn: 日涨跌%}]
- Data_ACWorthTrend: [[毫秒时间戳, 累计净值]]
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone

URL = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
CN_TZ = timezone(timedelta(hours=8))

_RE_NAV = re.compile(r"Data_netWorthTrend\s*=\s*(\[.*?\]);", re.S)
_RE_ACC = re.compile(r"Data_ACWorthTrend\s*=\s*(\[.*?\]);", re.S)
_RE_NAME = re.compile(r"fS_name\s*=\s*\"(.*?)\"")


class FetchError(RuntimeError):
    pass


def _get(url: str, ua: str, timeout: float, referer: str = "https://fund.eastmoney.com/") -> str:
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Referer": referer, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _ts_to_date(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=CN_TZ).strftime("%Y-%m-%d")


def parse_pingzhong(text: str) -> tuple[str | None, list[tuple[str, float, float | None, float | None]]]:
    """解析 pingzhongdata 文本，返回 (基金名, [(date, unit, acc, daily_pct), ...])。"""
    m = _RE_NAV.search(text)
    if not m:
        raise FetchError("未找到 Data_netWorthTrend（可能是无效基金代码或被限流）")
    nav_raw = json.loads(m.group(1))
    acc_map: dict[str, float] = {}
    m2 = _RE_ACC.search(text)
    if m2:
        try:
            for item in json.loads(m2.group(1)):
                if isinstance(item, (list, tuple)) and len(item) >= 2 and item[1] is not None:
                    acc_map[_ts_to_date(item[0])] = float(item[1])
        except (ValueError, TypeError):
            pass
    rows: list[tuple[str, float, float | None, float | None]] = []
    for item in nav_raw:
        try:
            d = _ts_to_date(item["x"])
            unit = float(item["y"])
        except (KeyError, TypeError, ValueError):
            continue
        eq = item.get("equityReturn")
        # equityReturn 的量纲是"百分数"（-2.21 表示 -2.21%）；缺失、"--" 或脏值只置空涨跌幅，不丢净值。
        pct = None
        if eq not in (None, "", "--"):
            try:
                pct = float(eq) / 100.0
            except (TypeError, ValueError):
                pct = None
        rows.append((d, unit, acc_map.get(d), pct))
    mname = _RE_NAME.search(text)
    name = mname.group(1) if mname else None
    return name, rows


def fetch_nav_history(code: str, user_agent: str, timeout: float = 15, retry: int = 2) -> tuple[str | None, list]:
    last_err: Exception | None = None
    for attempt in range(retry + 1):
        try:
            text = _get(URL.format(code=code), user_agent, timeout)
            return parse_pingzhong(text)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retry:
                time.sleep(1.5 * (attempt + 1))
    raise FetchError(f"{code}: {last_err}")