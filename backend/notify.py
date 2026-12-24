"""飞书自定义机器人推送（webhook 留空或 enabled=false 时不发送）。"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime

from .config import Config

RULE_NAMES = {
    "valuation_dca": "估值定投倍数",
    "take_profit": "止盈阶梯",
    "rebalance": "大类再平衡",
    "drawdown_buy": "回撤加仓",
    "position_cap": "单只仓位上限",
}


def build_text(db, cfg: Config, date: str) -> str:
    signals = db.signals(date=date, limit=15)
    head = f"【基金哨兵】{date} 信号 {len(signals)} 条"
    if not signals:
        return head + "\n今日无规则触发，按原计划执行。\n（仅为规则化提示，不构成投资建议）"
    lines = [head]
    for i, s in enumerate(signals, 1):
        rname = RULE_NAMES.get(s["rule_id"], s["rule_id"])
        lines.append(f"{i}. [{rname}] {s['message']}")
    lines.append("（仅为规则化提示，不构成投资建议）")
    return "\n".join(lines)


def send_feishu(webhook: str, text: str, timeout: float = 10) -> tuple[bool, str]:
    payload = json.dumps({"msg_type": "text", "content": {"text": text}}).encode("utf-8")
    req = urllib.request.Request(webhook, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
        data = json.loads(body) if body else {}
        ok = data.get("code", data.get("StatusCode", 0)) == 0
        return ok, body[:200]
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def push(db, cfg: Config, date: str | None = None) -> tuple[str, str]:
    """返回 (状态, 说明)。状态：sent / skipped / failed。"""
    ncfg = cfg.settings.get("notify", {})
    webhook = str(ncfg.get("webhook") or "").strip()
    if not ncfg.get("enabled") or not webhook:
        return "skipped", "未启用推送或未填写 webhook，已跳过"
    if not webhook.startswith("https://"):
        return "failed", "webhook 不是 https 链接，已忽略"
    signals = db.signals(date=date, limit=1) if date else db.signals(limit=1)
    if not signals and not ncfg.get("send_when_no_signal"):
        return "skipped", "今日无信号且未开启无信号推送"
    d = date or (signals[0]["date"] if signals else datetime.now().strftime("%Y-%m-%d"))
    ok, detail = send_feishu(webhook, build_text(db, cfg, d))
    return ("sent" if ok else "failed"), detail