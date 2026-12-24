"""规则引擎：把配置里的规则跑成今天的信号（只提示，不交易）。"""
from __future__ import annotations

from datetime import date as _date
from datetime import datetime

from .calc import drawdown_from_high, portfolio_snapshot, valuation_tier
from .config import Config
from .db import Database


def _days_between(later: str, earlier: str) -> int:
    try:
        a = datetime.strptime(later, "%Y-%m-%d").date()
        b = datetime.strptime(earlier, "%Y-%m-%d").date()
        return (a - b).days
    except (ValueError, TypeError):
        return 10**6


def _in_cooldown(state: dict | None, today: str, cooldown: int) -> bool:
    if not state or not state.get("last_fired"):
        return False
    return _days_between(today, state["last_fired"]) < cooldown


def _emit(db: Database, out: list[dict], today: str, rule_id: str, fund_code: str, action: str, message: str) -> bool:
    created = db.add_signal(today, rule_id, fund_code, action, message)
    out.append({"date": today, "rule_id": rule_id, "fund_code": fund_code, "action": action, "message": message, "created": created})
    return created


# --------------------------------------------------------------------------- #
# 1) 估值定投倍数
# --------------------------------------------------------------------------- #
def rule_valuation_dca(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    evas = db.latest_eva_map()
    hmap = cfg.holding_map()
    cooldown = int(rule.get("cooldown_days", 5))
    for b in rule.get("bindings") or []:
        idx, fund = b.get("index"), str(b.get("fund", ""))
        eva = evas.get(idx)
        if not eva or eva["pe_pct"] is None:
            continue
        tier = valuation_tier(cfg.rules, eva["pe_pct"])
        if not tier:
            continue
        mult = float(tier.get("mult", 1.0))
        if abs(mult - 1.0) < 1e-9:
            continue  # 1.0x 是默认动作，不打扰
        key = idx
        st = db.get_state(rule["id"], key) or {}
        if _in_cooldown(st, today, cooldown):
            continue
        h = hmap.get(fund)
        fname = h.name if h else fund
        msg = (
            f"{eva['name']}（{idx}）PE分位 {eva['pe_pct']:.0%} · {tier.get('label', '')} → "
            f"「{fname}」（{fund}）本月定投按 {mult:g}x 执行"
            + ("（指数为近似代理，仅作参考）" if (h and h.index_proxy) else "")
        )
        if _emit(db, out, today, rule["id"], fund, f"dca_{mult:g}x", msg):
            st["last_fired"] = today
            db.set_state(rule["id"], key, st)


# --------------------------------------------------------------------------- #
# 2) 止盈阶梯（状态机）
# --------------------------------------------------------------------------- #
def rule_take_profit(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    cats = set(rule.get("categories") or [])
    exclude = {str(c) for c in (rule.get("exclude_codes") or [])}
    tiers = sorted(rule.get("tiers") or [], key=lambda t: float(t.get("gain", 0)), reverse=True)  # 高盈利档在前
    if not tiers:
        return
    reset_below = float(rule.get("reset_below", 0.15))
    min_mv = float(rule.get("min_market_value", 0))
    cooldown = int(rule.get("cooldown_days", 7))
    gains_desc = [float(t["gain"]) for t in tiers]  # 高 → 低，如 [0.5, 0.3]
    gains_asc = list(reversed(gains_desc))          # 低 → 高，如 [0.3, 0.5]
    for p in snap["positions"]:
        h = p.holding
        if h.category not in cats or h.code in exclude or p.ret is None or p.est_value < min_mv:
            continue
        st = db.get_state(rule["id"], h.code) or {}
        fired_tier = int(st.get("tier", 0))
        if p.ret < reset_below and fired_tier > 0:
            st["tier"] = 0
            db.set_state(rule["id"], h.code, st)
            fired_tier = 0
        # 当前满足的档数：盈利 >= 30% 记 1，>= 50% 记 2
        level = sum(1 for g in gains_asc if p.ret >= g)
        if level <= fired_tier:
            continue
        if _in_cooldown(st, today, cooldown):
            continue
        tier = tiers[len(tiers) - 1 - fired_tier]  # 下一个待触发的档位（从低到高）
        sell_ratio = float(tier.get("sell_ratio", 0.5))
        amount = (p.market_value or 0.0) * sell_ratio
        msg = (
            f"「{h.name}」（{h.code}）持有收益率 {p.ret:+.1%}，达到 {tier.get('label', '')}；"
            f"约合市值 {p.market_value:,.2f} 元中的 {amount:,.2f} 元。建议止盈后资金回到债券/货币，不要立刻追别的赛道。"
        )
        action = f"take_profit_t{fired_tier + 1}"
        if _emit(db, out, today, rule["id"], h.code, action, msg):
            st["tier"] = fired_tier + 1
            st["peak_gain"] = max(float(st.get("peak_gain", 0.0)), p.ret)
            st["last_fired"] = today
            db.set_state(rule["id"], h.code, st)


# --------------------------------------------------------------------------- #
# 3) 大类再平衡
# --------------------------------------------------------------------------- #
def rule_rebalance(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    band = float(rule.get("band", 0.05))
    min_amount = float(rule.get("min_amount", 200))
    cooldown = int(rule.get("cooldown_days", 30))
    priority: list[str] = list(rule.get("priority") or [])
    total = snap["total_value"]
    if total <= 0:
        return
    items: list[tuple[int, str, dict]] = []
    for cat, c in snap["by_category"].items():
        if c.get("target") is None or c.get("deviation") is None:
            continue
        if abs(c["deviation"]) < band:
            continue
        diff = c["target"] * total - c["value"]  # >0 低配需要补，<0 超配需要减
        if abs(diff) < min_amount:
            continue
        items.append((priority.index(cat) if cat in priority else len(priority), cat, c | {"diff": diff}))
    items.sort(key=lambda x: x[0])
    for _, cat, c in items:
        st = db.get_state(rule["id"], f"cat:{cat}") or {}
        if _in_cooldown(st, today, cooldown):
            continue
        diff = c["diff"]
        label = c["label"]
        if diff > 0:
            action = "rebalance_buy"
            msg = (
                f"【{label}】当前 {c['value']:,.2f} 元，占比 {c['weight']:.1%}，低于目标 {c['target']:.0%}（偏离 {c['deviation']:+.1%}）。"
                f"下次发工资/有新资金时，优先补约 {diff:,.0f} 元到「{label}」，而不是卖掉超配部分去追。"
            )
        else:
            action = "rebalance_sell"
            msg = (
                f"【{label}】当前 {c['value']:,.2f} 元，占比 {c['weight']:.1%}，高于目标 {c['target']:.0%}（偏离 {c['deviation']:+.1%}）。"
                f"超出约 {-diff:,.0f} 元：不建议继续加仓，止盈/新资金不要投向这里；若明显超配可分批减到目标。"
            )
        if _emit(db, out, today, rule["id"], f"cat:{cat}", action, msg):
            st["last_fired"] = today
            db.set_state(rule["id"], f"cat:{cat}", st)


# --------------------------------------------------------------------------- #
# 4) 回撤加仓
# --------------------------------------------------------------------------- #
def rule_drawdown_buy(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    cats = set(rule.get("categories") or [])
    lookback = int(rule.get("lookback_days", 250))
    threshold = float(rule.get("drawdown", -0.15))
    max_pct = float(rule.get("max_index_percentile", 0.50))
    require_index = bool(rule.get("require_index", False))
    min_mv = float(rule.get("min_market_value", 100))
    cooldown = int(rule.get("cooldown_days", 20))
    evas = db.latest_eva_map()
    for p in snap["positions"]:
        h = p.holding
        if h.category not in cats or p.est_value < min_mv:
            continue
        eva = evas.get(h.tracked_index) if h.tracked_index else None
        pct = eva["pe_pct"] if eva else None
        if require_index and pct is None:
            continue
        rows = db.nav_history(h.code, limit=lookback + 1)
        dd, high, latest = drawdown_from_high(rows, lookback)
        if dd is None or dd > threshold:
            continue
        if pct is not None and pct > max_pct:
            continue
        st = db.get_state(rule["id"], h.code) or {}
        if _in_cooldown(st, today, cooldown):
            continue
        idx_txt = f"，关联指数 {h.tracked_index} PE分位 {pct:.0%}" if pct is not None else "，暂无关联指数估值"
        proxy_txt = "（代理指数）" if h.index_proxy else ""
        msg = (
            f"「{h.name}」（{h.code}）净值 {latest:.4f}，较近 {lookback} 个交易日高点 {high:.4f} 回撤 {dd:+.1%}"
            f"（阈值 {threshold:.0%}）{idx_txt}{proxy_txt}。满足“回撤 + 估值不贵”条件："
            f"可用计划内的增量资金分批加仓（单次不超过总资产 5%），不要一次打光。"
        )
        if _emit(db, out, today, rule["id"], h.code, "drawdown_buy", msg):
            st["last_fired"] = today
            st["last_drawdown"] = round(dd, 4)
            db.set_state(rule["id"], h.code, st)


# --------------------------------------------------------------------------- #
# 5) 单只仓位上限
# --------------------------------------------------------------------------- #
def rule_position_cap(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    max_w = float(rule.get("max_weight", 0.08))
    exclude = set(rule.get("exclude_categories") or [])
    cooldown = int(rule.get("cooldown_days", 30))
    for p in snap["positions"]:
        h = p.holding
        if h.category in exclude or p.weight is None or p.weight <= max_w:
            continue
        st = db.get_state(rule["id"], h.code) or {}
        if _in_cooldown(st, today, cooldown):
            continue
        msg = (
            f"「{h.name}」（{h.code}）市值 {p.est_value:,.2f} 元，占总资产 {p.weight:.1%}，超过单只上限 {max_w:.0%}。"
            f"后续新资金不再加仓这只；若继续下跌也优先补其他低配类别，避免单一基金风险集中。"
        )
        if _emit(db, out, today, rule["id"], h.code, "position_cap", msg):
            st["last_fired"] = today
            db.set_state(rule["id"], h.code, st)


RULE_FUNCS = {
    "valuation_dca": rule_valuation_dca,
    "take_profit": rule_take_profit,
    "rebalance": rule_rebalance,
    "drawdown_buy": rule_drawdown_buy,
    "position_cap": rule_position_cap,
}


def run_rules(db: Database, cfg: Config, today: str | None = None) -> list[dict]:
    """按配置顺序执行所有启用的规则，返回本次生成的信号列表。"""
    snap = portfolio_snapshot(db, cfg)
    today = today or snap["date"] or _date.today().strftime("%Y-%m-%d")
    out: list[dict] = []
    for rule in cfg.rules:
        fn = RULE_FUNCS.get(rule.get("id"))
        if fn:
            fn(db, cfg, rule, today, snap, out)
    return out