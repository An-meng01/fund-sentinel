"""低位雷达：扫描全部有估值快照的指数，列出 PE 分位从低到高的候选。"""
from __future__ import annotations

from .config import Config

EVA_LABELS = {"low": "低估", "mid": "正常", "high": "高估"}


def build_radar(db, cfg: Config, top_n: int | None = None, max_percentile: float | None = None) -> list[dict]:
    """返回按 PE 分位升序排列的指数列表。

    max_percentile 为 None 时返回全部（按 top_n 截断）；给定时只保留 pe_pct < max_percentile。
    """
    rcfg = cfg.settings.get("radar", {})
    top_n = top_n if top_n is not None else int(rcfg.get("top_n", 12))
    exclude_types = set(rcfg.get("exclude_types") or [])
    evas = db.latest_eva_map()
    items = []
    for code, r in evas.items():
        if r["pe_pct"] is None or r["eva_type"] in exclude_types:
            continue
        if max_percentile is not None and r["pe_pct"] >= max_percentile:
            continue
        items.append(
            {
                "index_code": code,
                "name": r["name"],
                "pe": r["pe"],
                "pb": r["pb"],
                "pe_pct": r["pe_pct"],
                "pb_pct": r["pb_pct"],
                "dividend_yield": r["dividend_yield"],
                "eva_type": r["eva_type"],
                "date": r["date"],
                "is_tracked": code in set(cfg.tracked_indices()),
            }
        )
    items.sort(key=lambda x: x["pe_pct"])
    return items[:top_n] if top_n and top_n > 0 else items


def _fmt_pct(v, digits: int = 1) -> str:
    return "—" if v is None else f"{float(v):.{digits}%}"


def radar_table(items: list[dict]) -> str:
    if not items:
        return "_暂无估值数据，请先执行 `python -m backend update`。_"
    lines = [
        "| 排名 | 指数 | 代码 | PE | PB | PE分位 | PB分位 | 股息率 | 蛋卷状态 | 持仓关联 |",
        "|---:|---|---|---:|---:|---:|---:|---:|---|---|",
    ]
    for i, it in enumerate(items, 1):
        pe = "—" if it["pe"] is None else f"{float(it['pe']):.2f}"
        pb = "—" if it["pb"] is None else f"{float(it['pb']):.2f}"
        lines.append(
            f"| {i} | {it['name']} | {it['index_code']} | {pe} | {pb} | "
            f"{_fmt_pct(it['pe_pct'])} | {_fmt_pct(it['pb_pct'])} | "
            f"{_fmt_pct(it['dividend_yield'], 2)} | "
            f"{EVA_LABELS.get(it['eva_type'], it['eva_type'] or '—')} | {'★' if it['is_tracked'] else ''} |"
        )
    return "\n".join(lines)