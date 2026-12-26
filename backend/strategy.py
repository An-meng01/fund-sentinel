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
from .config import (
    _MA_TRIGGER_KINDS,
    _WINDOW_TRIGGER_KINDS,
    Config,
    Holding,
    fund_type_info,
)
from .db import Database

GRID_STATE_RULE = "strategy_grid"
_TRANCHE_WEIGHTS = (0.20, 0.30, 0.50)
# 首次启用 / 升级后回看多少个自然日，补记“当时触发但没看到/后台未跑”的触发日
STRATEGY_EVENT_BACKFILL_DAYS = 90
# drawdown_below / rebound_above 至少需要多少条净值才算区间高点/低点（不足时状态“数据不足”）
_MIN_WINDOW_BARS = 20
# 默认取数窗口；遇到 MA250 等长周期条件时按配置动态扩展，避免预热不足
_DEFAULT_NAV_BARS = 260
_TRIGGER_BAR_BUFFER = 5

ROLE_META: dict[str, dict[str, Any]] = {
    "core_value": {
        "label": "核心估值",
        "strategy": "估值定投 + 慢网格",
        "max_weight": 0.12,
        "buy": "估值分位 <30% 加码、30%~70% 标准、≥70% 减半；有网格预算时只在估值 <80% 分位按档买入",
        "sell": "不按成本机械止盈；大类超配或单只/同基金合并超上限时再平衡减仓",
        "exit": "指数编制/规模/跟踪误差显著恶化或连续 2 季跑输基准时换基",
    },
    "grid": {
        "label": "卫星网格",
        "strategy": "慢网格（锚点 P0 + 三档）",
        "max_weight": 0.05,
        "buy": "净值每跌破一档买入 20% / 30% / 50% 网格预算，只买当前触发档，不一次打光",
        "sell": "自买入档位反弹一格卖出该档对应份额；跌破锚点不重置锚点",
        "exit": "指数编制/跟踪误差/规模或流动性显著恶化时换基；不加仓抄底破坏逻辑的主题",
    },
    "gold": {
        "label": "黄金对冲",
        "strategy": "战略配置 + 慢网格（不看 PE）",
        "max_weight": 0.10,
        "buy": "黄金无 PE/PB，只按锚点网格买；仓位低于战略目标时执行",
        "sell": "反弹一格卖一格；明显高于目标比例时再平衡",
        "exit": "基金跟踪误差/规模/流动性恶化时换基；黄金不适用 PE 退出",
    },
    "dca_limited": {
        "label": "限额定投",
        "strategy": "每日限额定投（不做网格）",
        "max_weight": 0.15,
        "buy": "QDII 限购，按每日最大额度定投；估值分位不用于加减倍数",
        "sell": "不做网格卖出；仅在大类明显超配或需要再平衡时处理",
        "exit": "跟踪误差/限额/费率长期明显劣于同类替代时换基；不以回撤退出",
    },
    "bond": {
        "label": "债券压舱石",
        "strategy": "持有吃票息 + 再平衡",
        "max_weight": 0.45,
        "buy": "不设网格、不因回撤加仓；低配时用新增资金补足",
        "sell": "超配或偏离目标时再平衡减仓，优先控制久期与信用风险",
        "exit": "信用/久期策略漂移、连续 2 季落后同类或单只规模过小时换基",
    },
    "active": {
        "label": "主动观察",
        "strategy": "季度复核（不网格、不抄底）",
        "max_weight": 0.04,
        "buy": "无指数估值可锚定，不自动补仓；确认逻辑未变且不超风险预算时才考虑",
        "sell": "连续 2 季跑输同类、经理/风格漂移、逻辑破坏或超风险上限时退出/减仓",
        "exit": "连续 2 季跑输同类、经理变更/风格漂移、季度重仓逻辑破坏或规模长期低于 1 亿元时退出/合并",
    },
    "watch": {
        "label": "观察清理",
        "strategy": "迷你仓清理",
        "max_weight": 0.01,
        "buy": "不再新增资金",
        "sell": "三个月内补到 ≥1% 或合并/退出，避免账户碎片化",
        "exit": "到期未补足、与现有持仓重复或规模过小时清理/合并",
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


def _required_trigger_bars(triggers: list[dict]) -> int:
    """按触发配置计算至少需要的净值条数（均线预热 + 确认天数 / 区间窗口）。"""
    need = 2
    for trig in triggers:
        kind = str(trig.get("kind") or "")
        if kind in _MA_TRIGGER_KINDS:
            # 需要能看到连续天数从 0 走到 days，以及 >days 的“不追/已触发过”状态
            need = max(need, int(trig.get("ma") or 0) + int(trig.get("days") or 3) + 1)
        elif kind in _WINDOW_TRIGGER_KINDS:
            need = max(need, int(trig.get("lookback") or 0) + 1)
    return need


def _trigger_eval_limit(triggers: list[dict]) -> int:
    """实时评估取数窗口：至少 260 条，长均线/长确认日按需扩展。"""
    return max(_DEFAULT_NAV_BARS, _required_trigger_bars(triggers) + _TRIGGER_BAR_BUFFER)


def _event_backfill_limit(triggers: list[dict], lookback_days: int) -> int:
    """历史回补取数窗口：完整预热 + 回补窗口（自然日按交易日保守多取）。"""
    return max(
        _DEFAULT_NAV_BARS,
        _required_trigger_bars(triggers) + max(1, int(lookback_days)) + _TRIGGER_BAR_BUFFER,
    )


def _unit_series(db: Database, code: str, limit: int = _DEFAULT_NAV_BARS) -> list[float]:
    rows = db.nav_history(code, limit=limit)
    return [float(r["unit"]) for r in rows if r["unit"] is not None and float(r["unit"]) > 0]


def _ma_at(values: list[float], end: int, window: int) -> float | None:
    if end + 1 < window:
        return None
    return sum(values[end - window + 1 : end + 1]) / window


def _window_extreme(units: list[float], end: int, lookback: int, mode: str) -> float | None:
    """近 lookback 个交易日（含 end 当日）的最高/最低净值。

    可用历史不足 lookback 时使用现有较长窗口（至少 _MIN_WINDOW_BARS 条），不足返回 None。
    """
    if lookback <= 0 or end < 0 or end >= len(units):
        return None
    start = max(0, end - lookback + 1)
    seg = units[start : end + 1]
    if len(seg) < _MIN_WINDOW_BARS:
        return None
    return max(seg) if mode == "high" else min(seg)


def _trigger_key(trig: dict) -> str:
    """自定义触发条件的稳定身份（用于事件去重；不依赖配置里的排列下标）。"""
    side = str(trig.get("side") or "")
    kind = str(trig.get("kind") or "")
    if kind in _MA_TRIGGER_KINDS:
        return f"{side}:{kind}:ma={int(trig.get('ma') or 0)}:days={int(trig.get('days') or 3)}"
    if kind in _WINDOW_TRIGGER_KINDS:
        return f"{side}:{kind}:lookback={int(trig.get('lookback') or 0)}:pct={float(trig.get('pct') or 0.0):.4f}"
    return f"{side}:{kind}:nav={float(trig.get('nav') or 0.0):.4f}"


def _nav_bars(db: Database, code: str, limit: int = _DEFAULT_NAV_BARS) -> tuple[list[str], list[float]]:
    dates: list[str] = []
    units: list[float] = []
    for r in db.nav_history(code, limit=limit):
        if r["unit"] is None or float(r["unit"]) <= 0:
            continue
        dates.append(str(r["date"]))
        units.append(float(r["unit"]))
    return dates, units


def _trigger_events_in_series(trig: dict, dates: list[str], units: list[float]) -> list[dict]:
    """在完整净值序列里找出一个条件历史上所有“首次达标/穿越”日。

    与 _evaluate_trigger 的语义保持一致：
    - ma_above / ma_below：连续站上/收于均线下方第 N 天记一次，破位后重新计数；
    - nav_above / nav_below：静态价位仅在向上/向下穿越当天记一次；
    - drawdown_below / rebound_above：自近 lookback 日高点回撤 / 低点反弹达到 pct 当天
      记一次，持续达标期间不重复记；回到阈值内后再次达标再记。
    """
    kind = str(trig.get("kind") or "")
    out: list[dict] = []
    if kind in _MA_TRIGGER_KINDS:
        ma_window = int(trig.get("ma") or 0)
        days = int(trig.get("days") or 3)
        if ma_window <= 0 or days <= 0:
            return out
        streak = 0
        for end in range(len(units)):
            m = _ma_at(units, end, ma_window)
            if m is None:
                streak = 0
                continue
            ok = units[end] >= m if kind == "ma_above" else units[end] < m
            if not ok:
                streak = 0
                continue
            streak += 1
            if streak == days:
                out.append({"triggered_date": dates[end], "nav": round(units[end], 4), "threshold_nav": round(m, 4)})
        return out
    if kind in _WINDOW_TRIGGER_KINDS:
        lookback = int(trig.get("lookback") or 0)
        pct = float(trig.get("pct") or 0.0)
        if lookback <= 0 or pct <= 0:
            return out
        is_dd = kind == "drawdown_below"
        prev_hit = False
        for end in range(len(units)):
            ext = _window_extreme(units, end, lookback, "high" if is_dd else "low")
            if ext is None or ext <= 0:
                prev_hit = False
                continue
            ratio = units[end] / ext - 1.0
            if is_dd:
                hit = ratio <= -pct + 1e-12
                threshold = ext * (1.0 - pct)
            else:
                hit = ratio >= pct - 1e-12
                threshold = ext * (1.0 + pct)
            if hit and not prev_hit:
                out.append({"triggered_date": dates[end], "nav": round(units[end], 4), "threshold_nav": round(threshold, 4)})
            prev_hit = hit
        return out
    if kind in ("nav_above", "nav_below"):
        level = float(trig.get("nav") or 0.0)
        prev: float | None = None
        for end, u in enumerate(units):
            crossed = (
                (kind == "nav_above" and u >= level and (prev is None or prev < level))
                or (kind == "nav_below" and u <= level and (prev is None or prev > level))
            )
            if crossed:
                out.append({"triggered_date": dates[end], "nav": round(u, 4), "threshold_nav": round(level, 4)})
            prev = u
        return out
    return out


def sync_trigger_events(db: Database, cfg: Config, lookback_days: int | None = None) -> dict:
    """从本地净值历史识别并持久化最近的策略触发事件（幂等）。

    看板/任务每次刷新都会调用；即使某一天没有打开看板、定时任务没跑，
    之后补到净值也会把最近 lookback_days 天内真实发生过的触发日补记下来。
    取数窗口按触发条件动态扩展（均线预热 + 确认天数 / 区间回看 + 回补窗口），
    避免只取固定 260 条导致 MA250 等长周期条件预热不足、误记历史事件。
    事件只保存触发事实，不把历史触发重新包装成“今天可追”的买入建议。
    """
    lookback = int(lookback_days if lookback_days is not None else STRATEGY_EVENT_BACKFILL_DAYS)
    candidates: list[dict] = []
    checked = 0
    for h in cfg.holdings:
        spec = fund_spec(cfg, h.code)
        raw = spec.get("triggers") or []
        if not raw:
            continue
        dates, units = _nav_bars(db, h.code, limit=_event_backfill_limit(raw, lookback))
        if len(units) < 2:
            continue
        try:
            latest_day = datetime.strptime(dates[-1], "%Y-%m-%d").date()
        except ValueError:
            continue
        cutoff = (latest_day - timedelta(days=max(1, lookback))).isoformat()
        for idx, trig in enumerate(raw):
            checked += 1
            key = _trigger_key(trig)
            kind = str(trig.get("kind") or "")
            side = str(trig.get("side") or "")
            ma_window = int(trig.get("ma") or 0) if kind in _MA_TRIGGER_KINDS else None
            days = int(trig.get("days") or 3) if kind in _MA_TRIGGER_KINDS else None
            trig_lookback = int(trig.get("lookback") or 0) if kind in _WINDOW_TRIGGER_KINDS else None
            pct = float(trig.get("pct")) if kind in _WINDOW_TRIGGER_KINDS else None
            raw_amount = float(trig.get("amount_yuan") or 0.0) if trig.get("amount_yuan") is not None else 0.0
            ratio = float(trig["ratio"]) if trig.get("ratio") is not None else None
            for ev in _trigger_events_in_series(trig, dates, units):
                if ev["triggered_date"] < cutoff:
                    continue
                candidates.append(
                    {
                        "code": h.code,
                        "trigger_key": key,
                        "trigger_idx": idx,
                        "side": side,
                        "kind": kind,
                        "label": str(trig.get("label") or kind),
                        "ma": ma_window,
                        "days": days,
                        "lookback": trig_lookback,
                        "pct": pct,
                        "triggered_date": ev["triggered_date"],
                        "nav": ev["nav"],
                        "threshold_nav": ev["threshold_nav"],
                        "raw_amount_yuan": raw_amount,
                        "ratio": ratio,
                    }
                )
    inserted = db.insert_trigger_events(candidates)
    return {"checked": checked, "candidates": len(candidates), "inserted": inserted}


def _event_out(row: Any, nav_date: str | None = None) -> dict:
    is_today = bool(nav_date and str(row["triggered_date"]) == nav_date)
    return {
        "id": row["id"],
        "trigger_key": row["trigger_key"],
        "triggered_date": str(row["triggered_date"]),
        "label": str(row["label"] or ""),
        "side": str(row["side"] or ""),
        "kind": str(row["kind"] or ""),
        "ma": row["ma"],
        "days": row["days"],
        "lookback": row["lookback"],
        "pct": round(float(row["pct"]), 4) if row["pct"] is not None else None,
        "nav": round(float(row["nav"]), 4),
        "threshold_nav": round(float(row["threshold_nav"]), 4) if row["threshold_nav"] is not None else None,
        "raw_amount_yuan": round(float(row["raw_amount_yuan"] or 0.0), 2),
        "ratio": round(float(row["ratio"]), 4) if row["ratio"] is not None else None,
        "created_at": str(row["created_at"]),
        "is_today": is_today,
    }


def _evaluate_trigger(
    trig: dict,
    idx: int,
    units: list[float],
    nav: float,
    market_value: float,
    remaining_budget: float,
) -> dict:
    """计算自定义触发条件状态。

    采用“穿越/首次达标”语义：站上均线并连续站稳 N 日只在达标当天触发一次，
    之后即使仍在上方也标记“已站稳（不追）”；静态价位只在穿越当天触发，
    避免 dashboard 每天重复给出同一个买入/卖出建议。
    """
    side = str(trig.get("side") or "")
    kind = str(trig.get("kind") or "")
    days = int(trig.get("days") or 3)
    ma_window = int(trig.get("ma") or 0) if kind in _MA_TRIGGER_KINDS else None
    lookback = int(trig.get("lookback") or 0) if kind in _WINDOW_TRIGGER_KINDS else None
    pct = float(trig.get("pct") or 0.0) if kind in _WINDOW_TRIGGER_KINDS else None
    threshold_nav = float(trig["nav"]) if kind in ("nav_above", "nav_below") else None
    triggered = False
    status = "数据不足"
    threshold: float | None = threshold_nav
    extreme_nav: float | None = None
    metric_pct: float | None = None
    prev = units[-2] if len(units) >= 2 else None
    if kind in _MA_TRIGGER_KINDS:
        if len(units) >= int(ma_window or 0):
            current_ma = _ma_at(units, len(units) - 1, int(ma_window))
            threshold = current_ma
            streak = 0
            for end in range(len(units) - 1, -1, -1):
                m = _ma_at(units, end, int(ma_window))
                if m is None:
                    break
                ok = units[end] >= m if kind == "ma_above" else units[end] < m
                if not ok:
                    break
                streak += 1
            if kind == "ma_above":
                if streak == days:
                    triggered, status = True, "已触发"
                elif streak > days:
                    status = "已站稳（不追）"
                elif current_ma is not None and nav >= current_ma:
                    status = f"确认中 {streak}/{days} 日"
                else:
                    status = f"等待站上MA{ma_window}"
            else:
                if streak == days:
                    triggered, status = True, "已触发"
                elif streak > days:
                    status = "已跌破（已触发过）"
                elif current_ma is not None and nav < current_ma:
                    status = f"确认中 {streak}/{days} 日"
                else:
                    status = f"等待跌破MA{ma_window}"
    elif kind in _WINDOW_TRIGGER_KINDS:
        is_dd = kind == "drawdown_below"
        extreme = _window_extreme(units, len(units) - 1, int(lookback or 0), "high" if is_dd else "low")
        if extreme is not None and extreme > 0:
            extreme_nav = extreme
            metric_pct = nav / extreme - 1.0
            threshold = extreme * (1.0 - float(pct)) if is_dd else extreme * (1.0 + float(pct))
            hit_now = metric_pct <= -float(pct) + 1e-12 if is_dd else metric_pct >= float(pct) - 1e-12
            hit_prev = False
            if len(units) >= 2:
                prev_ext = _window_extreme(units, len(units) - 2, int(lookback or 0), "high" if is_dd else "low")
                if prev_ext is not None and prev_ext > 0:
                    pm = units[-2] / prev_ext - 1.0
                    hit_prev = pm <= -float(pct) + 1e-12 if is_dd else pm >= float(pct) - 1e-12
            if hit_now and not hit_prev:
                triggered, status = True, "已触发"
            elif hit_now:
                status = "已回撤达标（不追）" if is_dd else "已反弹达标（不追）"
            else:
                status = (
                    f"回撤 {metric_pct:+.1%}（需回撤≥{pct:.0%}）"
                    if is_dd
                    else f"反弹 {metric_pct:+.1%}（需反弹≥{pct:.0%}）"
                )
    elif kind == "nav_above":
        assert threshold_nav is not None
        if nav >= threshold_nav:
            if prev is None or prev < threshold_nav:
                triggered, status = True, "已触发"
            else:
                status = "已站上（不追）"
        else:
            status = "等待站上"
    elif kind == "nav_below":
        assert threshold_nav is not None
        if nav <= threshold_nav:
            if prev is None or prev > threshold_nav:
                triggered, status = True, "已触发"
            else:
                status = "已在区间（不重复）"
        else:
            status = "等待跌破" if side == "sell" else "等待回落"
    label = str(trig.get("label") or kind)
    ratio = float(trig["ratio"]) if trig.get("ratio") is not None else None
    if side == "buy":
        raw_amount = float(trig.get("amount_yuan") or 0.0)
        amount = min(raw_amount, max(0.0, remaining_budget))
        budget_limited = raw_amount > remaining_budget + 1e-9
        budget_blocked = remaining_budget <= 1e-9
    else:
        raw_amount = float(trig.get("amount_yuan") or 0.0) if trig.get("amount_yuan") is not None else round(market_value * float(ratio or 0.0), 2)
        amount = min(raw_amount, max(0.0, market_value))
        budget_limited = False
        budget_blocked = False
    distance = None
    if threshold is not None and nav > 0:
        distance = round(threshold / nav - 1.0, 6)
    out = {
        "idx": idx,
        "trigger_key": _trigger_key(trig),
        "side": side,
        "kind": kind,
        "label": label,
        "ma": ma_window,
        "days": days if kind in _MA_TRIGGER_KINDS else None,
        "lookback": lookback,
        "pct": round(pct, 4) if pct is not None else None,
        "extreme_nav": round(extreme_nav, 4) if extreme_nav is not None else None,
        "metric_pct": round(metric_pct, 6) if metric_pct is not None else None,
        "nav": round(threshold_nav, 4) if threshold_nav is not None else None,
        "threshold_nav": round(threshold, 4) if threshold is not None else None,
        "current_nav": round(nav, 4),
        "distance_pct": distance,
        "triggered": triggered,
        "status": status,
        "ratio": round(ratio, 4) if ratio is not None else None,
        "amount_yuan": round(amount, 2),
        "raw_amount_yuan": round(raw_amount, 2),
        "budget_limited": budget_limited,
        "budget_blocked": budget_blocked,
    }
    out["plan_text"] = _trigger_plan_text(out)
    return out


def _evaluate_triggers(spec: dict, db: Database, code: str, nav: float | None, market_value: float, remaining_budget: float) -> list[dict]:
    raw = spec.get("triggers")
    if not raw or nav is None:
        return []
    units = _unit_series(db, code, limit=_trigger_eval_limit(raw))
    return [_evaluate_trigger(t, i, units, nav, market_value, remaining_budget) for i, t in enumerate(raw)]


def _distance_phrase(distance: float | None) -> str:
    """把阈值相对现价的距离转成“还需上涨/下跌 x%”的口语化表述。"""
    if distance is None:
        return ""
    if abs(distance) < 1e-6:
        return "已到参考位"
    direction = "还需上涨" if distance > 0 else "还需下跌"
    return f"{direction} {abs(distance):.2%}"


def _trigger_plan_text(t: dict) -> str:
    """把单条触发条件写成可执行的“什么价位/条件 → 买卖多少钱”。"""
    side = t.get("side")
    kind = t.get("kind")
    threshold = t.get("threshold_nav")
    cur = t.get("current_nav")
    raw_amount = float(t.get("raw_amount_yuan") or 0.0)
    amount = float(t.get("amount_yuan") or 0.0)
    dist = _distance_phrase(t.get("distance_pct"))
    status = str(t.get("status") or "")
    done = bool(t.get("triggered")) or status.startswith("已")
    confirming = status.startswith("确认中")
    if kind == "ma_above":
        cond = f"连续{t.get('days') or 3}日站上MA{t.get('ma')}"
        if threshold is not None:
            cond += f"（当前 {threshold:.4f}" + (f"，{dist}" if dist and not (done or confirming) else "") + "）"
    elif kind == "ma_below":
        cond = f"连续{t.get('days') or 3}日收于MA{t.get('ma')}下方"
        if threshold is not None:
            cond += f"（当前 {threshold:.4f}" + (f"，{dist}" if dist and not (done or confirming) else "") + "）"
    elif kind == "drawdown_below":
        lb, p = t.get("lookback"), float(t.get("pct") or 0.0)
        if done:
            cond = f"已自近{lb}日高点回撤≥{p:.0%}" + (f"（当前 {cur:.4f}）" if cur is not None else "")
        elif threshold is not None:
            cond = f"自近{lb}日高点回撤达{p:.0%}（触发价 {threshold:.4f}" + (f"，{dist}" if dist else "") + "）"
        else:
            cond = f"自近{lb}日高点回撤达{p:.0%}"
    elif kind == "rebound_above":
        lb, p = t.get("lookback"), float(t.get("pct") or 0.0)
        if done:
            cond = f"已自近{lb}日低点反弹≥{p:.0%}" + (f"（当前 {cur:.4f}）" if cur is not None else "")
        elif threshold is not None:
            cond = f"自近{lb}日低点反弹达{p:.0%}（触发价 {threshold:.4f}" + (f"，{dist}" if dist else "") + "）"
        else:
            cond = f"自近{lb}日低点反弹达{p:.0%}"
    elif threshold is not None:
        if kind == "nav_below":
            if done:
                cond = f"净值已跌破 {threshold:.4f}" + (f"（当前 {cur:.4f}）" if cur is not None else "")
            else:
                cond = f"净值回落到 {threshold:.4f}" + (f"（{dist}）" if dist else "")
        else:
            if done:
                cond = f"净值已站上 {threshold:.4f}" + (f"（当前 {cur:.4f}）" if cur is not None else "")
            else:
                cond = f"净值涨到 {threshold:.4f}" + (f"（{dist}）" if dist else "")
    else:
        cond = str(t.get("label") or kind or "")
    if side == "sell":
        if raw_amount > 0:
            action_txt = f"卖出约 {raw_amount:,.2f} 元"
        elif t.get("ratio"):
            action_txt = f"卖出约 {float(t['ratio']):.0%} 仓位（约 {amount:,.2f} 元）"
        else:
            action_txt = "按计划减仓"
    elif t.get("budget_blocked"):
        action_txt = f"计划买入 {raw_amount:,.2f} 元（当前策略预算不足，暂不可执行）"
    elif t.get("budget_limited"):
        action_txt = f"买入 {amount:,.2f} 元（受剩余预算限制，原计划 {raw_amount:,.2f} 元）"
    else:
        action_txt = f"买入约 {raw_amount:,.2f} 元" if raw_amount > 0 else "按计划买入"
    return f"{cond} → {action_txt}"


def _wait_plan_reason(
    triggers: list[dict],
    custom_strategy: str,
    buy_rule: str,
    sell_rule: str,
    over_cap: bool,
    group_weight: float,
    max_weight: float,
    over_cap_amount: float,
    budget_remaining: float | None,
    budget_basis: str,
) -> str:
    if triggers:
        lead = "未触发买卖条件。单只基金计划：" + "；".join(_trigger_plan_text(t) for t in triggers) + "。"
    elif custom_strategy:
        lead = f"未触发具体触发条件；策略方案：{custom_strategy}。"
    else:
        parts = [x for x in (buy_rule, sell_rule) if x]
        lead = ("未触发买卖条件。计划：" + "；".join(parts) + "。") if parts else "未触发买卖条件。"
    if over_cap:
        lead += (
            f" 当前合并仓位 {group_weight:.2%} 高于计划上限 {max_weight:.2%}"
            f"（约超出 {over_cap_amount:,.2f} 元）；这是仓位提醒，不阻断本基金自身买卖计划，卖出动作以自身触发条件为准。"
        )
    elif budget_basis == "cost" and budget_remaining is not None and budget_remaining > 0:
        lead += f" 策略预算剩余 {budget_remaining:,.0f} 元。"
    return lead


def build_strategies(db: Database, cfg: Config, snap: dict, today: str | None = None) -> list[dict]:
    """返回逐只基金的策略建议（纯读取，不写库；锚点状态由 rules.rule_grid 持久化）。"""
    evas = db.latest_eva_map()
    # 预取已落库的策略触发事件（用于在卡片/详情里展示最近一次触发日，不改变当日触发的动作语义）
    events_by_code_raw: dict[str, list[Any]] = {}
    for row in db.trigger_events():
        events_by_code_raw.setdefault(str(row["code"]), []).append(row)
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
        fund_type = fund_type_info(h.name, h.category)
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
        grid_open_levels: list[int] = []
        dca_info = None
        grid_budget = float(spec.get("grid_budget") or 0.0) if role in ("core_value", "grid", "gold") else 0.0
        custom_strategy = str(spec.get("strategy") or "").strip()
        profile = str(spec.get("profile") or "").strip()
        thesis = str(spec.get("thesis") or "").strip()
        indicators = [str(x).strip() for x in (spec.get("indicators") or []) if str(x).strip()]
        buy_rule = str(spec.get("buy_rule") or meta["buy"]).strip()
        sell_rule = str(spec.get("sell_rule") or meta["sell"]).strip()
        exit_rule = str(spec.get("exit_rule") or meta.get("exit") or "").strip()
        if spec.get("budget_yuan") is not None:
            strategy_budget = round(float(spec["budget_yuan"]), 2)
            budget_used = round(float(p.cost or 0.0), 2)
            budget_basis = "cost"
            budget_remaining = round(max(0.0, strategy_budget - budget_used), 2)
            trigger_budget = budget_remaining
        else:
            # max_weight 只做仓位提醒，不再作为单只基金的买入预算/硬上限；
            # 未显式配置 budget_yuan 时，触发金额按配置执行，不设预算阻断。
            strategy_budget = None
            budget_used = round(float(mk), 2)
            budget_basis = "none"
            budget_remaining = None
            trigger_budget = float("inf")
        triggers_out = _evaluate_triggers(spec, db, h.code, nav, float(mk), trigger_budget)
        code_events = [_event_out(r, nav_date) for r in events_by_code_raw.get(h.code, [])]
        code_events.sort(key=lambda x: (x["triggered_date"], x["id"]), reverse=True)
        events_by_key: dict[str, list[dict]] = {}
        for ev in code_events:
            events_by_key.setdefault(ev["trigger_key"], []).append(ev)
        for t in triggers_out:
            evs = events_by_key.get(str(t.get("trigger_key") or ""), [])
            t["events"] = evs[:5]
            t["event_count"] = len(evs)
            t["last_event"] = evs[0] if evs else None
            t["last_triggered_date"] = evs[0]["triggered_date"] if evs else None
            t["last_triggered_today"] = bool(evs and evs[0]["is_today"])
        hit_sell = next((t for t in triggers_out if t["side"] == "sell" and t["triggered"] and t["amount_yuan"] > 0), None)
        hit_buy = next((t for t in triggers_out if t["side"] == "buy" and t["triggered"] and t["amount_yuan"] > 0 and not t["budget_blocked"]), None)
        over_cap = group_weight > max_weight + 1e-9 and total > 0 and (role == "active" or spec.get("max_weight") is not None)
        over_cap_amount = round(max(0.0, (group_weight - max_weight) * total), 2)
        position_alert = None
        if over_cap:
            position_alert = {
                "over_cap": True,
                "max_weight": max_weight,
                "group_weight": round(group_weight, 6),
                "excess_weight": round(group_weight - max_weight, 6),
                "trim_amount_yuan": over_cap_amount,
                "text": (
                    f"当前合并仓位 {group_weight:.2%} 高于计划上限 {max_weight:.2%}"
                    f"（超出 {group_weight - max_weight:.2%}，约 {over_cap_amount:,.2f} 元）。"
                    "这是仓位约束提醒，不阻断本基金自身的买卖计划，也不等于立即卖出指令；"
                    "买卖动作以本基金触发条件为准。"
                ),
            }
        custom_plan = bool(triggers_out or custom_strategy or spec.get("buy_rule") or spec.get("sell_rule") or spec.get("exit_rule"))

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
            if hit_buy is not None:
                action_kind, action, amount = "buy", f"策略买入：{hit_buy['label']}", float(hit_buy["amount_yuan"])
                reason = (
                    f"观察仓触发「{hit_buy['label']}」；按策略补至上限，买入 {amount:,.2f} 元（占总资产 {amount / total:.2%}）。"
                    "若不触发则按观察仓规则清理/合并。"
                )
            elif hit_sell is not None:
                action_kind, action, amount = "sell", f"策略卖出：{hit_sell['label']}", float(hit_sell["amount_yuan"])
                reason = f"观察仓触发「{hit_sell['label']}」；卖出 {amount:,.2f} 元（占总资产 {amount / total:.2%}）。"
            else:
                action_kind, action = "review", "清理/合并"
                amount = round(float(mk), 2)
                reason = f"当前仅 {weight:.2%}（约 {mk:,.2f} 元），属于迷你仓；三个月内补到 ≥1% 或合并/退出。"
            detail = custom_strategy or "迷你仓不新增资金。"
        elif role == "active":
            # 单只基金策略优先：先执行它自己的买卖触发；超过 max_weight 只做仓位提醒，
            # 不在下跌中机械市价砍仓（组合层 position_cap 规则仍会单独发出风险信号）。
            if hit_sell is not None:
                action_kind, action, amount = "sell", f"策略卖出：{hit_sell['label']}", float(hit_sell["amount_yuan"])
                reason = f"触发「{hit_sell['label']}」（参考动作：{_trigger_plan_text(hit_sell)}）；卖出约 {amount:,.2f} 元（占总资产 {amount / total:.2%}）。"
            elif hit_buy is not None:
                action_kind, action, amount = "buy", f"策略买入：{hit_buy['label']}", float(hit_buy["amount_yuan"])
                budget_note = f"，剩余预算 {budget_remaining:,.2f} 元" if budget_basis == "cost" and budget_remaining is not None else ""
                reason = (
                    f"触发「{hit_buy['label']}」（参考动作：{_trigger_plan_text(hit_buy)}）；买入 {amount:,.2f} 元"
                    f"（占总资产 {amount / total:.2%}{budget_note}）。"
                )
            elif dd_250 is not None and dd_250 <= -0.25 and not custom_plan:
                action_kind, action = "review", "复核逻辑"
                reason = f"距近 250 日高点 {dd_250:+.1%}：主动基金不做网格、不自动补仓；未配置自定义买卖计划，先复核经理/风格/重仓逻辑，再决定去留。"
            elif custom_plan:
                action_kind, action = "hold", "按计划等待触发"
                reason = _wait_plan_reason(
                    triggers_out, custom_strategy, buy_rule, sell_rule,
                    over_cap, group_weight, max_weight, over_cap_amount, budget_remaining, budget_basis,
                )
            elif over_cap:
                action_kind, action = "hold", "持有观察（高于上限）"
                reason = (
                    f"当前合并仓位 {group_weight:.2%} 高于计划上限 {max_weight:.2%}（约超出 {over_cap_amount:,.2f} 元）；"
                    "未配置具体卖出触发，不机械市价减仓，建议设定反弹减仓位或调整上限。"
                )
            else:
                action_kind, action = "hold", "季度复核"
                reason = "主动基金无指数估值可锚定，不网格、不盲目抄底；季度检查相对同类、经理变更与风格漂移，连续 2 季跑输或逻辑破坏→退出。"
            detail = f"计划上限 {max_weight:.2%}（仅提醒，不阻断买卖）；不按 PE/PB 套估值。" + (f"剩余预算 {budget_remaining:,.0f} 元。" if budget_basis == "cost" and budget_remaining is not None else "按触发金额执行。")
        else:
            # core_value / grid / gold：max_weight 只做提醒；有预算走慢网格，无预算时执行自定义触发或保留估值定投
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
                        lv["sell_nav"] = round(sell_trigger_nav(float(a), step, int(lv["level"])), 4)
                        levels_out.append(lv)
                    score = val["composite"] if val else None
                    valuation_block = role == "core_value" and score is not None and score >= 0.80
                    open_levels = {int(x) for x in (state.get("open_levels") or []) if 1 <= int(x) <= len(_TRANCHE_WEIGHTS)}
                    grid_open_levels = sorted(open_levels)
                    last_zone = int(state.get("last_zone") or 0)
                    sell_hint = _suggested_sell(state, nav, float(a), step, grid_budget)
                    if sell_hint is not None:
                        action_kind, action = "sell", f"反弹卖第{sell_hint['level']}档"
                        amount = float(sell_hint["amount_yuan"])
                        reason = f"净值 {nav:.4f} 已回到第{sell_hint['level']}档卖出线 {sell_hint['trigger_nav']:.4f}；反弹一格卖出对应档位（约 {amount:,.2f} 元），不按成本价止盈。"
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
                        reason = f"净值 {nav:.4f} 处于第{zone}档，但该档此前已触发或当时受估值限制未执行；不重复提示同一档买入。"
                    elif val and val["mult"] not in (None, 1.0) and role == "core_value":
                        action_kind, action = "dca", f"估值定投 {val['mult']:g}x"
                        reason = f"估值综合分 {val['composite']:.0%}，估值定投倍数 {val['mult']:g}x（登记定投计划后生效）；网格等待回落至第1档 {levels[0]['nav']:.4f}。"
                    else:
                        action_kind, action = "hold", "等待回落"
                        gap = levels[0]["nav"] / nav - 1.0 if nav > 0 else 0.0
                        reason = f"距第1档 {levels[0]['nav']:.4f} 还需回撤 {abs(gap):.1%}；下次锚点复核 {anchor['next_review'] or '—'}。"
                    # 自定义价位/均线触发：不覆盖已有的网格卖出，但可覆盖持有/估值定投/暂停
                    if action_kind != "sell" and hit_sell is not None:
                        action_kind, action, amount = "sell", f"策略卖出：{hit_sell['label']}", float(hit_sell["amount_yuan"])
                        reason = f"触发「{hit_sell['label']}」（参考位 {hit_sell['threshold_nav']}）；卖出约 {amount:,.2f} 元（占总资产 {amount / total:.2%}）。"
                    elif action_kind in ("hold", "dca", "pause") and hit_buy is not None:
                        action_kind, action, amount = "buy", f"策略买入：{hit_buy['label']}", float(hit_buy["amount_yuan"])
                        reason = f"触发「{hit_buy['label']}」（参考位 {hit_buy['threshold_nav']}）；买入 {amount:,.2f} 元（占总资产 {amount / total:.2%}）。"
                    detail = f"锚点 P0={anchor['p0']:.4f}（{anchor['date']}）· 步长 {step:.1%} · 网格预算 {grid_budget:,.0f} 元；下跌不重设锚点，满 180 天且回到锚点上方、估值<70%才上移。"
            else:
                # 无网格预算：自定义买卖触发优先；没有触发且未配置触发时，才走核心估值定投默认口径
                if hit_sell is not None:
                    action_kind, action, amount = "sell", f"策略卖出：{hit_sell['label']}", float(hit_sell["amount_yuan"])
                    reason = f"触发「{hit_sell['label']}」（参考位 {hit_sell['threshold_nav']}）；卖出约 {amount:,.2f} 元（占总资产 {amount / total:.2%}）。"
                    detail = custom_strategy or "按逐只策略触发。"
                elif hit_buy is not None:
                    action_kind, action, amount = "buy", f"策略买入：{hit_buy['label']}", float(hit_buy["amount_yuan"])
                    budget_note = f"，剩余预算 {budget_remaining:,.2f} 元" if budget_basis == "cost" and budget_remaining is not None else ""
                    reason = f"触发「{hit_buy['label']}」（参考位 {hit_buy['threshold_nav']}）；买入 {amount:,.2f} 元（占总资产 {amount / total:.2%}{budget_note}）。"
                    detail = custom_strategy or "按逐只策略触发。"
                elif role == "core_value" and val and val.get("composite") is not None and not triggers_out:
                    mult = val.get("mult") or 1.0
                    if mult != 1.0:
                        action_kind, action = "dca", f"估值定投 {mult:g}x"
                    else:
                        action_kind, action = "hold", "标准估值定投"
                    reason = f"估值综合分 {val['composite']:.0%}（PE {val['pe_pct']:.0%} / PB {val['pb_pct']:.0%}），当前倍数 {mult:g}x；网格预算为 0，仅保留估值定投/止盈/再平衡。" if val.get("pe_pct") is not None and val.get("pb_pct") is not None else f"估值综合分 {val['composite']:.0%}，当前倍数 {mult:g}x；网格预算为 0。"
                    detail = "核心仓位：估值分位决定定投倍数，不追涨。"
                elif custom_plan:
                    action_kind, action = "hold", "等待策略触发"
                    if budget_basis == "cost" and strategy_budget is not None:
                        reason = f"当前未触发自定义买卖条件；策略预算 {strategy_budget:,.0f} 元，已占用 {budget_used:,.0f} 元，剩余可投 {(budget_remaining or 0):,.0f} 元。"
                    else:
                        reason = "当前未触发自定义买卖条件；本基金不设仓位/预算硬上限，按自身触发金额执行，仓位超限仅提醒。"
                    detail = custom_strategy or "按逐只策略触发。"
                else:
                    action_kind, action = "pause", "网格暂停"
                    why = "网格预算为 0（策略配置暂停）" if grid_budget <= 0 else "暂无可用净值"
                    reason = f"{why}；不新增网格资金，等待策略复核。"
                    detail = "网格档位未启用。"

        if role == "core_value" and val is not None:
            if action_kind not in ("buy", "sell") and grid_budget > 0 and action_kind == "hold":
                if val.get("mult") not in (None, 1.0):
                    action_kind, action = "dca", f"估值定投 {val['mult']:g}x"

        # max_weight 只做仓位提醒，不再截断/阻断单只基金自身策略的买入金额；
        # 组合层仓位纪律仍由 rules.py 的 position_cap 独立提示。

        what_if = None
        if total > 0:
            delta_w = round(amount / total, 6) if (action_kind in ("buy", "sell") and amount > 0) else 0.0
            if action_kind == "buy":
                w_after = weight + delta_w
                g_after = group_weight + delta_w
                budget_after = (max(0.0, budget_remaining - amount) if budget_basis == "cost" and budget_remaining is not None else budget_remaining)
            elif action_kind == "sell":
                w_after = max(0.0, weight - delta_w)
                g_after = max(0.0, group_weight - delta_w)
                budget_after = ((budget_remaining + amount) if budget_basis == "cost" and budget_remaining is not None else budget_remaining)
            else:
                w_after, g_after, budget_after = weight, group_weight, budget_remaining
            what_if = {
                "actionable": action_kind in ("buy", "sell", "dca"),
                "delta_pct": delta_w,
                "weight_before": round(weight, 6),
                "weight_after": round(w_after, 6),
                "group_weight_before": round(group_weight, 6),
                "group_weight_after": round(g_after, 6),
                "max_weight": max_weight,
                "cap_room_after": round(max_weight - g_after, 6),
                "budget_remaining_before": round(budget_remaining, 2) if budget_remaining is not None else None,
                "budget_remaining_after": round(budget_after, 2) if budget_after is not None else None,
                "will_exceed_cap": bool(g_after > max_weight + 1e-6),
            }

        out.append(
            {
                "code": h.code,
                "name": h.name,
                "category": h.category,
                "category_label": p.label,
                "fund_type": fund_type[0],
                "fund_type_label": fund_type[1],
                "fund_subtype_label": fund_type[2],
                "platform": p.platform,
                "platform_label": p.platform_label,
                "role": role,
                "role_label": meta["label"],
                "strategy_name": custom_strategy or meta["strategy"],
                "action": action,
                "action_kind": action_kind,
                "amount_yuan": round(amount, 2),
                "amount_pct": (round(amount / total, 6) if total > 0 and amount > 0 else None),
                "reason": reason,
                "detail": detail,
                "buy_rule": buy_rule,
                "sell_rule": sell_rule,
                "exit_rule": exit_rule,
                "profile": profile,
                "thesis": thesis,
                "indicators": indicators,
                "rule_family": str(spec.get("rule_family") or "").strip() or None,
                "evidence": [str(x).strip() for x in (spec.get("evidence") or []) if str(x).strip()],
                "invalidation": [str(x).strip() for x in (spec.get("invalidation") or []) if str(x).strip()],
                "review_triggers": [str(x).strip() for x in (spec.get("review_triggers") or []) if str(x).strip()],
                "as_of": str(spec.get("as_of") or "").strip() or None,
                "triggers": triggers_out,
                "trigger_events": code_events[:10],
                "trigger_event_count": len(code_events),
                "position_alert": position_alert,
                "strategy_budget_yuan": strategy_budget,
                "budget_used_yuan": budget_used,
                "budget_remaining_yuan": budget_remaining,
                "budget_basis": budget_basis,
                "what_if": what_if,
                "weight": round(weight, 6),
                "group_weight": round(group_weight, 6),
                "max_weight": max_weight,
                "vol": round(vol, 4) if vol is not None else None,
                "drawdown_250": round(dd_250, 4) if dd_250 is not None else None,
                "nav": round(nav, 4) if nav is not None else None,
                "nav_date": nav_date,
                "anchor": anchor,
                "levels": levels_out,
                "grid_open_levels": grid_open_levels,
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