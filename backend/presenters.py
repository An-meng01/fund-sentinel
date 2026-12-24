"""信号展示的唯一事实来源：规则名称、动作标签、信号对象。

report.py（Markdown 日报）、web.py/dashboard.py（看板 JSON）、notify.py（推送）
都必须从这里取展示文案，禁止各自再实现一套。
"""
from __future__ import annotations

from typing import Any

RULE_NAMES: dict[str, str] = {
    "valuation_dca": "估值定投倍数",
    "grid": "慢网格",
    "active_review": "主动基金复核",
    "take_profit": "止盈阶梯",
    "rebalance": "大类再平衡",
    "position_cap": "单只仓位上限",
}

ACTION_LABELS: dict[str, str] = {
    "rebalance_buy": "买入/补仓",
    "rebalance_sell": "减仓/停止加仓",
    "position_cap": "仓位上限",
    "grid_rebase": "网格锚点复核更新",
    "active_trim": "超风险上限减仓",
    "active_cap_alert": "超上限提醒",
    "active_review_drawdown": "回撤复核（不补仓）",
}


KNOWN_RULE_IDS = frozenset(RULE_NAMES)


def is_known_rule(rule_id: str) -> bool:
    return rule_id in RULE_NAMES


def rule_name(rule_id: str) -> str:
    return RULE_NAMES.get(rule_id, rule_id)


def action_label(action: str) -> str:
    """把规则动作码转成统一的中文展示标签。"""
    if action.startswith("dca_"):
        return f"定投 {action[4:]}"
    if action.startswith("take_profit_t"):
        return f"分批止盈（第 {action[-1]} 档）"
    if action.startswith("grid_buy_l"):
        return f"网格买入（第 {action[-1]} 档）"
    if action.startswith("grid_sell_l"):
        return f"网格反弹卖出（第 {action[-1]} 档）"
    return ACTION_LABELS.get(action, action)


def signal_object(fund_code: str, snap: dict[str, Any]) -> str:
    """信号对象展示名：基金为「名称（代码）」，大类为「大类名（大类）」。"""
    if fund_code.startswith("cat:"):
        cat = fund_code[4:]
        label = snap["by_category"].get(cat, {}).get("label", cat)
        return f"{label}（大类）"
    for p in snap["positions"]:
        if p.holding.code == fund_code:
            return f"{p.holding.name}（{fund_code}）"
    return fund_code