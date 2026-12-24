"""交易流水账本：把每日操作记成可追溯流水，并叠加到期初持仓上计算当前份额/成本/在途。

口径：
- 期初持仓来自 config/funds.yaml（shares / cost / in_transit），账本不修改 YAML。
- buy      加仓/买入：金额=实际支付（含费用）。填了确认份额（或金额+确认净值）则份额增加、成本增加；
           未填份额则整笔记为在途（in_transit += 金额，同时计入成本）。
- confirm  在途确认：amount 为本次确认的在途金额（从 in_transit 扣除），shares 为确认份额；成本不变。
- sell     止盈/卖出：按移动加权平均成本减少持仓成本（仅已确认份额，不含在途）；
           金额可选，为实际到手金额，用于计算已实现盈亏。
- dividend 现金分红：冲减持仓成本，份额不变。
- reinvest 红利再投：增加份额，成本不变。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from .config import Config, Holding
from .db import Database

KINDS = ("buy", "sell", "dividend", "reinvest", "confirm")
KIND_LABELS = {
    "buy": "加仓/买入",
    "sell": "止盈/卖出",
    "dividend": "现金分红",
    "reinvest": "红利再投",
    "confirm": "在途确认",
}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EPS = 1e-6


class LedgerError(ValueError):
    """交易录入/撤销的业务校验错误（对应 HTTP 400）。"""


@dataclass
class HoldingState:
    shares: float
    cost: float
    in_transit: float


def _base_states(holdings: list[Holding]) -> dict[str, HoldingState]:
    return {
        h.code: HoldingState(shares=float(h.shares or 0.0), cost=float(h.cost or 0.0), in_transit=float(h.in_transit or 0.0))
        for h in holdings
    }


def replay(holdings: list[Holding], txns: list) -> tuple[dict[str, HoldingState], dict[int, dict]]:
    """按期初持仓 + 有效流水顺序重放，返回 (各基金状态, 每笔流水附加信息)。

    任何导致份额/在途为负的流水序列都会抛 LedgerError，防止账本进入不一致状态。
    """
    states = _base_states(holdings)
    meta: dict[int, dict] = {}
    for row in sorted(txns, key=lambda r: (str(r["date"]), int(r["id"]))):
        code = str(row["code"])
        kind = str(row["kind"])
        st = states.get(code)
        if st is None:
            raise LedgerError(f"交易记录引用了不存在的基金：{code}")
        amount = float(row["amount"] or 0.0)
        shares = float(row["shares"] or 0.0)
        realized: float | None = None
        if kind == "buy":
            if amount <= 0:
                raise LedgerError(f"{code} 买入金额必须大于 0")
            st.cost += amount
            if shares > 0:
                st.shares += shares
            else:
                st.in_transit += amount
        elif kind == "confirm":
            if amount <= 0 or shares <= 0:
                raise LedgerError(f"{code} 在途确认的金额与份额必须大于 0")
            if amount > st.in_transit + 0.01:
                raise LedgerError(f"{code} 确认金额超过在途余额（当前在途 {st.in_transit:.2f} 元）")
            st.in_transit = max(0.0, st.in_transit - amount)
            st.shares += shares
        elif kind == "sell":
            if shares <= 0:
                raise LedgerError(f"{code} 卖出份额必须大于 0")
            if shares > st.shares + _EPS:
                raise LedgerError(f"{code} 卖出份额超过可用份额（当前 {st.shares:.4f} 份）")
            if st.shares - shares <= _EPS:
                shares = st.shares
            avg_cost = (st.cost - st.in_transit) / st.shares if st.shares > 0 else 0.0
            removed = shares * avg_cost
            st.shares = 0.0 if st.shares - shares <= _EPS else st.shares - shares
            st.cost = st.in_transit if st.shares == 0.0 else st.cost - removed
            if amount > 0:
                realized = round(amount - removed, 2)
        elif kind == "dividend":
            if amount <= 0:
                raise LedgerError(f"{code} 现金分红金额必须大于 0")
            st.cost -= amount
        elif kind == "reinvest":
            if shares <= 0:
                raise LedgerError(f"{code} 红利再投份额必须大于 0")
            st.shares += shares
        else:
            raise LedgerError(f"未知操作类型：{kind}")
        meta[int(row["id"])] = {"realized_pnl": realized, "pending": kind == "buy" and shares <= 0}
    return states, meta


def effective_holdings(db: Database, cfg: Config) -> list[Holding]:
    """返回叠加全部有效流水后的当前持仓副本（不修改 cfg.holdings / funds.yaml）。"""
    txns = db.txns(active_only=True)
    if not txns:
        return list(cfg.holdings)
    states, _ = replay(cfg.holdings, txns)
    out: list[Holding] = []
    for h in cfg.holdings:
        st = states[h.code]
        out.append(
            replace(
                h,
                shares=round(st.shares, 6),
                cost=round(st.cost, 2),
                in_transit=round(st.in_transit, 2),
            )
        )
    return out


def _effective_map(db: Database, cfg: Config) -> dict[str, Holding]:
    return {h.code: h for h in effective_holdings(db, cfg)}


def _number(value: Any, label: str, required: bool = False) -> float | None:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if required:
            raise LedgerError(f"{label}不能为空")
        return None
    if isinstance(value, bool):
        raise LedgerError(f"{label}必须是数字")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise LedgerError(f"{label}必须是数字") from exc
    if not math.isfinite(num):
        raise LedgerError(f"{label}必须是有限数字")
    return num


def _parse_date(value: Any, today: str | None = None) -> str:
    today = today or datetime.now().strftime("%Y-%m-%d")
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return today
    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        raise LedgerError("日期格式应为 YYYY-MM-DD")
    text = value.strip()
    try:
        dt = datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise LedgerError(f"无效的日期：{text}") from exc
    if dt.strftime("%Y-%m-%d") != text:
        raise LedgerError(f"无效的日期：{text}")
    if text > today:
        raise LedgerError("操作日期不能晚于今天")
    return text


def add_transaction(db: Database, cfg: Config, payload: dict, today: str | None = None) -> dict:
    """校验并写入一笔操作流水，返回新增流水的展示数据与操作后的持仓状态。

    today 仅用于内部补跑（如定投任务按指定执行日）校验“不晚于执行日”；
    普通手工录入不传，默认系统当天。
    """
    if not isinstance(payload, dict):
        raise LedgerError("请求体必须是 JSON 对象")
    hmap = cfg.holding_map()
    code = str(payload.get("code") or "").strip()
    if code not in hmap:
        raise LedgerError(f"未找到持仓基金：{code or '（空）'}")
    kind = str(payload.get("kind") or "").strip()
    if kind not in KINDS:
        raise LedgerError(f"未知操作类型：{kind or '（空）'}")
    date = _parse_date(payload.get("date"), today)

    amount = _number(payload.get("amount"), "金额") or 0.0
    shares = _number(payload.get("shares"), "份额") or 0.0
    price = _number(payload.get("price"), "确认净值")
    note_raw = payload.get("note")
    if note_raw is None:
        note = ""
    elif isinstance(note_raw, str):
        note = note_raw.strip()
    else:
        raise LedgerError("备注必须是文本")
    if len(note) > 200:
        raise LedgerError("备注不能超过 200 个字符")

    if amount < 0:
        raise LedgerError("金额不能为负数")
    if shares < 0:
        raise LedgerError("份额不能为负数")
    if price is not None and price <= 0:
        raise LedgerError("确认净值必须大于 0")
    amount = round(amount, 2)
    shares = round(shares, 4)

    txns = db.txns(active_only=True)
    states, _ = replay(cfg.holdings, txns)
    st = states[code]

    if kind == "buy":
        if amount <= 0:
            raise LedgerError("加仓/买入金额必须大于 0")
        if shares <= 0 and price:
            shares = round(amount / price, 4)
    elif kind == "confirm":
        if amount <= 0:
            raise LedgerError("在途确认金额必须大于 0")
        if amount > st.in_transit + 0.01:
            raise LedgerError(f"确认金额超过当前在途金额（{st.in_transit:.2f} 元）")
        if amount > st.in_transit:
            amount = round(st.in_transit, 2)
        if shares <= 0 and price:
            shares = round(amount / price, 4)
        if shares <= 0:
            raise LedgerError("在途确认需要填写确认份额，或填写确认净值自动估算")
    elif kind == "sell":
        if shares <= 0:
            raise LedgerError("止盈/卖出份额必须大于 0")
        if shares > st.shares + _EPS:
            raise LedgerError(f"卖出份额超过可用份额（当前 {st.shares:.4f} 份）")
        if st.shares - shares <= _EPS:
            shares = round(st.shares, 6)
        if amount <= 0:
            amount = 0.0
    elif kind == "dividend":
        if amount <= 0:
            raise LedgerError("现金分红金额必须大于 0")
        if shares > 0:
            raise LedgerError("现金分红不需要填写份额")
        shares = 0.0
        price = None
    elif kind == "reinvest":
        if shares <= 0 and amount > 0 and price:
            shares = round(amount / price, 4)
        if shares <= 0:
            raise LedgerError("红利再投需要填写再投份额，或填写分红金额与确认净值自动估算")
        if amount < 0:
            amount = 0.0

    # 归一化后的字段先做一次完整重放校验，确保新流水不会让账本失效。
    next_id = max([int(r["id"]) for r in txns] + [0]) + 1
    candidate = {"id": next_id, "date": date, "code": code, "kind": kind, "amount": amount, "shares": shares}
    replay(cfg.holdings, list(txns) + [candidate])

    txn_id = db.insert_txn(date=date, code=code, kind=kind, amount=amount, shares=shares, price=price, note=note)
    try:
        latest = list_transactions(db, cfg, limit=1)
    except Exception:
        db.remove_txn(txn_id)
        raise
    txn = next((t for t in latest if t["id"] == txn_id), latest[0] if latest else None)
    eff = _effective_map(db, cfg)[code]
    return {
        "transaction": txn,
        "holding": {"code": code, "shares": eff.shares, "cost": eff.cost, "in_transit": eff.in_transit},
    }


def list_transactions(db: Database, cfg: Config, limit: int = 30) -> list[dict]:
    """返回最近的交易流水（按日期、id 倒序），附带已实现盈亏与在途标记。"""
    rows = db.txns(active_only=True)
    if not rows:
        return []
    states, meta = replay(cfg.holdings, rows)
    hmap = cfg.holding_map()
    plabels = cfg.platform_labels()
    out: list[dict] = []
    for row in reversed(sorted(rows, key=lambda r: (str(r["date"]), int(r["id"])))):
        if len(out) >= max(1, int(limit)):
            break
        h = hmap.get(row["code"])
        m = meta.get(int(row["id"]), {})
        out.append(
            {
                "id": int(row["id"]),
                "date": row["date"],
                "code": row["code"],
                "name": h.name if h else row["code"],
                "platform": h.platform if h else "",
                "platform_label": plabels.get(h.platform, h.platform) if h else "",
                "kind": row["kind"],
                "kind_label": KIND_LABELS.get(row["kind"], row["kind"]),
                "amount": round(float(row["amount"] or 0.0), 2),
                "shares": round(float(row["shares"] or 0.0), 6),
                "price": row["price"],
                "note": row["note"] or "",
                "realized_pnl": m.get("realized_pnl"),
                "pending": bool(m.get("pending")),
                "created_at": row["created_at"],
            }
        )
    return out


def void_transaction(db: Database, cfg: Config, txn_id: int) -> dict:
    """撤销（作废）一笔流水；若撤销会导致后续流水份额不足则拒绝。"""
    rows = db.txns(active_only=True)
    target = next((r for r in rows if int(r["id"]) == int(txn_id)), None)
    if target is None:
        raise LedgerError("未找到该操作记录（可能已撤销）")
    remaining = [r for r in rows if int(r["id"]) != int(txn_id)]
    try:
        replay(cfg.holdings, remaining)
    except LedgerError as exc:
        raise LedgerError(f"无法撤销：撤销后会导致后续交易份额不足（{exc}）") from exc
    db.void_txn(int(txn_id))
    eff = _effective_map(db, cfg).get(str(target["code"]))
    return {
        "voided": {"id": int(txn_id), "code": target["code"], "kind": target["kind"], "date": target["date"]},
        "holding": {"code": target["code"], "shares": eff.shares, "cost": eff.cost, "in_transit": eff.in_transit} if eff else None,
    }