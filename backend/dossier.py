"""单只基金研究证据包（dossier）：把本地数据库与配置里可追溯的事实打包成一份 Markdown。

定位（为什么要它）：
- 逐只策略不能靠“拍脑袋”或只写“站上均线”；改策略前必须先看证据、写清规则族、证据、失效条件与复核触发；
- 本模块只输出 DB / 配置中有来源与日期的数据，不给主观结论、不推荐买卖；
- DB 没接入的字段（经理、规模、持仓、费率、限购额度等）明确列入“数据缺口”，禁止研究者脑补；
- 末尾“研究者待填”要求补齐 rule_family / evidence / invalidation / review_triggers / as_of，
  写回 config/strategy.yaml 后由 `python -m backend lint` 检查，后续再进入回测闸门。
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .calc import portfolio_snapshot, rebalance_band
from .config import Config, Holding, fund_type_info
from .db import Database
from .strategy import build_strategies, fund_spec, holding_role

_RULE_FAMILY_HINTS = {
    "bond": [
        "hold_carry：持有吃票息 + 大类再平衡（不因回撤加仓、不做网格）",
        "duration_timing：仅在利率/信用利差证据支持下调整久期（需宏观证据）",
    ],
    "dca_limited": [
        "daily_quota_dca：每日按限额定投，不做网格",
        "limit_change_follow：限购额度/溢价明显变化时才调整额度",
    ],
    "gold": [
        "strategic_gold：目标比例配置 + 慢网格（不看 PE/PB）",
        "trend_exit_gold：跌破长期均线（ma_below）减配 + 目标比例再平衡",
    ],
    "watch": [
        "watch_cleanup：限期补足或合并清理，不配置买入触发",
    ],
    "active": [
        "rebound_tranche：反弹分批兑现（rebound_above / nav_above 卖）+ 回撤控节奏（drawdown_below 买）",
        "trend_confirm：站稳均线确认（ma_above 买）+ 跌破均线退出（ma_below 卖）",
        "quarterly_review：不做价格触发，季度按经理/持仓/风格/相对同类复核",
    ],
    "core_value": [
        "valuation_dca：估值分位决定定投倍数（需 tracked_index 且有指数估值快照）",
        "slow_grid / drawdown_tranche：锚点慢网格，或回撤分档买入（drawdown_below）+ 反弹减仓（rebound_above）",
    ],
    "grid": [
        "slow_grid：锚点 P0 + 波动步长三档",
        "drawdown_tranche：自近 lookback 日高点回撤 pct 分档买入（drawdown_below）+ 自低点反弹减仓（rebound_above）",
    ],
}

SUPPORTED_TRIGGERS = [
    ("nav_below", "买/卖", "nav", "净值回落到 nav（向下穿越当天触发一次）"),
    ("nav_above", "买/卖", "nav", "净值涨到 nav（向上穿越当天触发一次）"),
    ("ma_above", "买/卖", "ma, days", "连续 days 日站上 MA(ma)（第 days 天触发一次）"),
    ("ma_below", "买/卖", "ma, days", "连续 days 日收于 MA(ma) 下方（第 days 天触发一次）"),
    ("drawdown_below", "买/卖", "lookback, pct", "自近 lookback 日高点回撤 ≥ pct（首次达标触发一次，之后不追）"),
    ("rebound_above", "买/卖", "lookback, pct", "自近 lookback 日低点反弹 ≥ pct（首次达标触发一次，之后不追）"),
]

DATA_GAPS = [
    "基金经理 / 任职日期 / 从业年限",
    "基金规模 / 份额变动 / 机构持仓比例",
    "前十大持仓 / 行业分布 / 换手率",
    "管理费 / 托管费 / 销售服务费",
    "申购限购额度与 QDII 溢价率",
    "指数估值（PE/PB）历史序列：DB 仅有最新快照，无法计算分位变化与回测",
]


class DossierError(ValueError):
    """dossier 生成失败（基金不存在等）。"""


# ---------- 数值工具 ----------
def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 10 or len(ys) != n:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return cov / math.sqrt(vx * vy)


def _max_drawdown(points: list[tuple[str, float]]) -> tuple[float | None, str | None, str | None]:
    """返回 (最大回撤负数, 峰值日, 谷底日)。"""
    if len(points) < 2:
        return None, None, None
    peak_d, peak_v = points[0]
    best_dd, best_peak, best_trough = 0.0, None, None
    for d, v in points:
        if v > peak_v:
            peak_v, peak_d = v, d
        dd = v / peak_v - 1.0 if peak_v > 0 else 0.0
        if dd < best_dd:
            best_dd, best_peak, best_trough = dd, peak_d, d
    if best_peak is None:
        return None, None, None
    return best_dd, best_peak, best_trough


def _annualized_vol(units: list[float]) -> float | None:
    if len(units) < 21:
        return None
    rets = [units[i] / units[i - 1] - 1.0 for i in range(1, len(units))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var) * math.sqrt(252)


def _period_return(points: list[tuple[str, float]], days: int) -> float | None:
    if len(points) < 2:
        return None
    last_d, last_v = points[-1]
    try:
        cutoff = (date.fromisoformat(last_d) - timedelta(days=days)).isoformat()
    except ValueError:
        return None
    start_v = next((v for d, v in points if d >= cutoff), None)
    if start_v is None or start_v <= 0:
        return None
    return last_v / start_v - 1.0


def _ma(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def price_stats(db: Database, code: str) -> dict[str, Any]:
    """从本地净值历史计算走势/风险统计（所有数字都可追溯到数据日期）。"""
    rows = [(str(r["date"]), float(r["unit"])) for r in db.nav_history(code) if r["unit"] is not None and float(r["unit"]) > 0]
    out: dict[str, Any] = {
        "bars": len(rows),
        "first_date": rows[0][0] if rows else None,
        "last_date": rows[-1][0] if rows else None,
        "latest": round(rows[-1][1], 4) if rows else None,
    }
    if not rows:
        return out
    units = [u for _, u in rows]
    last = units[-1]
    out.update(
        {
            "ret_20d": _period_return(rows, 30),
            "ret_60d": _period_return(rows, 91),
            "ret_1y": _period_return(rows, 365),
            "ret_3y": _period_return(rows, 1095),
            "ret_since_first": (last / units[0] - 1.0) if units[0] > 0 else None,
        }
    )
    dd_all, peak_all, trough_all = _max_drawdown(rows)
    out["max_drawdown_all"] = dd_all
    out["max_drawdown_all_peak"] = peak_all
    out["max_drawdown_all_trough"] = trough_all
    dd_1y, p1, t1 = _max_drawdown([(d, u) for d, u in rows if d >= (date.fromisoformat(rows[-1][0]) - timedelta(days=365)).isoformat()])
    out["max_drawdown_1y"] = dd_1y
    out["max_drawdown_1y_peak"] = p1
    out["max_drawdown_1y_trough"] = t1
    dd_3y, p3, t3 = _max_drawdown([(d, u) for d, u in rows if d >= (date.fromisoformat(rows[-1][0]) - timedelta(days=1095)).isoformat()])
    out["max_drawdown_3y"] = dd_3y
    out["max_drawdown_3y_peak"] = p3
    out["max_drawdown_3y_trough"] = t3
    out["vol_250d"] = _annualized_vol(units[-251:])
    w250 = units[-250:]
    high, low = max(w250), min(w250)
    out["high_250d"] = high
    out["low_250d"] = low
    out["dd_from_250d_high"] = last / high - 1.0 if high > 0 else None
    out["rebound_from_250d_low"] = last / low - 1.0 if low > 0 else None
    mas: dict[str, Any] = {}
    for w in (5, 20, 60, 120, 250):
        m = _ma(units, w)
        mas[f"ma{w}"] = {
            "value": round(m, 4) if m is not None else None,
            "price_vs_pct": round(last / m - 1.0, 6) if m and m > 0 else None,
        }
    out["ma"] = mas
    return out


def _daily_returns_by_date(db: Database, code: str, limit: int = 300) -> dict[str, float]:
    rows = [(str(r["date"]), float(r["unit"])) for r in db.nav_history(code, limit=limit) if r["unit"] is not None and float(r["unit"]) > 0]
    out: dict[str, float] = {}
    for i in range(1, len(rows)):
        prev, cur = rows[i - 1][1], rows[i][1]
        if prev > 0:
            r = cur / prev - 1.0
            if abs(r) < 0.3:
                out[rows[i][0]] = r
    return out


def correlations(db: Database, cfg: Config, code: str, snap: dict, top: int = 5) -> dict[str, Any]:
    """与其它持仓的日收益相关系数（近 250 个共同交易日）。"""
    target = _daily_returns_by_date(db, code)
    target_dates = set(target.keys())
    labels = {p.holding.code: p.label for p in snap["positions"]}
    weights = {p.holding.code: float(p.weight or 0.0) for p in snap["positions"]}
    names = {p.holding.code: p.holding.name for p in snap["positions"]}
    rows: list[dict[str, Any]] = []
    for p in snap["positions"]:
        other = p.holding.code
        if other == code:
            continue
        od = _daily_returns_by_date(db, other)
        common = sorted(target_dates & set(od.keys()))[-250:]
        if len(common) < 30:
            continue
        corr = _pearson([target[d] for d in common], [od[d] for d in common])
        if corr is None:
            continue
        rows.append(
            {
                "code": other,
                "name": names.get(other, other),
                "category_label": labels.get(other, ""),
                "weight": weights.get(other, 0.0),
                "days": len(common),
                "corr": round(corr, 3),
            }
        )
    rows.sort(key=lambda x: x["corr"], reverse=True)
    return {"top_positive": rows[:top], "top_negative": rows[-top:][::-1] if len(rows) >= top else rows[::-1], "covered": len(rows)}


def rule_family_hints(role: str, has_index_eva: bool, tracked_index: str | None) -> list[str]:
    hints = list(_RULE_FAMILY_HINTS.get(role) or _RULE_FAMILY_HINTS["grid"])
    if role == "core_value" and not has_index_eva:
        hints[0] = "valuation_dca：需先在 funds.yaml 给该基金配置 tracked_index（且 DB 有该指数估值快照），当前缺估值数据"
    if tracked_index and not has_index_eva:
        hints.append(f"注意：配置的 tracked_index={tracked_index} 在 index_eva 表暂无快照，估值分位类规则无数据支撑")
    return hints


def _row_dict(row: Any) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()} if row is not None else {}


def build_dossier(db: Database, cfg: Config, code: str, today: str | None = None) -> dict[str, Any]:
    """汇总单只基金的可追溯证据（纯读取，不写库、不写文件）。"""
    code = str(code)
    h: Holding | None = next((x for x in cfg.holdings if x.code == code), None)
    if h is None:
        raise DossierError(f"基金 {code} 不在 funds.yaml 持仓里")
    today = today or date.today().isoformat()
    snap = portfolio_snapshot(db, cfg)
    pos = next((p for p in snap["positions"] if p.holding.code == code), None)
    # 证据包必须使用叠加账本流水后的有效持仓（份额/成本/在途），不能混用 funds.yaml 原始值；
    # 否则会出现“市值/浮亏按有效持仓、份额/成本按原始持仓”的自相矛盾。
    eff = pos.holding if pos is not None else h
    strategies = build_strategies(db, cfg, snap, today=today)
    strat = next((s for s in strategies if s["code"] == code), None)
    if strat is None:
        raise DossierError(f"基金 {code} 未能生成策略（可能缺少最新净值）")
    spec = fund_spec(cfg, code)
    role = holding_role(cfg, h)
    ft = fund_type_info(h.name, h.category)
    eva_row = db.latest_eva(h.tracked_index) if h.tracked_index else None
    eva = _row_dict(eva_row) if eva_row is not None else None
    plans = []
    for p in db.dca_plans():
        if str(p["code"]) == code:
            d = _row_dict(p)
            d["enabled"] = bool(d.get("enabled"))
            plans.append(d)
    cat = (snap.get("by_category") or {}).get(h.category) or {}
    target = cat.get("target")
    band = rebalance_band(target) if target is not None else None
    stats = price_stats(db, code)
    corr = correlations(db, cfg, code, snap)
    events = list(strat.get("trigger_events") or [])
    return {
        "code": code,
        "name": h.name,
        "fund_type": {"key": ft[0], "label": ft[1], "subtype": ft[2]},
        "category": h.category,
        "category_label": (snap.get("by_category") or {}).get(h.category, {}).get("label") or cfg.category_labels().get(h.category, h.category),
        "platform": h.platform,
        "platform_label": pos.platform_label if pos else h.platform,
        "tracked_index": h.tracked_index,
        "index_proxy": bool(h.index_proxy),
        "role": role,
        "role_label": strat.get("role_label"),
        "strategy_name": strat.get("strategy_name"),
        "spec": spec,
        "holding": {
            "shares": eff.shares,
            "cost": eff.cost,
            "in_transit": float(eff.in_transit or 0.0),
            "note": h.note,
            "market_value": pos.market_value if pos else None,
            "pnl": pos.pnl if pos else None,
            "ret": pos.ret if pos else None,
            "weight": round(float(pos.weight or 0.0), 6) if pos else 0.0,
            "group_weight": strat.get("group_weight"),
            "max_weight": strat.get("max_weight"),
            "position_alert": strat.get("position_alert"),
            "nav": strat.get("nav"),
            "nav_date": strat.get("nav_date"),
        },
        "category_context": {
            "weight": cat.get("weight"),
            "target": target,
            "deviation": cat.get("deviation"),
            "band": band,
            "overweight": strat.get("category_overweight"),
            "underweight": strat.get("category_underweight"),
            "value": cat.get("value"),
        },
        "portfolio": {
            "total_value": snap.get("total_value"),
            "total_cost": snap.get("total_cost"),
            "total_pnl": snap.get("total_pnl"),
            "as_of": snap.get("date"),
        },
        "price_stats": stats,
        "valuation": {
            "tracked_index": h.tracked_index,
            "index_eva": eva,
            "composite": (strat.get("valuation") or {}).get("composite"),
            "mult": (strat.get("valuation") or {}).get("mult"),
        },
        "correlations": corr,
        "current": {
            "action": strat.get("action"),
            "action_kind": strat.get("action_kind"),
            "amount_yuan": strat.get("amount_yuan"),
            "reason": strat.get("reason"),
            "detail": strat.get("detail"),
            "position_alert": strat.get("position_alert"),
            "budget_yuan": strat.get("strategy_budget_yuan"),
            "budget_used_yuan": strat.get("budget_used_yuan"),
            "budget_remaining_yuan": strat.get("budget_remaining_yuan"),
            "grid_budget": strat.get("grid_budget"),
            "anchor": strat.get("anchor"),
            "levels": strat.get("levels"),
            "grid_open_levels": strat.get("grid_open_levels"),
            "dca": strat.get("dca"),
            "dca_plans": plans,
            "triggers": strat.get("triggers") or [],
            "trigger_events": events[:10],
            "trigger_event_count": strat.get("trigger_event_count", 0),
        },
        "research": {
            "rule_family": strat.get("rule_family"),
            "evidence": strat.get("evidence") or [],
            "invalidation": strat.get("invalidation") or [],
            "review_triggers": strat.get("review_triggers") or [],
            "as_of": strat.get("as_of"),
        },
        "rule_family_hints": rule_family_hints(role, eva is not None, h.tracked_index),
        "supported_triggers": SUPPORTED_TRIGGERS,
        "data_gaps": DATA_GAPS,
        "generated_at": today,
    }


# ---------- Markdown 渲染 ----------
def _money(v: Any) -> str:
    if v is None:
        return "—"
    return f"{float(v):,.2f}"


def _pct(v: Any, signed: bool = True) -> str:
    if v is None:
        return "—"
    x = float(v) * 100.0
    if signed:
        return f"{x:+.2f}%"
    return f"{x:.2f}%"


def _num(v: Any, digits: int = 4) -> str:
    if v is None:
        return "—"
    return f"{float(v):.{digits}f}"


def _md_table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        out.append("| " + " | ".join(str(x).replace("|", "\\|").replace("\n", " ") for x in row) + " |")
    return out


def render_dossier_markdown(d: dict[str, Any]) -> str:
    """把 build_dossier 的结果渲染成 Markdown 研究证据包。"""
    spec = d.get("spec") or {}
    hold = d.get("holding") or {}
    cur = d.get("current") or {}
    stats = d.get("price_stats") or {}
    val = d.get("valuation") or {}
    research = d.get("research") or {}
    cat = d.get("category_context") or {}
    lines: list[str] = []
    lines.append(f"# {d['name']}（{d['code']}）策略证据包")
    lines.append("")
    lines.append(
        f"> 生成日期 {d.get('generated_at')} · 净值数据截至 {hold.get('nav_date') or '—'} · "
        f"配置证据日期 as_of={research.get('as_of') or '未填'}"
    )
    lines.append("> 本文件由 `python -m backend dossier` 按本地数据库与 config/strategy.yaml 自动生成，只陈述事实与配置原文；不含买卖建议。")
    lines.append("")

    lines.append("## 0. 身份与角色")
    lines.append("")
    lines += _md_table(
        ["项目", "值"],
        [
            ["基金代码 / 名称", f"{d['code']} {d['name']}"],
            ["基金类型", f"{d['fund_type']['label']}{(' · ' + d['fund_type']['subtype']) if d['fund_type'].get('subtype') else ''}"],
            ["大类 / 平台", f"{d['category_label']} / {d['platform_label']}"],
            ["跟踪 / 代理指数", f"{d.get('tracked_index') or '—'}{'（代理）' if d.get('index_proxy') else ''}"],
            ["策略角色", f"{d.get('role_label')}（{d.get('role')}）"],
            ["当前策略名", d.get("strategy_name") or "—"],
            ["规则族 rule_family", research.get("rule_family") or "未填"],
            ["同基金合并仓位 / 计划上限", f"{_pct(hold.get('group_weight'), False)} / {_pct(hold.get('max_weight'), False)}"],
        ],
    )
    lines.append("")
    if hold.get("position_alert"):
        lines.append(f"**仓位提醒**：{hold['position_alert'].get('text')}")
        lines.append("")

    lines.append("## 1. 持仓与盈亏")
    lines.append("")
    lines += _md_table(
        ["项目", "值"],
        [
            ["份额 / 在途（元）", f"{_num(hold.get('shares'), 2)} / {_money(hold.get('in_transit'))}"],
            ["市值 / 成本（元）", f"{_money(hold.get('market_value'))} / {_money(hold.get('cost'))}"],
            ["浮盈亏（元） / 收益率", f"{_money(hold.get('pnl'))} / {_pct(hold.get('ret'))}"],
            ["占总资产", _pct(hold.get("weight"), False)],
            ["最新净值 / 日期", f"{_num(hold.get('nav'))} / {hold.get('nav_date') or '—'}"],
            ["备注", hold.get("note") or "—"],
        ],
    )
    lines.append("")
    lines.append("**组合背景**")
    lines.append("")
    lines += _md_table(
        ["项目", "值"],
        [
            ["总资产 / 总成本 / 总浮盈亏", f"{_money(d['portfolio'].get('total_value'))} / {_money(d['portfolio'].get('total_cost'))} / {_money(d['portfolio'].get('total_pnl'))} 元"],
            ["组合净值日期", d["portfolio"].get("as_of") or "—"],
            ["本大类当前权重 / 目标 / 偏离", f"{_pct(cat.get('weight'), False)} / {_pct(cat.get('target'), False)} / {_pct(cat.get('deviation'))}"],
            ["再平衡带宽", f"±{_pct(cat.get('band'), False)}" if cat.get("band") is not None else "—"],
            ["大类状态", "超配" if cat.get("overweight") else ("低配" if cat.get("underweight") else "带内")],
        ],
    )
    lines.append("")

    lines.append(f"## 2. 走势与风险指标（净值数据 {stats.get('first_date') or '—'} ~ {stats.get('last_date') or '—'}，{stats.get('bars', 0)} 条）")
    lines.append("")
    ma = stats.get("ma") or {}
    rows: list[list[Any]] = [
        ["最新净值", _num(stats.get("latest")), f"{stats.get('last_date') or '—'}", "本地 nav 表最新 unit"],
        ["近 1 个月收益", _pct(stats.get("ret_20d")), "—", "约 30 个自然日"],
        ["近 3 个月收益", _pct(stats.get("ret_60d")), "—", "约 91 个自然日"],
        ["近 1 年收益", _pct(stats.get("ret_1y")), "—", "约 365 个自然日"],
        ["近 3 年收益", _pct(stats.get("ret_3y")), "—", "约 1095 个自然日；上市不足 3 年按最早净值"],
        ["成立以来（本地最早）", _pct(stats.get("ret_since_first")), "—", "非年化"],
        ["最大回撤（全历史）", _pct(stats.get("max_drawdown_all")), f"{stats.get('max_drawdown_all_peak') or '—'} → {stats.get('max_drawdown_all_trough') or '—'}", "峰→谷"],
        ["最大回撤（近 1 年）", _pct(stats.get("max_drawdown_1y")), f"{stats.get('max_drawdown_1y_peak') or '—'} → {stats.get('max_drawdown_1y_trough') or '—'}", "峰→谷"],
        ["最大回撤（近 3 年）", _pct(stats.get("max_drawdown_3y")), f"{stats.get('max_drawdown_3y_peak') or '—'} → {stats.get('max_drawdown_3y_trough') or '—'}", "峰→谷"],
        ["年化波动率（近 250 日）", _pct(stats.get("vol_250d"), False), "—", "日收益标准差 × √252"],
        ["近 250 日高点 / 当前回撤", f"{_num(stats.get('high_250d'))} / {_pct(stats.get('dd_from_250d_high'))}", "—", "用于 drawdown_below"],
        ["近 250 日低点 / 当前反弹", f"{_num(stats.get('low_250d'))} / {_pct(stats.get('rebound_from_250d_low'))}", "—", "用于 rebound_above"],
    ]
    for w in (20, 60, 120, 250):
        info = ma.get(f"ma{w}") or {}
        rows.append([f"MA{w} / 现价相对", f"{_num(info.get('value'))} / {_pct(info.get('price_vs_pct'))}", "—", "均线含最新净值"])
    lines += _md_table(["指标", "值", "区间 / 日期", "口径"], rows)
    lines.append("")

    lines.append("## 3. 指数估值快照")
    lines.append("")
    eva = val.get("index_eva")
    if eva:
        lines.append(
            f"跟踪/参考指数 `{d.get('tracked_index')}`（{eva.get('name') or '—'}），数据日期 **{eva.get('date') or '—'}**，"
            f"来源 {eva.get('source') or '—'}："
        )
        lines.append("")
        lines += _md_table(
            ["PE", "PB", "PE 分位", "PB 分位", "股息率", "综合分（程序合成）", "估值定投倍数"],
            [[
                _num(eva.get("pe"), 2), _num(eva.get("pb"), 2), _pct(eva.get("pe_pct"), False), _pct(eva.get("pb_pct"), False),
                _pct(eva.get("dividend_yield"), False), _pct(val.get("composite"), False), f"{val.get('mult'):g}x" if val.get("mult") is not None else "—",
            ]],
        )
        lines.append("")
        lines.append("> 注意：这里只有最新一期快照，没有历史序列，不能据此判断“分位正在上升/下降”；历史分位回测将在后续版本接入。")
    else:
        lines.append(f"未找到指数估值快照（tracked_index={d.get('tracked_index') or '未配置'}）。估值分位类规则当前无数据支撑。")
    lines.append("")

    lines.append("## 4. 相关性与组合位置（近 250 个共同交易日日收益相关系数）")
    lines.append("")
    corr = d.get("correlations") or {}
    top_pos = corr.get("top_positive") or []
    if top_pos:
        lines += _md_table(
            ["基金", "大类", "权重", "样本天数", "相关系数"],
            [[f"{x['code']} {x['name']}", x["category_label"], _pct(x.get("weight"), False), x["days"], f"{x['corr']:+.3f}"] for x in top_pos],
        )
        lines.append("")
        lines.append(f"共与 {corr.get('covered', 0)} 只持仓有 ≥30 个共同交易日样本。相关系数高不代表因果，只说明历史同涨同跌，用于判断是否重复暴露。")
    else:
        lines.append("与其它持仓共同交易日不足 30 天，暂无相关系数。")
    lines.append("")

    lines.append("## 5. 当前策略配置（config/strategy.yaml 原文）")
    lines.append("")
    lines += _md_table(
        ["字段", "内容"],
        [
            ["role", spec.get("role") or f"（未写，按规则推断为 {d.get('role')}）"],
            ["strategy", spec.get("strategy") or "—"],
            ["rule_family", research.get("rule_family") or "未填"],
            ["thesis", spec.get("thesis") or "—"],
            ["profile", spec.get("profile") or "—"],
            ["indicators", "；".join(spec.get("indicators") or []) or "—"],
            ["buy_rule", spec.get("buy_rule") or "—"],
            ["sell_rule", spec.get("sell_rule") or "—"],
            ["exit_rule", spec.get("exit_rule") or "—"],
            ["evidence", "；".join(research.get("evidence") or []) or "未填"],
            ["invalidation", "；".join(research.get("invalidation") or []) or "未填"],
            ["review_triggers", "；".join(research.get("review_triggers") or []) or "未填"],
            ["as_of", research.get("as_of") or "未填"],
            ["budget_yuan / grid_budget", f"{_money(spec.get('budget_yuan')) if spec.get('budget_yuan') is not None else '—'} / {_money(spec.get('grid_budget')) if spec.get('grid_budget') is not None else '0'}"],
            ["max_weight / grid_step", f"{_pct(spec.get('max_weight'), False) if spec.get('max_weight') is not None else '—'} / {_pct(spec.get('grid_step'), False) if spec.get('grid_step') is not None else '—'}"],
            ["定投计划", "；".join(f"{p['amount']:g} 元/{p['frequency']}（{'启用' if p.get('enabled') else '停用'}）" for p in (cur.get("dca_plans") or [])) or "无"],
            [
                "策略预算 / 已占用 / 剩余",
                (
                    f"{_money(cur.get('budget_yuan'))} / {_money(cur.get('budget_used_yuan'))} / {_money(cur.get('budget_remaining_yuan'))}"
                    if spec.get("budget_yuan") is not None
                    else "未配置 budget_yuan（按触发金额执行，不设预算阻断）"
                ),
            ],
        ],
    )
    lines.append("")
    lines.append(
        "> **预算口径**：`budget_yuan` 是**总持仓成本预算**，已占用 = 当前有效持仓成本（证据包第 1 节）；"
        "买入触发会被剩余预算（`budget_yuan − 当前有效成本`）截断或拦截，**不是新增可投金额**。"
        "只想新增 N 元时，应设 `budget_yuan = 当前有效成本 + N`（且卖出会降低成本、重新释放预算；系统没有“只执行一次”语义）。"
    )
    lines.append(
        "> **执行口径**：`label` / `buy_rule` / `sell_rule` / `review_triggers` 只是文字备注，**不参与触发判断**；"
        "系统只按 `triggers` 的 `kind` 与参数执行。依赖人工确认（如“等季报出来再买”）的条件无法写进触发条件，"
        "严谨做法是在确认前**不要配置对应触发**，或明确把它当提醒并接受自动触发风险。"
    )
    lines.append("")
    triggers = cur.get("triggers") or []
    lines.append("**当前触发条件（系统实时计算）**")
    lines.append("")
    if triggers:
        lines += _md_table(
            ["方向", "条件", "参数", "计划/执行金额", "状态", "是否触发", "触发说明 plan_text", "最近触发日"],
            [
                [
                    "买" if t.get("side") == "buy" else "卖",
                    f"{t.get('label') or ''}（{t.get('kind')}）",
                    ", ".join(f"{k}={t[k]}" for k in ("ma", "days", "lookback", "pct", "nav") if t.get(k) is not None),
                    f"{_money(t.get('raw_amount_yuan'))} 元" + (f"（比例 {_pct(t.get('ratio'), False)}）" if t.get("ratio") else ""),
                    t.get("status") or "—",
                    "是" if t.get("triggered") else "否",
                    t.get("plan_text") or "—",
                    t.get("last_triggered_date") or "—",
                ]
                for t in triggers
            ],
        )
    else:
        lines.append("未配置自定义触发条件（triggers 为空）。")
    lines.append("")
    lines.append(f"**当前策略输出**：{cur.get('action') or '—'}（{cur.get('action_kind') or '—'}），金额 {_money(cur.get('amount_yuan'))} 元")
    lines.append("")
    lines.append(f"- 判断依据：{cur.get('reason') or '—'}")
    if cur.get("detail"):
        lines.append(f"- 补充：{cur.get('detail')}")
    if cur.get("anchor"):
        a = cur["anchor"]
        lines.append(f"- 网格锚点：P0={_num(a.get('p0'))}（{a.get('date') or '—'}），步长 {_pct(a.get('step'), False)}，下次复核 {a.get('next_review') or '—'}")
    if cur.get("levels"):
        lines.append("- 网格档位：" + "；".join(
            f"第{lv['level']}档 买 {_num(lv['nav'])} / 卖 {_num(lv.get('sell_nav'))} / {_money(lv.get('amount_yuan'))} 元（{lv.get('status')}）"
            for lv in cur["levels"]
        ))
    lines.append("")

    lines.append("## 6. 历史触发事件（本地记录，最近在前）")
    lines.append("")
    events = cur.get("trigger_events") or []
    if events:
        lines += _md_table(
            ["触发日", "方向", "条件", "当日净值", "阈值/触发价", "计划金额", "是否当日"],
            [
                [
                    e.get("triggered_date"), "买" if e.get("side") == "buy" else "卖", e.get("label") or e.get("kind"),
                    _num(e.get("nav")), _num(e.get("threshold_nav")),
                    f"{_money(e.get('raw_amount_yuan'))} 元" + (f" / {_pct(e.get('ratio'), False)}" if e.get("ratio") else ""),
                    "是" if e.get("is_today") else "历史",
                ]
                for e in events
            ],
        )
        lines.append("")
        lines.append(f"累计记录 {cur.get('trigger_event_count', len(events))} 条（回看窗口内、去重）。历史触发不等于现在可追。")
    else:
        lines.append("暂无触发记录。")
    lines.append("")

    lines.append("## 7. 可用的规则族候选（程序按角色给出，仅作研究起点，不是结论）")
    lines.append("")
    for hint in d.get("rule_family_hints") or []:
        lines.append(f"- {hint}")
    lines.append("")
    lines.append("**当前版本支持的触发条件词表**")
    lines.append("")
    lines += _md_table(["kind", "方向", "参数", "语义"], [[k, s, p, m] for k, s, p, m in d.get("supported_triggers") or []])
    lines.append("")

    lines.append("## 8. 数据缺口（DB 未接入，需外部来源补充，禁止脑补）")
    lines.append("")
    for gap in d.get("data_gaps") or []:
        lines.append(f"- {gap}")
    lines.append("")

    lines.append("## 9. 研究者待填（改策略前必须补齐，写回 config/strategy.yaml 后运行 `python -m backend lint`）")
    lines.append("")
    lines.append("```yaml")
    lines.append(f'"{d["code"]}":')
    lines.append(f"  rule_family: \"\"          # 从第 7 节候选里选一个，或自拟并说明")
    lines.append("  as_of: \"\"                # 证据日期 YYYY-MM-DD")
    lines.append("  evidence:")
    lines.append("    - \"\"                   # 事实 + 来源 + 日期，每条一行；区分事实/推测/判断")
    lines.append("  invalidation:")
    lines.append("    - \"\"                   # 什么事实出现后这条策略作废或必须复核")
    lines.append("  review_triggers:")
    lines.append("    - \"\"                   # 什么事件/日期触发复核（如季报、限购变化、经理变更）")
    lines.append("```")
    lines.append("")
    lines.append("改策略前请回答（写在 evidence / invalidation 里）：")
    lines.append("")
    lines.append("1. 这条规则族为什么适合这只基金（行业景气、政策投入、估值、波动、角色）？反方证据是什么？")
    lines.append("2. 触发参数（nav / ma / lookback / pct / 金额）是怎么算出来的？情景测算：触发后仓位、预算、回撤各是多少？若设置 budget_yuan，注意它是总成本预算（只想新增 N 元设为“当前有效成本 + N”，并确认剩余预算覆盖买入触发）。")
    lines.append("3. 哪些条件其实是人工闸门（如“等季报确认”）？系统没有人工确认字段，触发满足即执行；这类条件不能只写在 label / buy_rule 里。")
    lines.append("4. 什么情况下承认逻辑错了并退出（失效条件）？")
    lines.append("5. 历史上本地净值回测（v0.15 接入）之前，哪些结论只是推测？")
    lines.append("")
    return "\n".join(lines)


def safe_filename_part(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "", str(text or ""))


def dossier_path(cfg: Config, d: dict[str, Any], out_dir: str | Path | None = None) -> Path:
    base = Path(out_dir) if out_dir else (cfg.reports_dir / "dossiers")
    return base / f"{d['code']}-{safe_filename_part(d['name'])}.md"


def write_dossier(db: Database, cfg: Config, code: str, out_dir: str | Path | None = None, today: str | None = None) -> Path:
    """生成并写入单只基金证据包，返回文件路径。"""
    d = build_dossier(db, cfg, code, today=today)
    path = dossier_path(cfg, d, out_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_dossier_markdown(d), encoding="utf-8")
    return path