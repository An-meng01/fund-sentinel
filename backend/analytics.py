"""组合分析：当前持仓回溯、收益风险指标、集中度与规则化体检。

设计原则（借鉴 ZFundPilot 的分析/风险/体检框架，但按本项目口径重写）：
- 只用本地已有净值与账本，不联网、不用伪基准、不预测收益；
- “组合回溯曲线”用当前持仓市值权重、每日再平衡模拟，不是实际账户历史收益；
- XIRR 只覆盖有账本记录的区间，记录不足 30 天不硬算年化；
- 体检分是规则化结构检查，不是买卖评级，也不把短期收益高低当质量分。
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta
from typing import Any, Iterable

from . import ledger
from .calc import portfolio_snapshot, rebalance_band
from .config import Config
from .db import Database
from .status import build_data_status

PERIODS: tuple[tuple[str, str, int], ...] = (("6m", "近6个月", 183), ("1y", "近1年", 365), ("3y", "近3年", 1095))
DEFAULT_RISK_FREE = 0.015
MIN_TRADING_DAYS = 20
MIN_COVERAGE = 0.80
CURVE_MAX_POINTS = 120
TINY_WEIGHT = 0.015


# --------------------------------------------------------------------------- #
# 纯数学工具
# --------------------------------------------------------------------------- #
def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def xirr(cashflows: Iterable[tuple[date | str, float]]) -> float | None:
    """用二分法求年化内部收益率 XIRR；无解或现金流方向单一返回 None。

    cashflows: [(date, amount)]，负数=资金流出（买入/期初投入），正数=流入（卖出/分红/期末市值）。
    返回小数（0.10 = 10%）。
    """
    flows: list[tuple[date, float]] = []
    for d, amt in cashflows:
        day = d if isinstance(d, date) else _parse_date(d)
        if day is None or amt == 0:
            continue
        flows.append((day, float(amt)))
    if len(flows) < 2 or not any(a < 0 for _, a in flows) or not any(a > 0 for _, a in flows):
        return None
    flows.sort(key=lambda x: x[0])
    t0 = flows[0][0]

    def npv(rate: float) -> float:
        total = 0.0
        for day, amt in flows:
            years = (day - t0).days / 365.0
            try:
                total += amt / ((1.0 + rate) ** years)
            except (OverflowError, ZeroDivisionError):
                return math.copysign(float("inf"), amt)
        return total

    lo, hi = -0.9999, 100.0
    try:
        f_lo, f_hi = npv(lo), npv(hi)
    except (OverflowError, ValueError):
        return None
    if not (math.isfinite(f_lo) and math.isfinite(f_hi)) or f_lo * f_hi > 0:
        # 尝试在更常规区间找符号变化（极端负/正收益场景）
        candidates = [-0.99, -0.9, -0.5, 0.0, 0.5, 2.0, 10.0, 100.0]
        vals = []
        for c in candidates:
            try:
                vals.append((c, npv(c)))
            except (OverflowError, ValueError):
                continue
        bracket = None
        for (r1, v1), (r2, v2) in zip(vals, vals[1:]):
            if v1 == 0:
                return r1
            if v1 * v2 < 0:
                bracket = (r1, r2, v1)
                break
        if bracket is None:
            return None
        lo, hi, f_lo = bracket
        f_hi = npv(hi)

    for _ in range(200):
        mid = (lo + hi) / 2.0
        f_mid = npv(mid)
        if abs(f_mid) < 1e-7 or (hi - lo) < 1e-10:
            return mid
        if f_lo * f_mid <= 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2.0


def _max_drawdown(points: list[tuple[str, float]]) -> tuple[float | None, str | None, str | None]:
    """返回 (最大回撤(负数), 峰值日, 谷值日)。"""
    if len(points) < 2:
        return None, None, None
    peak = points[0][1]
    peak_day = points[0][0]
    mdd = 0.0
    mdd_peak = peak_day
    mdd_trough = peak_day
    for day, value in points:
        if value > peak:
            peak, peak_day = value, day
        if peak > 0:
            dd = value / peak - 1.0
            if dd < mdd:
                mdd, mdd_peak, mdd_trough = dd, peak_day, day
    return round(mdd, 6), mdd_peak, mdd_trough


def _downsample(points: list[tuple[str, float]], max_points: int = CURVE_MAX_POINTS) -> list[dict]:
    if not points:
        return []
    if len(points) <= max_points:
        sampled = points
    else:
        step = (len(points) - 1) / (max_points - 1)
        idxs = sorted({round(i * step) for i in range(max_points)})
        sampled = [points[i] for i in idxs]
        if sampled[-1][0] != points[-1][0]:
            sampled.append(points[-1])
    return [{"d": d, "v": round(v, 4)} for d, v in sampled]


# --------------------------------------------------------------------------- #
# 组合回溯曲线（当前持仓权重、日度再平衡模拟）
# --------------------------------------------------------------------------- #
def _current_weights(snap: dict) -> tuple[dict[str, float], dict[str, str]]:
    """用当前持仓的已确认份额市值计算权重（剔除在途现金），归一化到 1。"""
    values: dict[str, float] = {}
    names: dict[str, str] = {}
    for p in snap.get("positions") or []:
        mv = p.market_value
        if mv is None:
            continue
        nav_value = float(mv) - float(p.in_transit or 0.0)
        if nav_value <= 0:
            continue
        code = p.holding.code
        values[code] = nav_value
        names[code] = p.holding.name
    total = sum(values.values())
    if total <= 0:
        return {}, names
    return {c: v / total for c, v in values.items()}, names


def _load_unit_maps(db: Database, codes: list[str], start: str, end: str) -> tuple[dict[str, dict[str, float]], list[str]]:
    maps: dict[str, dict[str, float]] = {c: {} for c in codes}
    if not codes:
        return maps, []
    placeholders = ",".join("?" for _ in codes)
    rows = db.conn.execute(
        f"SELECT code, date, unit FROM nav WHERE code IN ({placeholders}) AND date>=? AND date<=? "
        "AND unit IS NOT NULL AND unit>0 ORDER BY date",
        (*codes, start, end),
    ).fetchall()
    dates = set()
    for r in rows:
        code = str(r["code"])
        if code in maps:
            maps[code][str(r["date"])] = float(r["unit"])
            dates.add(str(r["date"]))
    return maps, sorted(dates)


def _period_metrics(
    weights: dict[str, float],
    unit_maps: dict[str, dict[str, float]],
    all_dates: list[str],
    start_day: date,
    end_day: date,
    risk_free: float,
) -> dict[str, Any]:
    """计算一个观察窗口的组合模拟指标。"""
    empty = {
        "available": False,
        "reason": "历史净值样本不足，无法计算该窗口指标",
        "start": None,
        "end": None,
        "trading_days": 0,
        "calendar_days": 0,
        "cum_return": None,
        "annualized_return": None,
        "volatility": None,
        "max_drawdown": None,
        "max_drawdown_peak": None,
        "max_drawdown_trough": None,
        "sharpe": None,
        "calmar": None,
        "best_day": None,
        "worst_day": None,
        "curve": [],
    }
    if not weights or not all_dates:
        return empty
    start_s, end_s = start_day.isoformat(), end_day.isoformat()
    ds = [d for d in all_dates if start_s <= d <= end_s]
    if len(ds) < MIN_TRADING_DAYS + 1:
        return empty

    # 从当前持仓权重覆盖率 >= 80% 的第一天开始，避免早期只有一只基金造成失真
    seen: set[str] = set()
    first_idx: int | None = None
    for i, d in enumerate(ds):
        for c in weights:
            if d in unit_maps.get(c, {}):
                seen.add(c)
        if sum(weights[c] for c in seen) >= MIN_COVERAGE:
            first_idx = i
            break
    if first_idx is None:
        return empty
    ds = ds[first_idx:]
    if len(ds) < MIN_TRADING_DAYS + 1:
        return empty

    last: dict[str, float] = {}
    points: list[tuple[str, float]] = []
    daily_returns: list[tuple[str, float]] = []
    value = 1.0
    for idx, d in enumerate(ds):
        day_ret = 0.0
        wsum = 0.0
        for code, w in weights.items():
            units = unit_maps.get(code, {}).get(d)
            prev = last.get(code)
            if units is not None and units > 0:
                if prev is not None and prev > 0:
                    day_ret += w * (units / prev - 1.0)
                wsum += w
                last[code] = units
            elif prev is not None:
                # 停牌/海外节假日：沿用前值，当日收益按 0 处理
                wsum += w
        port_ret = 0.0 if idx == 0 else (day_ret / wsum if wsum > 0 else 0.0)
        if idx > 0:
            daily_returns.append((d, port_ret))
        value *= 1.0 + port_ret
        points.append((d, value))

    first_d = _parse_date(points[0][0])
    last_d = _parse_date(points[-1][0])
    if first_d is None or last_d is None or last_d <= first_d:
        return empty
    calendar_days = (last_d - first_d).days
    trading_days = len(points) - 1
    cum = points[-1][1] - 1.0
    if calendar_days >= 30:
        annualized = (1.0 + cum) ** (365.25 / calendar_days) - 1.0 if cum > -1.0 else -1.0
    else:
        annualized = (1.0 + cum) ** (252.0 / trading_days) - 1.0 if cum > -1.0 else -1.0

    rets = [r for _, r in daily_returns]
    vol = statistics.stdev(rets) * math.sqrt(252.0) if len(rets) >= 2 else None
    mdd, mdd_peak, mdd_trough = _max_drawdown(points)
    sharpe = ((annualized - risk_free) / vol) if (vol is not None and vol > 1e-9) else None
    calmar = (annualized / abs(mdd)) if (mdd is not None and mdd < -1e-9) else None
    best = max(daily_returns, key=lambda x: x[1]) if daily_returns else None
    worst = min(daily_returns, key=lambda x: x[1]) if daily_returns else None

    return {
        "available": True,
        "reason": "",
        "start": points[0][0],
        "end": points[-1][0],
        "trading_days": trading_days,
        "calendar_days": calendar_days,
        "cum_return": round(cum, 6),
        "annualized_return": round(annualized, 6),
        "volatility": round(vol, 6) if vol is not None else None,
        "max_drawdown": round(mdd, 6) if mdd is not None else None,
        "max_drawdown_peak": mdd_peak,
        "max_drawdown_trough": mdd_trough,
        "sharpe": round(sharpe, 3) if sharpe is not None else None,
        "calmar": round(calmar, 3) if calmar is not None else None,
        "best_day": {"date": best[0], "ret": round(best[1], 6)} if best else None,
        "worst_day": {"date": worst[0], "ret": round(worst[1], 6)} if worst else None,
        "curve": _downsample(points),
        "weight_coverage": round(sum(weights[c] for c in seen), 6),
    }


# --------------------------------------------------------------------------- #
# 集中度与结构
# --------------------------------------------------------------------------- #
def _family_key(name: str) -> str:
    try:
        from .strategy import family_key

        return family_key(name)
    except Exception:  # noqa: BLE001
        return str(name)


def build_concentration(snap: dict) -> dict[str, Any]:
    positions = sorted(
        [p for p in (snap.get("positions") or []) if p.weight is not None],
        key=lambda p: -(p.weight or 0.0),
    )
    if not positions:
        return {
            "top": [],
            "families": [],
            "families_duplicated": [],
            "top1": 0.0,
            "top5": 0.0,
            "hhi": 0.0,
            "effective_n": 0.0,
            "tiny_count": 0,
            "tiny_weight": 0.0,
            "platforms": [],
            "categories": [],
        }

    top = [
        {
            "code": p.holding.code,
            "name": p.holding.name,
            "category": p.holding.category,
            "label": p.label,
            "weight": round(float(p.weight or 0.0), 6),
            "value": round(float(p.est_value or 0.0), 2),
        }
        for p in positions[:8]
    ]
    weights = [float(p.weight or 0.0) for p in positions]
    hhi = sum(w * w for w in weights)
    effective_n = (1.0 / hhi) if hhi > 0 else 0.0

    fam: dict[str, dict] = {}
    for p in positions:
        key = _family_key(p.holding.name)
        item = fam.setdefault(key, {"key": key, "name": p.holding.name, "weight": 0.0, "codes": []})
        item["weight"] += float(p.weight or 0.0)
        item["codes"].append({"code": p.holding.code, "name": p.holding.name, "weight": round(float(p.weight or 0.0), 6)})
    families = sorted(fam.values(), key=lambda x: -x["weight"])
    for f in families:
        f["weight"] = round(f["weight"], 6)
        f["top_code"] = f["codes"][0]["code"]
        f["top_name"] = f["codes"][0]["name"]
    duplicated = [
        {"key": f["key"], "name": f["name"], "weight": f["weight"], "codes": f["codes"]}
        for f in families
        if len(f["codes"]) > 1
    ]

    platforms = [
        {
            "key": k,
            "label": v.get("label") or k,
            "weight": round(float(v["value"]) / float(snap["total_value"]), 6) if snap.get("total_value") else 0.0,
            "value": round(float(v["value"]), 2),
        }
        for k, v in (snap.get("by_platform") or {}).items()
    ]
    platforms.sort(key=lambda x: -x["weight"])

    categories = []
    for cat, c in (snap.get("by_category") or {}).items():
        target = c.get("target")
        dev = c.get("deviation")
        band = rebalance_band(target) if target is not None else None
        if target is None:
            status = "未设目标"
        elif dev > band:
            status = "超配"
        elif dev < -band:
            status = "低配"
        else:
            status = "均衡"
        categories.append(
            {
                "key": cat,
                "label": c.get("label") or cat,
                "weight": round(float(c.get("weight") or 0.0), 6),
                "target": target,
                "deviation": round(float(dev), 6) if dev is not None else None,
                "band": band,
                "status": status,
                "value": round(float(c.get("value") or 0.0), 2),
            }
        )
    categories.sort(key=lambda x: -x["weight"])

    tiny = [w for w in weights if w < TINY_WEIGHT]
    return {
        "top": top,
        "families": [
            {"key": f["key"], "name": f["name"], "top_code": f["top_code"], "top_name": f["top_name"], "weight": f["weight"], "size": len(f["codes"])}
            for f in families[:8]
        ],
        "families_duplicated": duplicated,
        "top1": round(weights[0], 6),
        "top5": round(sum(weights[:5]), 6),
        "hhi": round(hhi, 6),
        "effective_n": round(effective_n, 2),
        "tiny_count": len(tiny),
        "tiny_weight": round(sum(tiny), 6),
        "platforms": platforms,
        "categories": categories,
    }


# --------------------------------------------------------------------------- #
# 收益与账本
# --------------------------------------------------------------------------- #
def build_account_summary(db: Database, cfg: Config, snap: dict) -> dict[str, Any]:
    try:
        txns = [t for t in ledger.list_transactions(db, cfg, limit=1000) if t.get("id")]
    except Exception:  # noqa: BLE001
        txns = []
    realized = round(sum(float(t.get("realized_pnl") or 0.0) for t in txns if t.get("kind") == "sell"), 2)
    dates = sorted(str(t["date"]) for t in txns)
    first_date = dates[0] if dates else None
    last_date = dates[-1] if dates else None

    result: dict[str, Any] = {
        "total_value": snap.get("total_value"),
        "total_cost": snap.get("total_cost"),
        "total_pnl": snap.get("total_pnl"),
        "holding_return": snap.get("total_ret"),
        "realized_pnl": realized,
        "txn_count": len(txns),
        "first_txn_date": first_date,
        "last_txn_date": last_date,
        "xirr": None,
        "xirr_reason": "",
        "xirr_days": 0,
    }
    if not txns:
        result["xirr_reason"] = "还没有交易流水，暂不计算账本 XIRR"
        return result

    end_candidates = [d for d in (_parse_date(snap.get("date")), _parse_date(last_date)) if d is not None]
    end_day = max(end_candidates) if end_candidates else None
    start_day = _parse_date(first_date)
    if end_day is None or start_day is None:
        result["xirr_reason"] = "日期无效，暂不计算 XIRR"
        return result
    span = (end_day - start_day).days
    result["xirr_days"] = span
    if span < 30:
        result["xirr_reason"] = f"账本记录仅 {max(0, span)} 天，不足 30 天不计算年化"
        return result

    # 期初持仓成本按首笔流水日计入（funds.yaml 是账本期初基线，不是今日持仓）
    initial_cost = sum(float(h.cost or 0.0) for h in cfg.holdings)
    flows: list[tuple[date, float]] = []
    if initial_cost > 0:
        flows.append((start_day, -initial_cost))
    for t in txns:
        day = _parse_date(t.get("date"))
        if day is None:
            continue
        kind = str(t.get("kind"))
        amt = float(t.get("amount") or 0.0)
        if kind == "buy" and amt > 0:
            flows.append((day, -amt))
        elif kind == "sell" and amt > 0:
            flows.append((day, amt))
        elif kind == "dividend" and amt > 0:
            flows.append((day, amt))
        # confirm / reinvest：现金中性，不另记外部现金流
    total_value = float(snap.get("total_value") or 0.0)
    if total_value > 0:
        flows.append((end_day, total_value))
    value = xirr(flows)
    if value is None:
        result["xirr_reason"] = "现金流方向不足或无解（需至少一笔投入与一笔期末市值）"
    else:
        result["xirr"] = round(value, 6)
        result["xirr_reason"] = "自首笔流水起；期初持仓成本按首笔流水日计入，仅供参考"
    return result


# --------------------------------------------------------------------------- #
# 规则化体检
# --------------------------------------------------------------------------- #
def _status_of(score: int) -> str:
    if score >= 80:
        return "good"
    if score >= 60:
        return "warning"
    return "danger"


def _dim(key: str, name: str, base: int, items: list[dict], summary: str) -> dict:
    score = max(0, min(100, int(round(base - sum(i["deduction"] for i in items if i.get("deduction"))))))
    return {
        "key": key,
        "name": name,
        "score": score,
        "status": _status_of(score),
        "summary": summary,
        "items": items,
    }


def _item(level: str, title: str, detail: str, deduction: int = 0, key: str = "") -> dict:
    return {"level": level, "title": title, "detail": detail, "deduction": int(deduction), "key": key}


def build_health(
    snap: dict,
    concentration: dict,
    periods: dict,
    status: dict,
    strategy_coverage: dict | None = None,
    risk_asset_weight: float | None = None,
) -> dict[str, Any]:
    """四维规则化体检：配置分散 / 波动风险 / 流动性 / 纪律与数据。

    权重：配置 30%、风险 30%、流动性 20%、纪律与数据 20%。
    各维度从 100 分起，按明示规则扣分；不把历史收益高低当作组合质量。
    """
    total_value = float(snap.get("total_value") or 0.0)
    positions = snap.get("positions") or []

    # 1) 配置分散
    a_items: list[dict] = []
    top1 = float(concentration.get("top1") or 0.0)
    top5 = float(concentration.get("top5") or 0.0)
    eff_n = float(concentration.get("effective_n") or 0.0)
    top = concentration.get("top") or []
    if top1 >= 0.25:
        a_items.append(_item("danger", "单只基金集中度偏高", f"{top[0]['name']} 占比 {top1:.1%}，超过 25% 警戒线；单一基金波动会明显影响组合。", 15, "single_fund_high"))
    elif top1 >= 0.15:
        a_items.append(_item("warning", "单只基金集中度偏高", f"{top[0]['name']} 占比 {top1:.1%}，超过 15% 关注线；不一定要卖，但要清楚这是组合最大单一暴露。", 8, "single_fund_warn"))
    if top5 >= 0.60:
        a_items.append(_item("danger", "前五大持仓集中", f"前 5 只合计 {top5:.1%}，组合涨跌主要由少数几只决定。", 10, "top5_high"))
    elif top5 >= 0.45:
        a_items.append(_item("warning", "前五大持仓偏高", f"前 5 只合计 {top5:.1%}，接近一半仓位；关注它们是否同涨同跌。", 5, "top5_warn"))
    if eff_n and eff_n < 8:
        a_items.append(_item("warning", "有效持仓数量偏少", f"按权重平方和折算的有效持仓数约 {eff_n:.1f} 只（分散度参考，不是硬指标）。", 8, "effective_n_low"))
    elif eff_n and eff_n < 12:
        a_items.append(_item("info", "有效持仓数量一般", f"折算有效持仓数约 {eff_n:.1f} 只，持仓较分散但头部仍集中。", 3, "effective_n_mid"))
    tiny_count = int(concentration.get("tiny_count") or 0)
    if tiny_count >= 10:
        a_items.append(_item("info", "碎片化持仓较多", f"{tiny_count} 只基金占比低于 1.5%，合计 {float(concentration.get('tiny_weight') or 0):.1%}；单只策略仍独立有效，但可定期清理长期无逻辑的观察仓。", 3, "fragmented"))
    if not a_items:
        a_items.append(_item("ok", "集中度可控", "单只、前五大与有效持仓数均在设定阈值内。", 0, "ok"))
    a_sum = f"单只最高 {top1:.1%} · 前五 {top5:.1%} · 有效持仓约 {eff_n:.1f} 只" if positions else "暂无持仓"

    # 2) 波动风险（使用 3 年窗口，不足则退到可用窗口）
    r_items: list[dict] = []
    p = periods.get("3y") if periods.get("3y", {}).get("available") else next((x for x in periods.values() if x.get("available")), None)
    base_risk = 100
    if p is None:
        base_risk = 70
        r_items.append(_item("warning", "历史样本不足", "当前持仓可用的共同净值历史不足 20 个交易日，风险维度按中性分 70 处理，待数据积累后再看。", 0, "insufficient_history"))
        r_sum = "历史净值样本不足，暂给中性分"
    else:
        mdd = p.get("max_drawdown")
        vol = p.get("volatility")
        if mdd is not None:
            if mdd <= -0.35:
                r_items.append(_item("danger", "回溯最大回撤较深", f"当前持仓回溯 {p['start']}~{p['end']} 最大回撤 {mdd:.1%}（{p.get('max_drawdown_peak')} → {p.get('max_drawdown_trough')}）。", 25, "drawdown_deep"))
            elif mdd <= -0.25:
                r_items.append(_item("warning", "回溯最大回撤偏大", f"当前持仓回溯最大回撤 {mdd:.1%}，需确认是否能接受这样的账面波动。", 15, "drawdown_high"))
            elif mdd <= -0.15:
                r_items.append(_item("info", "存在中等回撤", f"当前持仓回溯最大回撤 {mdd:.1%}，属于偏稳健组合常见区间。", 4, "drawdown_mid"))
        if vol is not None:
            if vol >= 0.30:
                r_items.append(_item("danger", "年化波动很高", f"回溯年化波动率 {vol:.1%}，净值起伏较大。", 20, "vol_high"))
            elif vol >= 0.20:
                r_items.append(_item("warning", "年化波动偏高", f"回溯年化波动率 {vol:.1%}。", 10, "vol_mid"))
            elif vol >= 0.12:
                r_items.append(_item("info", "年化波动中等", f"回溯年化波动率 {vol:.1%}。", 3, "vol_low"))
        if risk_asset_weight is not None:
            if risk_asset_weight >= 0.90:
                r_items.append(_item("danger", "风险资产占比很高", f"权益/卫星/海外/黄金合计 {risk_asset_weight:.1%}，防守资产很少。", 15, "risk_asset_high"))
            elif risk_asset_weight >= 0.80:
                r_items.append(_item("warning", "风险资产占比偏高", f"权益/卫星/海外/黄金合计 {risk_asset_weight:.1%}。", 8, "risk_asset_warn"))
        if not any(i["deduction"] for i in r_items):
            r_items.append(_item("ok", "回撤与波动可控", f"回溯最大回撤 {mdd:.1%}，年化波动 {vol:.1%}。" if mdd is not None and vol is not None else "回溯风险指标处于设定阈值内。", 0, "ok"))
        r_sum = (
            f"3年回溯最大回撤 {p.get('max_drawdown', 0):.1%} · 年化波动 {p.get('volatility', 0):.1%}"
            if p.get("key") == "3y" or p.get("start")
            else ""
        )
        r_sum = f"回溯最大回撤 {p.get('max_drawdown', 0):.1%} · 年化波动 {p.get('volatility', 0):.1%}"

    # 3) 流动性
    l_items: list[dict] = []
    bond_w = float((concentration.get("categories_map") or {}).get("bond", 0.0))
    # 从 categories 列表取 bond 权重（避免快照结构依赖）
    for item in concentration.get("categories") or []:
        if item.get("key") == "bond":
            bond_w = float(item.get("weight") or 0.0)
    in_transit_w = (float(snap.get("total_in_transit") or 0.0) / total_value) if total_value > 0 else 0.0
    stable_w = bond_w + in_transit_w
    if not positions:
        l_sum = "暂无持仓"
    elif stable_w >= 0.20:
        l_items.append(_item("ok", "流动性缓冲充足", f"债券 {bond_w:.1%}" + (f" + 在途现金 {in_transit_w:.1%}" if in_transit_w > 0 else "") + "，可作为再平衡与应急缓冲；赎回仍按各基金规则到账。", 0, "ok"))
    elif stable_w >= 0.10:
        l_items.append(_item("warning", "流动性缓冲一般", f"债券与在途合计 {stable_w:.1%}，低于 20% 的稳健参考线。", 10, "liquidity_mid"))
    else:
        l_items.append(_item("warning", "流动性缓冲偏低", f"债券与在途合计仅 {stable_w:.1%}，大部分资产随权益波动，急用钱时可能被迫在低点卖出。", 22, "liquidity_low"))
    overseas_w = sum(float(i.get("weight") or 0.0) for i in concentration.get("categories") or [] if i.get("key") == "overseas")
    if overseas_w >= 0.35:
        l_items.append(_item("info", "海外 QDII 占比较高", f"海外 QDII 约 {overseas_w:.1%}，赎回到账通常比境内基金慢，且受汇率与额度影响。", 5, "qdii_high"))
    l_sum = f"债券 {bond_w:.1%}" + (f" · 在途 {in_transit_w:.1%}" if in_transit_w > 0 else "")

    # 4) 纪律与数据
    d_items: list[dict] = []
    status_issues = {i.get("key"): i for i in status.get("issues") or []}
    deductions_map = {
        "missing_nav": (15, "danger"),
        "stale_nav": (8, "warning"),
        "stale_eva": (5, "warning"),
        "no_eva": (5, "warning"),
        "stale_update": (8, "warning"),
    }
    for key in ("missing_nav", "stale_nav", "stale_eva", "no_eva", "stale_update"):
        iss = status_issues.get(key)
        if not iss:
            continue
        pts, lvl = deductions_map[key]
        d_items.append(_item(lvl, iss.get("title", key), iss.get("detail", ""), pts, key))
    cov = strategy_coverage or {}
    total_funds = int(cov.get("total") or 0)
    covered = int(cov.get("covered") or 0)
    missing_strategy = max(0, total_funds - covered)
    if total_funds and missing_strategy:
        d_items.append(_item("warning", "策略覆盖不完整", f"{missing_strategy} 只基金没有逐只策略建议，回退为默认角色策略。", min(15, 3 * missing_strategy), "strategy_missing"))
    if not any(i["deduction"] for i in d_items):
        d_items.append(_item("ok", "数据与纪律正常", f"净值、估值与任务更新及时；逐只策略覆盖 {covered}/{total_funds or covered} 只。" if total_funds else "数据更新及时。", 0, "ok"))
    d_sum = f"策略覆盖 {covered}/{total_funds} 只" if total_funds else (status.get("overall") or "—")

    dims = [
        _dim("allocation", "配置分散", 100, a_items, a_sum),
        _dim("risk", "波动风险", base_risk, r_items, r_sum),
        _dim("liquidity", "流动性", 100, l_items, l_sum),
        _dim("discipline", "纪律与数据", 100, d_items, d_sum),
    ]
    weights_map = {"allocation": 0.30, "risk": 0.30, "liquidity": 0.20, "discipline": 0.20}
    overall = int(round(sum(d["score"] * weights_map[d["key"]] for d in dims)))
    if overall >= 85:
        tier, tier_label = "excellent", "优秀"
    elif overall >= 70:
        tier, tier_label = "good", "良好"
    elif overall >= 55:
        tier, tier_label = "fair", "关注"
    else:
        tier, tier_label = "attention", "需改进"

    flags: list[dict] = []
    for d in dims:
        for it in d["items"]:
            if it["level"] in ("warning", "danger") and it.get("deduction"):
                flags.append({"level": it["level"], "dimension": d["name"], "title": it["title"], "detail": it["detail"]})

    # 目标偏离作为“配置观察”，不直接扣分（避免把大类目标当硬约束）
    observations = []
    for cat in concentration.get("categories") or []:
        if cat.get("target") is None:
            continue
        dev = cat.get("deviation") or 0.0
        band = cat.get("band") or 0.0
        if abs(dev) > band:
            direction = "高于" if dev > 0 else "低于"
            observations.append(
                {
                    "level": "info",
                    "key": cat["key"],
                    "title": f"{cat['label']} {direction}目标",
                    "detail": f"当前 {cat['weight']:.1%} / 目标 {cat['target']:.1%}，偏离 {dev:+.1%}（再平衡带宽 ±{band:.1%}）；仅作配置观察，不冻结该基金自身策略。",
                    "weight": cat["weight"],
                    "target": cat["target"],
                    "deviation": dev,
                    "band": band,
                }
            )

    top_deductions = sorted(
        [it for d in dims for it in d["items"] if it.get("deduction")],
        key=lambda x: -x["deduction"],
    )[:2]
    if top_deductions:
        headline = "主要扣分项：" + "；".join(f"{it['title']}（−{it['deduction']}）" for it in top_deductions) + "。"
    else:
        headline = "各维度暂无明显扣分项；保持定期复核与再平衡纪律即可。"

    return {
        "overall_score": overall,
        "tier": tier,
        "tier_label": tier_label,
        "headline": headline,
        "dimensions": dims,
        "flags": flags,
        "observations": observations,
        "weights": weights_map,
        "disclaimer": "规则化结构体检，基于当前持仓与历史净值回溯，不是收益预测或买卖评级；分数仅用于快速定位需要复核的环节。",
    }


def build_analytics(
    db: Database,
    cfg: Config,
    snap: dict | None = None,
    today: str | None = None,
    strategies: list[dict] | None = None,
    status: dict | None = None,
) -> dict[str, Any]:
    """组装分析页所需的全部数据（纯只读）。"""
    if snap is None:
        snap = portfolio_snapshot(db, cfg)
    if status is None:
        status = build_data_status(db, cfg, snap, today=today)
    analysis_cfg = cfg.settings.get("analysis") if isinstance(cfg.settings.get("analysis"), dict) else {}
    risk_free = float(analysis_cfg.get("risk_free_rate", DEFAULT_RISK_FREE))

    end_day = _parse_date(snap.get("date")) or _parse_date(today) or date.today()
    weights, names = _current_weights(snap)
    periods_out: dict[str, Any] = {}
    if weights:
        earliest = end_day - timedelta(days=max(days for _, _, days in PERIODS))
        unit_maps, all_dates = _load_unit_maps(db, list(weights), earliest.isoformat(), end_day.isoformat())
        for key, label, days in PERIODS:
            start_day = end_day - timedelta(days=days)
            p = _period_metrics(weights, unit_maps, all_dates, start_day, end_day, risk_free)
            p["label"] = label
            p["lookback_days"] = days
            periods_out[key] = p
    else:
        for key, label, days in PERIODS:
            periods_out[key] = {
                "available": False,
                "reason": "暂无持仓市值，无法计算回溯指标",
                "label": label,
                "lookback_days": days,
                "curve": [],
            }

    concentration = build_concentration(snap)
    account = build_account_summary(db, cfg, snap)

    # 风险资产占比：债券与在途现金之外
    total_value = float(snap.get("total_value") or 0.0)
    bond_value = 0.0
    for p in snap.get("positions") or []:
        if p.holding.category == "bond":
            bond_value += float(p.est_value or 0.0)
    risk_asset_weight = max(0.0, (total_value - bond_value - float(snap.get("total_in_transit") or 0.0)) / total_value) if total_value > 0 else None

    coverage = {"total": len(snap.get("positions") or []), "covered": 0}
    if strategies is not None:
        have = {s.get("code") for s in strategies}
        coverage["covered"] = sum(1 for p in snap.get("positions") or [] if p.holding.code in have)

    health = build_health(snap, concentration, periods_out, status, coverage, risk_asset_weight)

    return {
        "as_of": end_day.isoformat(),
        "method": {
            "curve": "当前持仓市值权重、每日再平衡模拟（剔除在途现金；新基金成立前按当时可用持仓归一；QDII 节假日沿用前值）。不是实际账户历史收益。",
            "annualized": "按自然日折算；波动率按 252 个交易日年化；夏普比率无风险利率取 %.2f%%。" % (risk_free * 100),
            "xirr": "仅覆盖有账本记录的区间；期初持仓成本按首笔流水日计入；不足 30 天不计算年化。",
            "health": health["disclaimer"],
        },
        "periods": periods_out,
        "account": account,
        "concentration": concentration,
        "health": health,
        "data_status": status,
        "risk_asset_weight": round(risk_asset_weight, 6) if risk_asset_weight is not None else None,
    }