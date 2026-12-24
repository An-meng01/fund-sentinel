"""蛋卷基金指数估值快照抓取。

数据源：https://danjuanfunds.com/djapi/index_eva/dj （公开 JSON，需 UA）
返回 60+ 个指数的当前 PE / PB / PE 历史百分位 / PB 历史百分位 / 股息率 / 估值状态。
注意：该接口只给"当前快照"，不提供历史序列；分位是蛋卷按其口径计算的近若干年百分位（0~1 小数）。
"""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timedelta, timezone

URL = "https://danjuanfunds.com/djapi/index_eva/dj"
CN_TZ = timezone(timedelta(hours=8))


class DanjuanError(RuntimeError):
    pass


def _to_float(v):
    if v in (None, "", "--"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _to_pct(v):
    """蛋卷 PE/PB 历史百分位字段：可能是 0~1 小数，也可能是 0~100 百分数。"""
    f = _to_float(v)
    if f is None:
        return None
    return f / 100.0 if f > 1.5 else f


def _to_div_yield(v):
    """蛋卷 yeild 字段固定是百分数（0.4 表示 0.4%），不能按 >1.5 猜测，否则低股息率会放大 100 倍。"""
    f = _to_float(v)
    return None if f is None else f / 100.0


def _norm_date(raw: str, today: str) -> str:
    """蛋卷的 date 字段可能只有 MM-DD：按今天年份补全，若落到未来则回退一年（跨年场景）。"""
    s = str(raw or "").strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return s
    parts = s.replace("/", "-").split("-")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        try:
            t_date = datetime.strptime(today[:10], "%Y-%m-%d").date()
            cand = datetime.strptime(f"{today[:4]}-{int(parts[0]):02d}-{int(parts[1]):02d}", "%Y-%m-%d").date()
            if cand > t_date:
                cand = cand.replace(year=cand.year - 1)
            return cand.isoformat()
        except ValueError:
            return today
    return today


def fetch_index_eva(user_agent: str, timeout: float = 15, retry: int = 2) -> list[dict]:
    req = urllib.request.Request(
        URL,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://danjuanfunds.com/dj-valuation-table-detail/",
        },
    )
    last_err: Exception | None = None
    data = None
    for attempt in range(retry + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retry:
                time.sleep(1.5 * (attempt + 1))
    if data is None:
        raise DanjuanError(str(last_err))
    if data.get("result_code") not in (0, None):
        raise DanjuanError(f"result_code={data.get('result_code')} {data.get('msg')}")
    items = (data.get("data") or {}).get("items") or []
    today = datetime.now(CN_TZ).strftime("%Y-%m-%d")
    out: list[dict] = []
    for it in items:
        code = it.get("index_code")
        if not code:
            continue
        d = _norm_date(str(it.get("date") or ""), today)
        out.append(
            {
                "index_code": code,
                "date": d,
                "name": it.get("name") or code,
                "pe": _to_float(it.get("pe")),
                "pb": _to_float(it.get("pb")),
                "pe_pct": _to_pct(it.get("pe_percentile")),
                "pb_pct": _to_pct(it.get("pb_percentile")),
                "dividend_yield": _to_div_yield(it.get("yeild")),
                "eva_type": it.get("eva_type") or "",
                "source": "danjuan",
            }
        )
    return out