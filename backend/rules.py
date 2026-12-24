"""规则引擎：把配置里的规则跑成今天的信号（只提示，不交易）。

与 v0.8 的差异：
- valuation_dca 改用 PE/PB 综合分，且只作用于 core_value（宽基核心）角色；
- 新增 grid：慢网格，按锚点/步长/档位产生买入与反弹卖出提示（状态机跟踪未卖档位）；
- 新增 active_review：主动基金回撤/超风险上限时要求复核，不盲目喊加仓；
- rebalance 使用 5/25 带宽（目标≥20% 用 5 个百分点，小仓位用目标 25%）；
- position_cap 按同基金 A/C 合并计算，避免拆份额规避上限；
- 删除旧的 drawdown_buy（与网格重复，且对无指数的主动基金无信号）。
"""
from __future__ import annotations

from datetime import date as _date
from datetime import datetime

from . import strategy
from .calc import portfolio_snapshot, rebalance_band, valuation_score, valuation_tier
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
# 1) 估值定投倍数（仅核心宽基，PE/PB 综合分）
# --------------------------------------------------------------------------- #
def rule_valuation_dca(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    evas = db.latest_eva_map()
    hmap = cfg.holding_map()
    cooldown = int(rule.get("cooldown_days", 5))
    for b in rule.get("bindings") or []:
        idx, fund = b.get("index"), str(b.get("fund", ""))
        h = hmap.get(fund)
        if h is None or strategy.holding_role(cfg, h) != "core_value":
            continue  # 网格/限额定投/主动/债券/黄金不套用估值定投倍数
        eva = evas.get(idx)
        score = valuation_score(eva)
        if score is None:
            continue
        tier = valuation_tier(cfg.rules, score)
        if not tier:
            continue
        mult = float(tier.get("mult", 1.0))
        if abs(mult - 1.0) < 1e-9:
            continue  # 1.0x 是默认动作，不打扰
        key = f"{idx}:{fund}"
        st = db.get_state(rule["id"], key) or {}
        if _in_cooldown(st, today, cooldown):
            continue
        pe_txt = f"{eva['pe_pct']:.0%}" if eva["pe_pct"] is not None else "—"
        pb_txt = f"{eva['pb_pct']:.0%}" if eva["pb_pct"] is not None else "—"
        msg = (
            f"{eva['name']}（{idx}）估值综合分 {score:.0%}（PE {pe_txt} / PB {pb_txt}）· {tier.get('label', '')} → "
            f"「{h.name}」（{fund}）本次定投参考按 {mult:g}x 执行（仅提示，不会自动修改定投计划金额）"
            + ("（指数为近似代理，仅作参考）" if h.index_proxy else "")
        )
        if _emit(db, out, today, rule["id"], fund, f"dca_{mult:g}x", msg):
            st["last_fired"] = today
            db.set_state(rule["id"], key, st)


# --------------------------------------------------------------------------- #
# 2) 慢网格（状态机：锚点固定，破档买入提示，反弹一格卖一格）
# --------------------------------------------------------------------------- #
def rule_grid(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    evas = db.latest_eva_map()
    total = float(snap.get("total_value") or 0.0)
    ref_date = strategy.ref_date(cfg, snap)
    cap_rule = cfg.rule("position_cap") or {}
    cap_excl = set(cap_rule.get("exclude_categories") or [])
    cap_max = float(cap_rule.get("max_weight", 0.08)) if cap_rule else None
    family_weight: dict[str, float] = {}
    for q in snap["positions"]:
        key = strategy.family_key(q.holding.name)
        family_weight[key] = family_weight.get(key, 0.0) + float(q.weight or 0.0)
    tp_rule = cfg.rule("take_profit") or {}
    tp_cats = set(tp_rule.get("categories") or [])
    tp_excl = {str(x) for x in (tp_rule.get("exclude_codes") or [])}
    tp_gains = [float(t.get("gain", 0)) for t in (tp_rule.get("tiers") or [])]
    tp_min_mv = float(tp_rule.get("min_market_value", 0))
    for p in snap["positions"]:
        h = p.holding
        role = strategy.holding_role(cfg, h)
        if role not in ("core_value", "grid", "gold"):
            continue
        spec = strategy.fund_spec(cfg, h.code)
        budget = float(spec.get("grid_budget") or 0.0)
        if budget <= 0:
            continue  # 预算为 0 = 网格暂停，不产生买入信号
        # 单只显式 max_weight 优先于全局 position_cap 上限
        spec_max = spec.get("max_weight")
        eff_cap = float(spec_max) if spec_max is not None else cap_max
        nav_row = db.latest_nav(h.code)
        if nav_row is None or nav_row["unit"] is None:
            continue
        nav = round(float(nav_row["unit"]), 4)
        nav_date = str(nav_row["date"])

        stored = db.get_state(strategy.GRID_STATE_RULE, h.code)
        if not stored or stored.get("anchor") is None:
            state = strategy.new_grid_state(cfg, h, db, ref_date)
            if state.get("anchor") is None:
                continue
            db.set_state(strategy.GRID_STATE_RULE, h.code, state)
        else:
            state = strategy.load_grid_state(db, cfg, h, ref_date)

        eva = evas.get(h.tracked_index) if h.tracked_index else None
        rebase = strategy.maybe_rebase_grid(db, cfg, h, nav, nav_date, today, eva)
        if rebase is not None:
            msg = (
                f"「{h.name}」（{h.code}）满网格复核周期，锚点由 {rebase['old_anchor']:.4f} 上移至 {rebase['new_anchor']:.4f}"
                f"（步长 {rebase['step']:.1%}）；已清空未卖档位记录。下跌中/估值偏高不会重设锚点。"
            )
            _emit(db, out, today, rule["id"], h.code, "grid_rebase", msg)
            state = strategy.load_grid_state(db, cfg, h, ref_date)

        anchor = float(state["anchor"])
        step = float(state.get("step") or strategy.grid_step(cfg, h, db))
        levels = strategy.grid_levels(anchor, step, budget)
        zone = strategy.zone_for(nav, anchor, step)
        open_levels = {int(x) for x in (state.get("open_levels") or []) if 1 <= int(x) <= len(levels)}
        last_zone = max(0, min(zone, int(state.get("last_zone") or 0)))
        score = valuation_score(eva)
        valuation_block = role == "core_value" and score is not None and score >= 0.80
        fam_w = family_weight.get(strategy.family_key(h.name), 0.0)
        use_cap = eff_cap is not None and (spec_max is not None or h.category not in cap_excl)
        cap_block = bool(use_cap and fam_w > eff_cap + 1e-9)
        cap_room_yuan = max(0.0, (eff_cap - fam_w) * total) if (use_cap and total > 0) else None
        # 组合大类超配只作提示，不再冻结单只基金的网格买入；
        # 网格买入只受估值、仓位上限与止盈冲突约束。
        # 同一只基金当天若同时达到止盈阶梯，优先执行止盈，不再叠加网格卖出，避免双重减仓。
        tp_conflict = bool(
            tp_gains and p.ret is not None and h.category in tp_cats and h.code not in tp_excl
            and (p.est_value or 0.0) >= tp_min_mv and p.ret >= min(tp_gains)
        )

        # 跌破新档位且未被超配/估值/仓位上限限制时，才把该档加入待卖集合并提示买入。
        # 被拦截的档位不进入 open_levels，避免从未提示买入却出现“反弹卖出”的幽灵信号。
        if zone > last_zone:
            room_left = cap_room_yuan
            for k in range(last_zone + 1, zone + 1):
                if k in open_levels:
                    continue
                if valuation_block or cap_block:
                    continue
                if room_left is not None and room_left < 1.0:
                    continue  # 仓位上限已无剩余空间，不触发新档，避免幽灵卖出
                lv = levels[k - 1]
                amt = float(lv["amount_yuan"])
                cap_note = ""
                if room_left is not None and amt > room_left + 1e-9:
                    amt = round(room_left, 2)
                    cap_note = f"（受同基金合并上限 {eff_cap:.0%} 约束，本次最多买入 {amt:,.2f} 元）"
                open_levels.add(k)
                pct_txt = f"（约总资产 {amt / total:.2%}）" if total > 0 else ""
                msg = (
                    f"「{h.name}」（{h.code}）净值 {nav:.4f} 跌破第{k}档 {lv['nav']:.4f}"
                    f"（较锚点 P0={anchor:.4f} 回撤 {lv['drop_pct']:.1%}）；触发第{k}档买入 {amt:,.2f} 元{pct_txt}{cap_note}。"
                    f"只买这一档，不一次打光；若后续继续跌破下一档，再按下一档预算执行。"
                )
                _emit(db, out, today, rule["id"], h.code, f"grid_buy_l{k}", msg)
                if room_left is not None:
                    room_left = max(0.0, room_left - amt)

        # 反弹一格卖一格：达到上一格卖出线的未卖档位逐个提示卖出
        for k in sorted(open_levels):
            if tp_conflict:
                break  # 止盈优先，档位保留待后续反弹再按网格处理
            trigger = strategy.sell_trigger_nav(anchor, step, k)
            if nav < trigger:
                continue
            lv = levels[k - 1]
            amt = float(lv["amount_yuan"])
            pct_txt = f"（约总资产 {amt / total:.2%}）" if total > 0 else ""
            msg = (
                f"「{h.name}」（{h.code}）净值 {nav:.4f} 已反弹至第{k}档卖出线 {trigger:.4f}；"
                f"卖出第{k}档对应份额（约 {amt:,.2f} 元{pct_txt}）。反弹一格卖一格，不按成本价机械止盈。"
            )
            _emit(db, out, today, rule["id"], h.code, f"grid_sell_l{k}", msg)
            open_levels.discard(k)

        state["open_levels"] = sorted(open_levels)
        state["last_zone"] = zone
        db.set_state(strategy.GRID_STATE_RULE, h.code, state)


# --------------------------------------------------------------------------- #
# 3) 主动基金复核（不自动补仓，只在回撤/超上限时要求检查逻辑）
# --------------------------------------------------------------------------- #
def rule_active_review(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    cooldown = int(rule.get("cooldown_days", 30))
    drawdown_threshold = float(rule.get("review_drawdown", -0.25))
    risk_budget = float(cfg.strategy.get("risk_budget") or 0.015)
    total = float(snap.get("total_value") or 0.0)
    if total <= 0:
        return
    family_weight: dict[str, float] = {}
    for p in snap["positions"]:
        key = strategy.family_key(p.holding.name)
        family_weight[key] = family_weight.get(key, 0.0) + float(p.weight or 0.0)
    for p in snap["positions"]:
        h = p.holding
        if strategy.holding_role(cfg, h) != "active":
            continue
        spec = strategy.fund_spec(cfg, h.code)
        vol = strategy.annualized_vol(db, h.code)
        max_w = spec.get("max_weight")
        if max_w is None:
            max_w = min(float(strategy.ROLE_META["active"]["max_weight"]), risk_budget / vol if vol else 0.04)
        max_w = float(max_w)
        rows = db.nav_history(h.code, limit=250)
        clean = [float(r["unit"]) for r in rows if r["unit"] is not None and float(r["unit"]) > 0]
        dd = clean[-1] / max(clean) - 1.0 if len(clean) >= 2 and max(clean) > 0 else None
        gw = family_weight.get(strategy.family_key(h.name), float(p.weight or 0.0))
        over = gw > max_w + 1e-9
        deep_dd = dd is not None and dd <= drawdown_threshold
        if not over and not deep_dd:
            continue
        st = db.get_state(rule["id"], h.code) or {}
        if _in_cooldown(st, today, cooldown):
            continue
        if over:
            action = "active_trim"
            excess = (gw - max_w) * total
            msg = (
                f"「{h.name}」（{h.code}）同基金合并占比 {gw:.1%}，超过风险上限 {max_w:.0%}"
                f"（单只风险预算 {risk_budget:.1%}÷年化波动 {vol:.0%}）。主动基金不补仓：优先减仓约 {excess:,.2f} 元或至少冻结新增资金。" if vol else
                f"「{h.name}」（{h.code}）同基金合并占比 {gw:.1%}，超过上限 {max_w:.0%}；先减仓约 {excess:,.2f} 元或冻结新增资金。"
            )
        else:
            action = "active_review_drawdown"
            msg = (
                f"「{h.name}」（{h.code}）较近 250 日高点回撤 {dd:+.1%}。主动基金不按指数估值抄底：先复核基金经理、风格漂移与重仓逻辑；"
                f"连续 2 季跑输同类或投资逻辑破坏则退出，否则维持原仓位、不追加网格。"
            )
        if _emit(db, out, today, rule["id"], h.code, action, msg):
            st["last_fired"] = today
            db.set_state(rule["id"], h.code, st)


# --------------------------------------------------------------------------- #
# 4) 止盈阶梯（状态机，卫星仓位）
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
        try:
            fired_tier = int(st.get("tier", 0))
        except (TypeError, ValueError):
            fired_tier = 0
        fired_tier = max(0, min(len(tiers), fired_tier))
        if p.ret < reset_below and fired_tier > 0:
            st["tier"] = 0
            db.set_state(rule["id"], h.code, st)
            fired_tier = 0
        level = sum(1 for g in gains_asc if p.ret >= g)
        if level <= fired_tier:
            continue
        if _in_cooldown(st, today, cooldown):
            continue
        tier = tiers[len(tiers) - 1 - fired_tier]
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
# 5) 大类再平衡（5/25 带宽）
# --------------------------------------------------------------------------- #
def rule_rebalance(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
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
        band = rebalance_band(c["target"])
        if abs(c["deviation"]) < band:
            continue
        diff = c["target"] * total - c["value"]
        if abs(diff) < min_amount:
            continue
        items.append((priority.index(cat) if cat in priority else len(priority), cat, c | {"diff": diff, "band": band}))
    items.sort(key=lambda x: x[0])
    for _, cat, c in items:
        st = db.get_state(rule["id"], f"cat:{cat}") or {}
        if _in_cooldown(st, today, cooldown):
            continue
        diff = c["diff"]
        label = c["label"]
        band = c["band"]
        if diff > 0:
            action = "rebalance_buy"
            msg = (
                f"【{label}】当前 {c['value']:,.2f} 元，占比 {c['weight']:.1%}，低于目标 {c['target']:.0%}（偏离 {c['deviation']:+.1%}，带宽 ±{band:.1%}）。"
                f"下次发工资/有新资金时，优先补约 {diff:,.0f} 元到「{label}」，而不是卖掉超配部分去追。"
            )
        else:
            action = "rebalance_sell"
            msg = (
                f"【{label}】当前 {c['value']:,.2f} 元，占比 {c['weight']:.1%}，高于目标 {c['target']:.0%}（偏离 {c['deviation']:+.1%}，带宽 ±{band:.1%}）。"
                f"超出约 {-diff:,.0f} 元：不建议继续加仓，止盈/新资金不要投向这里；若明显超配可分批减到目标。"
            )
        if _emit(db, out, today, rule["id"], f"cat:{cat}", action, msg):
            st["last_fired"] = today
            db.set_state(rule["id"], f"cat:{cat}", st)


# --------------------------------------------------------------------------- #
# 6) 单只/同基金合并仓位上限
# --------------------------------------------------------------------------- #
def rule_position_cap(db: Database, cfg: Config, rule: dict, today: str, snap: dict, out: list[dict]) -> None:
    max_w = float(rule.get("max_weight", 0.08))
    exclude = set(rule.get("exclude_categories") or [])
    cooldown = int(rule.get("cooldown_days", 30))
    total = float(snap.get("total_value") or 0.0)
    if total <= 0:
        return
    groups: dict[str, dict] = {}
    for p in snap["positions"]:
        h = p.holding
        if h.category in exclude or p.weight is None:
            continue
        key = strategy.family_key(h.name)
        g = groups.setdefault(key, {"weight": 0.0, "value": 0.0, "label": key, "positions": []})
        g["weight"] += float(p.weight)
        g["value"] += float(p.est_value)
        g["positions"].append(p)
    for g in groups.values():
        if g["weight"] <= max_w:
            continue
        lead = max(g["positions"], key=lambda x: float(x.est_value or 0))
        h = lead.holding
        st = db.get_state(rule["id"], h.code) or {}
        if _in_cooldown(st, today, cooldown):
            continue
        codes = "、".join(f"{x.holding.name}（{x.holding.code}）" for x in g["positions"])
        excess = (g["weight"] - max_w) * total
        msg = (
            f"{codes} 同基金合并市值 {g['value']:,.2f} 元，占总资产 {g['weight']:.1%}，超过单只/同基金合并上限 {max_w:.0%}。"
            f"后续新资金不再加仓；若继续下跌也优先补其他低配类别，可分批减仓约 {excess:,.2f} 元，避免单一基金风险集中。"
        )
        if _emit(db, out, today, rule["id"], h.code, "position_cap", msg):
            st["last_fired"] = today
            db.set_state(rule["id"], h.code, st)


RULE_FUNCS = {
    "valuation_dca": rule_valuation_dca,
    "grid": rule_grid,
    "active_review": rule_active_review,
    "take_profit": rule_take_profit,
    "rebalance": rule_rebalance,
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