"""逐只基金投资策略：角色、慢网格、限额定投、主动观察与再平衡提示。

设计原则（为什么不是一刀切的分位数/回撤）：
- 债券：压舱石，不套用股票回撤加仓，不设网格；
- 宽基核心：估值分位决定定投倍数（PE/PB 合成分），有预算时叠加慢网格；
- 卫星/海外指数：慢网格，锚点 P0 + 波动步长，分三档买入、每反弹一格卖一格；
- 纳指/标普等限额 QDII：每日按限额定投，不做网格（限购导致网格无法按档成交）；
- 黄金：无 PE/PB，只做战略配置 + 慢网格，不用估值分位；
- 主动基金：不按指数估值、不做网格，季度复核投资逻辑与风险预算；
- 迷你观察仓：限期补足或清理。

网格锚点口径：
- P0 = 策略启用参考日（config/strategy.yaml: anchor_date）当日或之前最近一个净值；
  不是每天变化的均线，也不是“当前净值”每天重设。
- 步长 s = clamp(0.5 × 近 250 日年化波动率, 8%, 15%)，配置可覆盖。
- 买点 P0×(1-s)、P0×(1-2s)、P0×(1-3s)，预算按 20% / 30% / 50% 分三档。
- 止盈：每反弹一格卖出对应档位买入的份额，不按持仓成本 +30% 机械止盈。
- 锚点复核：满 review_days（默认 180 天）、净值 ≥ P0×(1+0.5s) 且估值不贵（<70% 分位）
  才上移；下跌中或估值偏高时绝不重设。人工重设同样受这两个保护条件约束，并保留历史。
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from statistics import pstdev
from typing import Any

from .calc import rebalance_band, valuation_score, valuation_tier
from .config import Config, Holding
from .db import Database

GRID_STATE_RULE = "strategy_grid"
_TRANCHE_WEIGHTS = (0.20, 0.30, 0.50)

ROLE_META: dict[str, dict[str, Any]] = {
    "core_value": {
        "label": "核心估值",
        "strategy": "估值定投 + 慢网格",
        "max_weight": 0.12,
        "buy": "估值分位 <30% 加码、30%~70% 标准、≥70% 减半；有网格预算时只在估值 <80% 分位按档买入",
        "sell": "不按成本机械止盈；大类超配或单只/同基金合并超上限时再平衡减仓",
    },
    "grid": {
        "label": "卫星网格",
        "strategy": "慢网格（锚点 P0 + 三档）",
        "max_weight": 0.05,
        "buy": "净值每跌破一档买入 20% / 30% / 50% 网格预算，只买当前触发档，不一次打光",
        "sell": "自买入档位反弹一格卖出该档对应份额；跌破锚点不重置锚点",
    },
    "gold": {
        "label": "黄金对冲",
        "strategy": "战略配置 + 慢网格（不看 PE）",
        "max_weight": 0.10,
        "buy": "黄金无 PE/PB，只按锚点网格买；仓位低于战略目标时执行",
        "sell": "反弹一格卖一格；明显高于目标比例时再平衡",
    },
    "dca_limited": {
        "label": "限额定投",
        "strategy": "每日限额定投（不做网格）",
        "max_weight": 0.15,
        "buy": "QDII 限购，按每日最大额度定投；估值分位不用于加减倍数",
        "sell": "不做网格卖出；仅在大类明显超配或需要再平衡时处理",
    },
    "bond": {
        "label": "债券压舱石",
        "strategy": "持有吃票息 + 再平衡",
        "max_weight": 0.45,
        "buy": "不设网格、不因回撤加仓；低配时用新增资金补足",
        "sell": "超配或偏离目标时再平衡减仓，优先控制久期与信用风险",
    },
    "active": {
        "label": "主动观察",
        "strategy": "季度复核（不网格、不抄底）",
        "max_weight": 0.04,
        "buy": "无指数估值可锚定，不自动补仓；确认逻辑未变且不超风险预算时才考虑",
        "sell": "连续 2 季跑输同类、经理/风格漂移、逻辑破坏或超风险上限时退出/减仓",
    },
    "watch": {
        "label": "观察清理",
        "strategy": "迷你仓清理",
        "max_weight": 0.01,
        "buy": "不再新增资金",
        "sell": "三个月内补到 ≥1% 或合并/退出，避免账户碎片化",
    },
}

_ACTION_PRIORITY = {"sell": 0, "buy": 1, "dca": 2, "review": 3, "pause": 4, "hold": 5}


class StrategyError(ValueError):
    """策略操作校验错误（HTTP 400）。"""


def _days_between(later: str, earlier: str) -> int:
    try:
        a = datetime.strptime(later, "%Y-%m-%d").date()
        b = datetime.strptime(earlier, "%Y-%m-%d").date()
        return (a - b).days
    except (ValueError, TypeError):
        return 10**6


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def annualized_vol(db: Database, code: str, lookback: int = 250) -> float | None:
    """近 lookback 个交易日年化波动率（小数）；数据不足 20 个收益点返回 None。"""
    rows = db.nav_history(code, limit=lookback + 1)
    units = [float(r["unit"]) for r in rows if r["unit"] is not None and float(r["unit"]) > 0]
    if len(units) < 21:
        return None
    rets = [units[i] / units[i - 1] - 1.0 for i in range(1, len(units))]
    return pstdev(rets) * math.sqrt(252)


def fund_spec(cfg: Config, code: str) -> dict:
    return dict(((cfg.strategy.get("funds") or {}).get(code) or {}))


def holding_role(cfg: Config, h: Holding) -> str:
    spec = fund_spec(cfg, h.code)
    role = str(spec.get("role") or "").strip()
    if role in ROLE_META:
        return role
    limited = {str(x) for x in (cfg.strategy.get("limited_dca_codes") or [])}
    if h.code in limited:
        return "dca_limited"
    if h.category == "bond":
        return "bond"
    if h.category == "gold":
        return "gold"
    if h.category == "a_core":
        return "core_value"
    if h.category in ("a_satellite", "overseas"):
        return "grid" if h.tracked_index else "active"
    return "active"


def family_key(name: str) -> str:
    """把同一基金的 A/C 等份额类别归并（用于合并计算仓位上限）。"""
    text = re.sub(r"\s+", "", str(name or ""))
    while True:
        new = re.sub(r"(?:[A-EI]|Ａ|Ｂ|Ｃ|Ｅ|Ｉ)$", "", text)
        if new == text:
            break
        text = new
    return text


def ref_date(cfg: Config, snap: dict) -> str:
    return str(cfg.strategy.get("anchor_date") or snap.get("date") or datetime.now().strftime("%Y-%m-%d"))


def _initial_anchor(db: Database, code: str, ref_date: str) -> tuple[float | None, str | None]:
    row = db.nav_on_or_before(code, ref_date)
    if row is None:
        row = db.latest_nav(code)
    if row is None or row["unit"] is None:
        return None, None
    return round(float(row["unit"]), 4), str(row["date"])


def grid_step(cfg: Config, h: Holding, db: Database) -> float:
    spec = fund_spec(cfg, h.code)
    explicit = spec.get("grid_step")
    if explicit is not None and float(explicit) > 0:
        step = float(explicit)
    else:
        vol = annualized_vol(db, h.code)
        step = _clamp(0.5 * vol, 0.08, 0.15) if vol is not None else 0.10
    return round(_clamp(step, 0.03, 0.30), 4)


def new_grid_state(cfg: Config, h: Holding, db: Database, ref_date: str) -> dict:
    anchor, anchor_date = _initial_anchor(db, h.code, ref_date)
    step = grid_step(cfg, h, db)
    return {
        "anchor": anchor,
        "anchor_date": anchor_date,
        "step": step,
        "open_levels": [],
        "last_zone": 0,
        "history": ([{"date": anchor_date, "anchor": anchor, "reason": "initial"}] if anchor is not None and anchor_date else []),
    }


def _sanitize_stored_grid(stored: Any, cfg: Config, h: Holding, db: Database) -> dict | None:
    """清洗 rule_state 中的网格状态：坏 JSON/越界档位/非法步长一律夹紧，避免索引崩溃。"""
    if not isinstance(stored, dict):
        return None
    try:
        anchor = float(stored.get("anchor"))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(anchor) or anchor <= 0:
        return None
    try:
        step = float(stored.get("step") or grid_step(cfg, h, db))
    except (TypeError, ValueError):
        step = grid_step(cfg, h, db)
    if not math.isfinite(step) or not (0.02 <= step <= 0.5):
        step = grid_step(cfg, h, db)
    try:
        last_zone = int(stored.get("last_zone") or 0)
    except (TypeError, ValueError):
        last_zone = 0
    open_levels: set[int] = set()
    raw_open = stored.get("open_levels")
    if isinstance(raw_open, (list, tuple, set)):
        for x in raw_open:
            try:
                lv = int(x)
            except (TypeError, ValueError):
                continue
            if 1 <= lv <= len(_TRANCHE_WEIGHTS):
                open_levels.add(lv)
    history = stored.get("history")
    return {
        "anchor": anchor,
        "anchor_date": str(stored.get("anchor_date") or ""),
        "step": step,
        "open_levels": sorted(open_levels),
        "last_zone": max(0, min(len(_TRANCHE_WEIGHTS), last_zone)),
        "history": list(history) if isinstance(history, list) else [],
    }


def load_grid_state(db: Database, cfg: Config, h: Holding, ref_date: str) -> dict:
    """读取已保存锚点；不存在或损坏时按参考日净值给出临时锚点（不写库）。"""
    stored = db.get_state(GRID_STATE_RULE, h.code)
    state = _sanitize_stored_grid(stored, cfg, h, db)
    if state is not None:
        return state
    return new_grid_state(cfg, h, db, ref_date)


def grid_levels(anchor: float, step: float, budget: float) -> list[dict]:
    out = []
    for idx, weight in enumerate(_TRANCHE_WEIGHTS, start=1):
        nav = round(anchor * (1.0 - step * idx), 4)
        out.append(
            {
                "level": idx,
                "nav": nav,
                "drop_pct": round(step * idx, 6),
                "ratio": weight,
                "amount_yuan": round(budget * weight, 2),
            }
        )
    return out


def zone_for(nav: float, anchor: float, step: float) -> int:
    if nav <= round(anchor * (1.0 - 3 * step), 4):
        return 3
    if nav <= round(anchor * (1.0 - 2 * step), 4):
        return 2
    if nav <= round(anchor * (1.0 - step), 4):
        return 1
    return 0


def sell_trigger_nav(anchor: float, step: float, level: int) -> float:
    """第 level 档买入后，反弹一格（回到上一格线）的卖出参考净值。"""
    return round(anchor * (1.0 - step * (level - 1)), 4)


def _suggested_sell(state: dict, nav: float, anchor: float, step: float, budget: float) -> dict | None:
    """根据尚未卖出的档位，从高到低找第一个达到反弹卖出线的档位。"""
    open_levels = sorted({int(x) for x in (state.get("open_levels") or []) if 1 <= int(x) <= len(_TRANCHE_WEIGHTS)})
    for level in open_levels:
        trigger = sell_trigger_nav(anchor, step, level)
        if nav >= trigger:
            ratio = _TRANCHE_WEIGHTS[level - 1]
            return {
                "level": level,
                "trigger_nav": trigger,
                "amount_yuan": round(budget * ratio, 2),
                "ratio": ratio,
            }
    return None


def _set_anchor_history(state: dict, anchor: float, anchor_date: str, reason: str, keep: int = 12) -> dict:
    history = list(state.get("history") or [])
    history.append({"date": anchor_date, "anchor": anchor, "reason": reason})
    state.update({"anchor": anchor, "anchor_date": anchor_date, "history": history[-keep:], "open_levels": [], "last_zone": 0})
    return state


def maybe_rebase_grid(db: Database, cfg: Config, h: Holding, latest_nav: float, nav_date: str, today: str, eva: Any) -> dict | None:
    """满周期且不下跌、不贵时上移锚点；返回 rebase 事件或 None。"""
    stored = db.get_state(GRID_STATE_RULE, h.code)
    state = _sanitize_stored_grid(stored, cfg, h, db)
    if state is None:
        return None
    anchor = float(state["anchor"])
    step = float(state.get("step") or grid_step(cfg, h, db))
    review_days = int(cfg.strategy.get("review_days") or 180)
    anchor_date = str(state.get("anchor_date") or "")
    if anchor_date and _days_between(today, anchor_date) < review_days:
        return None
    if latest_nav < anchor * (1.0 + 0.5 * step):
        return None  # 下跌中或尚未回到锚点上方，禁止重设
    score = valuation_score(eva)
    if score is not None and score >= 0.70:
        return None  # 估值偏高时不上移
    spec = fund_spec(cfg, h.code)
    new_step = round(float(spec["grid_step"]), 4) if spec.get("grid_step") else round(_clamp(0.5 * (annualized_vol(db, h.code) or 0.20), 0.08, 0.15), 4)
    old_anchor = anchor
    _set_anchor_history(state, round(latest_nav, 4), nav_date, "周期复核上移")
    state["step"] = new_step
    db.set_state(GRID_STATE_RULE, h.code, state)
    return {
        "old_anchor": old_anchor,
        "new_anchor": round(latest_nav, 4),
        "date": nav_date,
        "step": new_step,
    }


def reset_grid_anchor(db: Database, cfg: Config, h: Holding, today: str | None = None) -> dict:
    """人工重设锚点：仍受“下跌中不重设、估值偏高不重设”保护，并保留历史。"""
    base_date = ref_date(cfg, {"date": today})
    state = load_grid_state(db, cfg, h, base_date)
    anchor = state.get("anchor")
    if anchor is None:
        raise StrategyError("该基金暂无可用净值，无法重设锚点")
    nav_row = db.latest_nav(h.code)
    if nav_row is None or nav_row["unit"] is None:
        raise StrategyError("该基金暂无最新净值，无法重设锚点")
    latest = float(nav_row["unit"])
    step = float(state.get("step") or grid_step(cfg, h, db))
    if latest < float(anchor) * (1.0 + 0.5 * step):
        raise StrategyError(f"当前净值 {latest:.4f} 低于旧锚点保护位 {float(anchor) * (1 + 0.5 * step):.4f}：下跌中禁止下调/重设锚点")
    eva = db.latest_eva(str(h.tracked_index)) if h.tracked_index else None
    score = valuation_score(eva)
    if score is not None and score >= 0.70:
        raise StrategyError(f"关联指数估值综合分 {score:.0%} 偏高（≥70%），暂不重设锚点")
    old_anchor = float(anchor)
    _set_anchor_history(state, round(latest, 4), str(nav_row["date"]), "人工复核重设")
    if not fund_spec(cfg, h.code).get("grid_step"):
        state["step"] = round(_clamp(0.5 * (annualized_vol(db, h.code) or 0.20), 0.08, 0.15), 4)
    db.set_state(GRID_STATE_RULE, h.code, state)
    return {"old_anchor": old_anchor, "new_anchor": round(latest, 4), "date": str(nav_row["date"]), "step": state["step"]}


def _valuation_info(cfg: Config, h: Holding, evas: dict) -> dict | None:
    if not h.tracked_index:
        return None
    eva = evas.get(h.tracked_index)
    if not eva:
        return None
    score = valuation_score(eva)
    tier = valuation_tier(cfg.rules, score)
    return {
        "index": h.tracked_index,
        "index_name": eva["name"] if "name" in eva.keys() else h.tracked_index,
        "pe_pct": eva["pe_pct"] if "pe_pct" in eva.keys() else None,
        "pb_pct": eva["pb_pct"] if "pb_pct" in eva.keys() else None,
        "composite": score,
        "mult": float(tier.get("mult", 1.0)) if tier else (1.0 if score is not None else None),
        "label": tier.get("label", "") if tier else "",
    }


def build_strategies(db: Database, cfg: Config, snap: dict, today: str | None = None) -> list[dict]:
    """返回逐只基金的策略建议（纯读取，不写库；锚点状态由 rules.rule_grid 持久化）。"""
    evas = db.latest_eva_map()
    total = float(snap.get("total_value") or 0.0)
    today = today or snap.get("date") or datetime.now().strftime("%Y-%m-%d")
    anchor_ref = ref_date(cfg, snap)
    hmap = cfg.holding_map()
    risk_budget = float(cfg.strategy.get("risk_budget") or 0.015)
    dca_active = {}
    for p in db.dca_plans(enabled_only=True):
        code = str(p["code"])
        item = dca_active.setdefault(code, {"daily_amount": 0.0, "plan_count": 0, "schedule": []})
        item["plan_count"] += 1
        if p["frequency"] == "daily":
            item["daily_amount"] += float(p["amount"])
        item["schedule"].append(str(p["amount"]) + "元/" + str(p["frequency"]))
    for item in dca_active.values():
        item["daily_amount"] = round(item["daily_amount"], 2)

    # 同基金 A/C 合并权重
    family_weights: dict[str, float] = {}
    for p in snap["positions"]:
        key = family_key(p.holding.name)
        family_weights[key] = family_weights.get(key, 0.0) + float(p.weight or 0.0)

    category_info = snap.get("by_category", {})
    out: list[dict] = []
    for p in snap["positions"]:
        h = p.holding
        role = holding_role(cfg, h)
        meta = ROLE_META[role]
        spec = fund_spec(cfg, h.code)
        weight = float(p.weight or 0.0)
        mk = p.market_value if p.market_value is not None else p.est_value
        fam_key = family_key(h.name)
        group_weight = family_weights.get(fam_key, weight)
        vol = annualized_vol(db, h.code)
        max_weight = spec.get("max_weight")
        if max_weight is None:
            max_weight = meta["max_weight"]
            if role not in ("bond", "gold", "dca_limited") and vol and vol > 0.08:
                max_weight = min(float(max_weight), risk_budget / vol)
        max_weight = round(float(max_weight), 4)
        cat = category_info.get(h.category, {})
        target = cat.get("target")
        dev = cat.get("deviation")
        band = rebalance_band(target)
        cat_over = target is not None and dev is not None and dev > band
        cat_under = target is not None and dev is not None and dev < -band
        val = _valuation_info(cfg, h, evas)
        nav_row = db.latest_nav(h.code)
        nav = float(nav_row["unit"]) if nav_row is not None and nav_row["unit"] is not None else None
        nav_date = str(nav_row["date"]) if nav_row is not None else None
        dd_250 = None
        rows = db.nav_history(h.code, limit=250)
        clean = [float(r["unit"]) for r in rows if r["unit"] is not None and float(r["unit"]) > 0]
        if len(clean) >= 2 and max(clean) > 0:
            dd_250 = clean[-1] / max(clean) - 1.0

        action_kind = "hold"
        action = "持有"
        amount = 0.0
        reason = ""
        detail = ""
        anchor = None
        levels_out: list[dict] = []
        dca_info = None
        grid_budget = float(spec.get("grid_budget") or 0.0) if role in ("core_value", "grid", "gold") else 0.0

        if role == "dca_limited":
            active = dca_active.get(h.code)
            if active:
                dca_info = active
                daily = float(active["daily_amount"])
                if daily > 0:
                    action_kind, action, amount = "dca", "每日定投", daily
                    reason = f"限购基金按每日最大额度定投：已登记 {active['plan_count']} 个启用计划，每日合计 {daily:,.2f} 元；不做网格，不按估值分位加减。"
                else:
                    action_kind, action = "dca", "按计划定投"
                    reason = "已登记非每日定投计划；限额基金不做网格，按计划自动写入在途。"
            else:
                action_kind, action = "dca", "登记定投"
                reason = "限额基金不适合网格（每日最大额度固定）；请在「定投计划」中登记每日额度，系统会自动写入在途。"
            detail = "限额定投不设锚点/网格档位。"
        elif role == "bond":
            if cat_over:
                action_kind, action = "pause", "超配暂停加仓"
                reason = f"债券大类占比 {cat.get('weight', 0):.1%} 高于目标 {target:.0%}（偏离 {dev:+.1%}）；不设网格、不因回撤加仓，等待再平衡。"
            else:
                action_kind, action = "hold", "持有吃票息"
                reason = "债券压舱石：不设网格、不因回撤加仓；偏离目标超过再平衡带时调整，优先控制久期与信用风险。"
            detail = "无 PE/PB，无网格。"
        elif role == "watch":
            action_kind, action = "review", "清理/合并"
            amount = round(float(mk), 2)
            reason = f"当前仅 {weight:.2%}（约 {mk:,.2f} 元），属于迷你仓；三个月内补到 ≥1% 或合并/退出。"
            detail = "迷你仓不新增资金。"
        elif role == "active":
            if group_weight > max_weight + 1e-9 and total > 0:
                action_kind, action = "sell", "超风险上限减仓"
                amount = round((group_weight - max_weight) * total, 2)
                reason = f"同基金合并占比 {group_weight:.1%} 超过风险上限 {max_weight:.0%}（单只风险预算 {risk_budget:.1%} ÷ 年化波动 {vol:.0%}）。" if vol else f"同基金合并占比 {group_weight:.1%} 超过上限 {max_weight:.0%}。"
            elif dd_250 is not None and dd_250 <= -0.25:
                action_kind, action = "review", "复核逻辑"
                reason = f"距近 250 日高点 {dd_250:+.1%}：主动基金不做网格、不自动补仓；先复核经理/风格/重仓逻辑是否破坏，再决定去留。"
            else:
                action_kind, action = "hold", "季度复核"
                reason = "主动基金无指数估值可锚定，不网格、不盲目抄底；季度检查相对同类、经理变更与风格漂移，连续 2 季跑输或逻辑破坏→退出。"
            detail = f"风险上限 {max_weight:.0%}；不按 PE/PB 套估值。"
        else:
            # core_value / grid / gold：有预算走慢网格；无预算时核心仍按估值倍数提示
            if grid_budget > 0 and nav is not None:
                state = load_grid_state(db, cfg, h, anchor_ref)
                a = state.get("anchor")
                step = float(state.get("step") or grid_step(cfg, h, db))
                if a is not None:
                    anchor = {
                        "p0": round(float(a), 4),
                        "date": state.get("anchor_date"),
                        "step": round(step, 4),
                        "next_review": (datetime.strptime(str(state.get("anchor_date")), "%Y-%m-%d") + timedelta(days=int(cfg.strategy.get("review_days") or 180))).strftime("%Y-%m-%d") if state.get("anchor_date") else None,
                        "history": list(state.get("history") or []),
                    }
                    levels = grid_levels(float(a), step, grid_budget)
                    zone = zone_for(nav, float(a), step)
                    for lv in levels:
                        lv = dict(lv)
                        lv["status"] = "已进入" if lv["level"] <= zone else "等待"
                        lv["amount_pct"] = round(lv["amount_yuan"] / total, 6) if total > 0 else None
                        levels_out.append(lv)
                    score = val["composite"] if val else None
                    valuation_block = role == "core_value" and score is not None and score >= 0.80
                    open_levels = {int(x) for x in (state.get("open_levels") or []) if 1 <= int(x) <= len(_TRANCHE_WEIGHTS)}
                    last_zone = int(state.get("last_zone") or 0)
                    sell_hint = _suggested_sell(state, nav, float(a), step, grid_budget)
                    if sell_hint is not None:
                        action_kind, action = "sell", f"反弹卖第{sell_hint['level']}档"
                        amount = float(sell_hint["amount_yuan"])
                        reason = f"净值 {nav:.4f} 已回到第{sell_hint['level']}档卖出线 {sell_hint['trigger_nav']:.4f}；反弹一格卖出对应档位（约 {amount:,.2f} 元），不按成本价止盈。"
                    elif cat_over:
                        action_kind, action = "pause", "暂停买入（大类超配）"
                        reason = f"{p.label}占比 {cat.get('weight', weight):.1%} 高于目标 {target:.0%}（偏离 {dev:+.1%}）；网格买入暂停，已有档位仍按反弹规则卖出。"
                    elif valuation_block:
                        action_kind, action = "pause", "估值偏高暂停网格"
                        reason = f"估值综合分 {score:.0%} ≥ 80%，慢网格暂停买入；估值定投倍数同步降档。"
                    elif zone > last_zone and zone not in open_levels:
                        lv = levels[zone - 1]
                        action_kind, action = "buy", f"第{zone}档买入"
                        amount = float(lv["amount_yuan"])
                        reason = f"净值 {nav:.4f} 跌破第{zone}档 {lv['nav']:.4f}（较锚点 -{lv['drop_pct']:.1%}）；买入该档预算 {lv['ratio']:.0%}，不一次打光。"
                    elif zone > 0 and zone in open_levels:
                        action_kind, action = "hold", f"第{zone}档已买入，等待反弹"
                        reason = f"净值 {nav:.4f} 仍处在第{zone}档区间；该档已触发且尚未到卖出线，同一档不重复买入。"
                    elif zone > 0:
                        action_kind, action = "hold", f"第{zone}档已触发，不重复买入"
                        reason = f"净值 {nav:.4f} 处于第{zone}档，但该档此前已触发或当时受超配/估值限制未执行；不重复提示同一档买入。"
                    elif val and val["mult"] not in (None, 1.0) and role == "core_value":
                        action_kind, action = "dca", f"估值定投 {val['mult']:g}x"
                        reason = f"估值综合分 {val['composite']:.0%}，按估值定投倍数 {val['mult']:g}x 执行；网格等待回落至第1档 {levels[0]['nav']:.4f}。"
                    else:
                        action_kind, action = "hold", "等待回落"
                        gap = levels[0]["nav"] / nav - 1.0 if nav > 0 else 0.0
                        reason = f"距第1档 {levels[0]['nav']:.4f} 还需回撤 {abs(gap):.1%}；下次锚点复核 {anchor['next_review'] or '—'}。"
                    detail = f"锚点 P0={anchor['p0']:.4f}（{anchor['date']}）· 步长 {step:.1%} · 预算 {grid_budget:,.0f} 元；下跌不重设锚点，满 180 天且回到锚点上方、估值<70%才上移。"
            else:
                # 无网格预算：核心基金仍给估值定投倍数；卫星/黄金暂停
                if role == "core_value" and val and val.get("composite") is not None:
                    mult = val.get("mult") or 1.0
                    if mult != 1.0:
                        action_kind, action = "dca", f"估值定投 {mult:g}x"
                    else:
                        action_kind, action = "hold", "标准估值定投"
                    reason = f"估值综合分 {val['composite']:.0%}（PE {val['pe_pct']:.0%} / PB {val['pb_pct']:.0%}），当前倍数 {mult:g}x；网格预算为 0，仅保留估值定投/止盈/再平衡。" if val.get("pe_pct") is not None and val.get("pb_pct") is not None else f"估值综合分 {val['composite']:.0%}，当前倍数 {mult:g}x；网格预算为 0。"
                    detail = "核心仓位：估值分位决定定投倍数，不追涨。"
                else:
                    action_kind, action = "pause", "网格暂停"
                    why = "网格预算为 0（策略配置暂停）" if grid_budget <= 0 else "暂无可用净值"
                    reason = f"{why}；{'大类超配，仅保留止盈/再平衡' if cat_over else '不新增网格资金，等待策略复核'}。"
                    detail = "网格档位未启用。"

        if role == "core_value" and val is not None:
            if action_kind not in ("buy", "sell") and grid_budget > 0 and action_kind == "hold":
                if val.get("mult") not in (None, 1.0):
                    action_kind, action = "dca", f"估值定投 {val['mult']:g}x"

        out.append(
            {
                "code": h.code,
                "name": h.name,
                "category": h.category,
                "category_label": p.label,
                "platform": p.platform,
                "platform_label": p.platform_label,
                "role": role,
                "role_label": meta["label"],
                "strategy_name": meta["strategy"],
                "action": action,
                "action_kind": action_kind,
                "amount_yuan": round(amount, 2),
                "amount_pct": (round(amount / total, 6) if total > 0 and amount > 0 else None),
                "reason": reason,
                "detail": detail,
                "buy_rule": meta["buy"],
                "sell_rule": meta["sell"],
                "weight": round(weight, 6),
                "group_weight": round(group_weight, 6),
                "max_weight": max_weight,
                "vol": round(vol, 4) if vol is not None else None,
                "drawdown_250": round(dd_250, 4) if dd_250 is not None else None,
                "nav": round(nav, 4) if nav is not None else None,
                "nav_date": nav_date,
                "anchor": anchor,
                "levels": levels_out,
                "grid_budget": round(grid_budget, 2),
                "dca": dca_info,
                "valuation": val,
                "category_overweight": bool(cat_over),
                "category_underweight": bool(cat_under),
            }
        )

    out.sort(key=lambda x: (_ACTION_PRIORITY.get(x["action_kind"], 9), -x["amount_yuan"], x["code"]))
    return out


def strategy_summary(strategies: list[dict]) -> dict:
    counts = {k: 0 for k in ("buy", "sell", "dca", "review", "pause", "hold")}
    for s in strategies:
        counts[s["action_kind"]] = counts.get(s["action_kind"], 0) + 1
    return {
        "counts": counts,
        "suggested_buy_yuan": round(sum(s["amount_yuan"] for s in strategies if s["action_kind"] == "buy"), 2),
        "suggested_sell_yuan": round(sum(s["amount_yuan"] for s in strategies if s["action_kind"] == "sell"), 2),
    }