"""组合计算：市值、盈亏、配置比例、定投倍数、回撤。"""
from __future__ import annotations

from dataclasses import dataclass

from .config import Config, Holding
from .ledger import effective_holdings


@dataclass
class Position:
    holding: Holding
    label: str
    unit: float | None
    nav_date: str | None
    daily_pct: float | None
    market_value: float | None      # 无净值时为 None
    cost: float
    pnl: float | None
    ret: float | None
    weight: float | None            # 占总市值比例
    platform: str = "alipay"
    platform_label: str = "支付宝"
    in_transit: float = 0.0

    @property
    def est_value(self) -> float:
        """无净值时退化为成本（仅用于配置比例估算，不用于盈亏）。"""
        return self.market_value if self.market_value is not None else self.cost


def valuation_score(eva) -> float | None:
    """指数估值综合分：PE/PB 历史分位的等权平均（缺一项时用另一项）。

    同时支持 sqlite3.Row 与 dict；pe_pct / pb_pct 均为 0~1 小数。
    """
    if eva is None:
        return None
    keys = set(eva.keys()) if hasattr(eva, "keys") else set(eva)
    vals = []
    for key in ("pe_pct", "pb_pct"):
        if key in keys:
            v = eva[key]
            if v is not None:
                vals.append(float(v))
    return sum(vals) / len(vals) if vals else None


def rebalance_band(target: float | None) -> float:
    """5/25 再平衡带宽：目标≥20% 用 5 个百分点，小仓位用目标的 25%（更早提示）。"""
    if target is None or target <= 0:
        return 0.05
    return min(0.05, 0.25 * float(target))


def valuation_tier(rules: list[dict], pe_pct: float | None) -> dict | None:
    """按 valuation_dca 规则 tiers 返回命中的档位。"""
    rule = next((r for r in rules if r.get("id") == "valuation_dca"), None)
    if not rule or pe_pct is None:
        return None
    for tier in rule.get("tiers") or []:
        if pe_pct < float(tier.get("below", 2)):
            return tier
    return None


def valuation_multiplier(rules: list[dict], pe_pct: float | None) -> float | None:
    tier = valuation_tier(rules, pe_pct)
    return float(tier.get("mult")) if tier else None


def drawdown_from_high(nav_rows: list, lookback: int) -> tuple[float | None, float | None, float | None]:
    """返回 (回撤, 区间高点, 最新净值)。nav_rows 为按日期升序的 rows（含 unit）；lookback 为回看的交易日数（含最新日）。"""
    clean = [r for r in nav_rows if r["unit"] is not None]
    if not clean:
        return None, None, None
    window = clean[-lookback:] if lookback > 0 else clean
    latest = window[-1]["unit"]
    high = max(r["unit"] for r in window)
    if not high:
        return None, high, latest
    return latest / high - 1.0, high, latest


def portfolio_snapshot(db, cfg: Config) -> dict:
    """基于数据库最新净值计算组合快照。"""
    navs = db.latest_nav_map()
    evas = db.latest_eva_map()
    labels = cfg.category_labels()
    plabels = cfg.platform_labels()
    rows: list[Position] = []
    for h in effective_holdings(db, cfg):
        n = navs.get(h.code)
        unit = n["unit"] if n else None
        in_transit = float(h.in_transit or 0.0)
        # 市值 = 已确认份额 × 最新净值 + 在途金额（在途已扣款未确认份额，不随净值波动）
        mv = round(h.shares * unit + in_transit, 2) if unit is not None else None
        pnl = round(mv - h.cost, 2) if mv is not None else None
        ret = (pnl / h.cost) if (pnl is not None and h.cost > 0) else None
        rows.append(
            Position(
                holding=h,
                label=labels.get(h.category, h.category),
                unit=unit,
                nav_date=n["date"] if n else None,
                daily_pct=n["daily_pct"] if n else None,
                market_value=mv,
                cost=h.cost,
                pnl=pnl,
                ret=ret,
                weight=None,
                platform=h.platform or "alipay",
                platform_label=plabels.get(h.platform or "alipay", h.platform or "alipay"),
                in_transit=in_transit,
            )
        )
    total_value = round(sum(r.est_value for r in rows), 2)
    total_cost = round(sum(r.cost for r in rows), 2)
    for r in rows:
        r.weight = (r.est_value / total_value) if total_value else None

    by_platform: dict[str, dict] = {}
    for r in rows:
        p = by_platform.setdefault(
            r.platform, {"key": r.platform, "label": r.platform_label, "value": 0.0, "cost": 0.0, "pnl": 0.0, "count": 0}
        )
        p["value"] += r.est_value
        p["cost"] += r.cost
        p["pnl"] += r.pnl or 0.0
        p["count"] += 1
    for p in by_platform.values():
        p["value"] = round(p["value"], 2)
        p["cost"] = round(p["cost"], 2)
        p["pnl"] = round(p["pnl"], 2)

    by_cat: dict[str, dict] = {}
    for r in rows:
        c = by_cat.setdefault(
            r.holding.category,
            {"label": r.label, "value": 0.0, "cost": 0.0, "pnl": 0.0, "weight": 0.0, "target": cfg.category_targets().get(r.holding.category)},
        )
        c["value"] += r.est_value
        c["cost"] += r.cost
        c["pnl"] += r.pnl or 0.0
    for c in by_cat.values():
        c["value"] = round(c["value"], 2)
        c["cost"] = round(c["cost"], 2)
        c["pnl"] = round(c["pnl"], 2)
        c["weight"] = (c["value"] / total_value) if total_value else 0.0
        if c["target"] is not None:
            c["deviation"] = c["weight"] - c["target"]
        else:
            c["deviation"] = None

    dates = [r.nav_date for r in rows if r.nav_date]
    eva_dates = [e["date"] for e in evas.values() if e["date"]]
    return {
        "date": max(dates) if dates else None,
        "eva_date": max(eva_dates) if eva_dates else None,
        "positions": rows,
        "total_value": total_value,
        "total_cost": total_cost,
        "total_pnl": round(total_value - total_cost, 2),
        "total_ret": (total_value / total_cost - 1.0) if total_cost > 0 else None,
        "by_category": by_cat,
        "by_platform": by_platform,
        "total_in_transit": round(sum(r.in_transit for r in rows), 2),
        "missing_nav": [r.holding.code for r in rows if r.unit is None],
    }