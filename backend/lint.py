"""策略配置静态检查（lint）：在 config.py 的类型/取值校验之外，检查策略是否“可研究、可复核、不自相矛盾”。

只读取配置，不连数据库、不改任何文件。输出 items 列表：
    {"level": "error"|"warn"|"info", "code": "L02", "fund": "018957"|None, "message": "..."}
error 表示策略配置存在逻辑错误（应当修复），warn 表示研究/纪律缺口（不阻断看板，但应补齐）。
"""
from __future__ import annotations

from datetime import date

from .config import Config
from .strategy import _trigger_key, holding_role

_LEVEL_ICON = {"error": "✗", "warn": "!", "info": "✓"}
_GRID_ROLES = {"core_value", "grid", "gold"}


def _item(level: str, code: str, message: str, fund: str | None = None) -> dict:
    return {"level": level, "code": code, "fund": fund, "message": message}


def lint_strategies(cfg: Config, today: str | None = None) -> list[dict]:
    """对 strategy.yaml 中每只基金的策略做静态检查，返回问题列表（无问题时返回一条 info）。"""
    funds = cfg.strategy.get("funds") or {}
    if not isinstance(funds, dict):
        return [_item("error", "L01", "strategy.yaml funds 不是映射")]
    hmap = cfg.holding_map()
    today = today or date.today().isoformat()
    review_days = int(cfg.strategy.get("review_days") or 180)
    items: list[dict] = []
    custom_codes: list[str] = []
    kind_counts: dict[str, int] = {}
    funds_with_triggers = 0
    for code, spec in funds.items():
        if not isinstance(spec, dict):
            continue
        triggers = spec.get("triggers") or []
        if code not in hmap:
            items.append(_item("warn", "L01", "策略配置了但 funds.yaml 持仓里没有这只基金（孤儿配置）", code))
        custom_keys = ("strategy", "buy_rule", "sell_rule", "exit_rule", "thesis", "rule_family")
        has_custom = bool(
            triggers
            or spec.get("evidence")
            or spec.get("invalidation")
            or any(str(spec.get(k) or "").strip() for k in custom_keys)
        )
        if not has_custom:
            continue
        custom_codes.append(code)
        if triggers:
            funds_with_triggers += 1
        # L02 重复触发条件（与 trigger_key 语义一致：同 side/kind/参数视为同一条）
        seen: dict[str, int] = {}
        for i, trig in enumerate(triggers):
            key = _trigger_key(trig)
            if key in seen:
                items.append(_item("error", "L02", f"触发条件重复：triggers[{seen[key]}] 与 triggers[{i}] 都是 {key}", code))
            else:
                seen[key] = i
        # L03 规则族：先写“这是什么套路”，再写参数
        if not str(spec.get("rule_family") or "").strip():
            items.append(_item("warn", "L03", "缺少 rule_family（规则族，如 trend_follow / dip_tranche / trailing_exit）", code))
        # L04 证据
        if not (spec.get("evidence") or []):
            items.append(_item("warn", "L04", "缺少 evidence（支持该规则族的事实，需可追溯来源与日期）", code))
        # L05 失效条件
        if not (spec.get("invalidation") or []):
            items.append(_item("warn", "L05", "缺少 invalidation（什么事实出现后这条策略作废）", code))
        # L06 买入触发总额 vs 预算
        buy_sum = sum(float(t.get("amount_yuan") or 0.0) for t in triggers if t.get("side") == "buy")
        if spec.get("budget_yuan") is not None and buy_sum > float(spec["budget_yuan"]) + 1e-6:
            items.append(
                _item("warn", "L06", f"买入触发金额合计 {buy_sum:,.0f} 元 > 策略预算 {float(spec['budget_yuan']):,.0f} 元", code)
            )
        # L07 角色与网格是否匹配
        role = holding_role(cfg, hmap[code]) if code in hmap else str(spec.get("role") or "")
        grid_budget = float(spec.get("grid_budget") or 0.0)
        if grid_budget > 0 and role not in _GRID_ROLES:
            items.append(_item("warn", "L07", f"角色 {role} 不适用网格，但配置了 grid_budget={grid_budget:,.0f}", code))
        # L08 观察仓买入触发
        if role == "watch" and any(t.get("side") == "buy" for t in triggers):
            items.append(_item("warn", "L08", "watch 观察仓配置了买入触发：观察仓默认不新增资金，确认是否已决定补足", code))
        # L09 条件过多
        if len(triggers) > 6:
            items.append(_item("warn", "L09", f"触发条件 {len(triggers)} 条 > 6：条件过多容易互相打架，建议合并", code))
        # L10 证据过期（超过两个复核周期）
        as_of = spec.get("as_of")
        if as_of:
            try:
                age = (date.fromisoformat(today) - date.fromisoformat(str(as_of))).days
            except ValueError:
                age = None
            if age is not None and age > review_days * 2:
                items.append(_item("warn", "L10", f"证据日期 as_of={as_of} 距今 {age} 天（> {review_days * 2} 天），请复核证据", code))
        for kind in {str(t.get("kind") or "") for t in triggers}:
            if kind:
                kind_counts[kind] = kind_counts.get(kind, 0) + 1
    # L11 规则族同质化：多数基金用同一类触发条件，通常意味着策略没有按各自逻辑设计
    if funds_with_triggers >= 5:
        for kind, cnt in kind_counts.items():
            if cnt / funds_with_triggers >= 0.8:
                items.append(
                    _item(
                        "warn",
                        "L11",
                        f"同质化：{cnt}/{funds_with_triggers} 只配置了触发的基金都使用 {kind}；不同基金应体现不同规则族",
                    )
                )
    if not items:
        items.append(_item("info", "L00", "未发现问题：已检查的策略均具备规则族、证据与失效条件"))
    return items


def lint_summary(items: list[dict]) -> dict:
    counts = {"error": 0, "warn": 0, "info": 0}
    for it in items:
        counts[it["level"]] = counts.get(it["level"], 0) + 1
    return counts


def format_lint(items: list[dict]) -> str:
    lines: list[str] = []
    for it in items:
        icon = _LEVEL_ICON.get(it["level"], "-")
        fund = f"{it['fund']} " if it.get("fund") else ""
        lines.append(f"{icon} [{it['code']}] {fund}{it['message']}")
    counts = lint_summary(items)
    lines.append(f"\n合计：error {counts['error']} / warn {counts['warn']} / info {counts['info']}")
    return "\n".join(lines)