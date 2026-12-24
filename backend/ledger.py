"""交易流水账本：把每日操作记成可追溯流水，并叠加到期初持仓上计算当前份额/成本/在途。

口径：
- 期初持仓来自 config/funds.yaml（shares / cost / in_transit），账本不修改 YAML。
- buy      加仓/买入：金额=实际支付（含费用），fee_rate 为小数申购费率（0.0015 = 0.15%），按外扣法
           净申购金额 = 金额 / (1 + 费率)。填了确认份额（或金额+确认净值）则份额增加、成本增加；
           未填份额则先记在途（in_transit += 金额，同时计入成本）。
- 自动确认  未确认买入（日期早于今天）若能在净值表找到「交易日当日或之后首个交易日」的单位净值，
           则按该净值自动确认份额（不改写原始流水，读取时动态推导）；今天的买入、尚无净值的买入、
           已用手动在途确认覆盖过的批次保持/按原流水处理，避免重复确认。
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


def _today_str(today: str | None = None) -> str:
    return today or datetime.now().strftime("%Y-%m-%d")


def _row_value(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default


def _net_amount(amount: float, fee_rate: float) -> float:
    """外扣法：净申购金额 = 申购金额 / (1 + 申购费率)。"""
    return amount / (1.0 + fee_rate) if fee_rate > 0 else amount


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
            # 基金已从 funds.yaml 移除但历史流水仍保留：以零期初重放，不阻断全局读取。
            st = HoldingState(shares=0.0, cost=0.0, in_transit=0.0)
            states[code] = st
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


def _resolve_pending_buys(db: Database, rows: list, today: str) -> tuple[list, dict[int, dict]]:
    """把“日期早于今天、尚未确认、净值已出炉”的买入转成有效确认份额（不改数据库）。

    - 匹配交易日：取交易申请日 T 当日或之后首个有效单位净值，且不超过 today；
      非交易日/节假日自然顺延到下一交易日，QDII 净值未出时继续留在在途。
    - 若后续已有手动 confirm 流水，先按先进先出消耗在途买入批次；被手动确认触及的批次
      不再自动确认，避免“手动确认 + 自动确认”重复计份额或让在途变成负数。
    """
    ordered = sorted(rows, key=lambda r: (str(r["date"]), int(r["id"])))
    lots_by_code: dict[str, list[dict]] = {}
    lots_by_id: dict[int, dict] = {}
    for row in ordered:
        code = str(row["code"])
        kind = str(row["kind"])
        amount = float(row["amount"] or 0.0)
        if kind == "buy" and float(row["shares"] or 0.0) <= 0 and amount > 0:
            lot = {"id": int(row["id"]), "left": amount, "touched": False}
            lots_by_code.setdefault(code, []).append(lot)
            lots_by_id[lot["id"]] = lot
        elif kind == "confirm" and amount > 0:
            remain = amount
            for lot in lots_by_code.get(code, []):
                if remain <= _EPS:
                    break
                if lot["left"] <= _EPS:
                    continue
                take = min(lot["left"], remain)
                lot["left"] -= take
                remain -= take
                lot["touched"] = True

    resolved: list = []
    auto_meta: dict[int, dict] = {}
    for row in ordered:
        rid = int(row["id"])
        lot = lots_by_id.get(rid)
        if lot is not None and lot["touched"]:
            # 手动确认已覆盖（或部分覆盖）该买入：按剩余未确认额派生 pending，不再显示整笔在途。
            auto_meta[rid] = {"pending": lot["left"] > _EPS}
            resolved.append(row)
            continue
        if lot is not None and not lot["touched"] and str(row["date"]) < today:
            nav = db.nav_on_or_after(str(row["code"]), str(row["date"]), today)
            if nav is not None:
                unit = float(nav["unit"] or 0.0)
                rate = float(_row_value(row, "fee_rate", 0.0) or 0.0)
                if unit > 0 and 0.0 <= rate < 1.0:
                    done_shares = round(_net_amount(float(row["amount"] or 0.0), rate) / unit, 4)
                    if done_shares > 0:
                        copy = dict(row)
                        copy["shares"] = done_shares
                        copy["price"] = unit
                        resolved.append(copy)
                        auto_meta[rid] = {
                            "auto_confirmed": True,
                            "confirm_nav": unit,
                            "confirm_nav_date": str(nav["date"]),
                        }
                        continue
        resolved.append(row)
    return resolved, auto_meta


def _resolved_replay(
    db: Database, holdings: list[Holding], rows: list, today: str | None = None
) -> tuple[dict[str, HoldingState], dict[int, dict]]:
    if not rows:
        return _base_states(holdings), {}
    resolved, auto_meta = _resolve_pending_buys(db, rows, _today_str(today))
    states, meta = replay(holdings, resolved)
    for rid, extra in auto_meta.items():
        entry = meta.setdefault(rid, {})
        entry.update(extra)
        if extra.get("auto_confirmed"):
            entry["pending"] = False
    return states, meta


def effective_holdings(db: Database, cfg: Config, today: str | None = None) -> list[Holding]:
    """返回叠加全部有效流水后的当前持仓副本（不修改 cfg.holdings / funds.yaml）。"""
    txns = db.txns(active_only=True)
    if not txns:
        return list(cfg.holdings)
    states, _ = _resolved_replay(db, cfg.holdings, txns, today)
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


def _effective_map(db: Database, cfg: Config, today: str | None = None) -> dict[str, Holding]:
    return {h.code: h for h in effective_holdings(db, cfg, today)}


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


def add_transaction(
    db: Database,
    cfg: Config,
    payload: dict,
    today: str | None = None,
    source: str = "manual",
    source_ref: str | None = None,
) -> dict:
    """校验并写入一笔操作流水，返回新增流水的展示数据与操作后的持仓状态。

    today 仅用于内部补跑（如定投任务按指定执行日）校验“不晚于执行日”；
    普通手工录入不传，默认系统当天。
    """
    if not isinstance(payload, dict):
        raise LedgerError("请求体必须是 JSON 对象")
    day = _today_str(today)
    hmap = cfg.holding_map()
    code = str(payload.get("code") or "").strip()
    if code not in hmap:
        raise LedgerError(f"未找到持仓基金：{code or '（空）'}")
    kind = str(payload.get("kind") or "").strip()
    if kind not in KINDS:
        raise LedgerError(f"未知操作类型：{kind or '（空）'}")
    date = _parse_date(payload.get("date"), day)

    amount = _number(payload.get("amount"), "金额") or 0.0
    shares = _number(payload.get("shares"), "份额") or 0.0
    price = _number(payload.get("price"), "确认净值")
    fee_rate = _number(payload.get("fee_rate"), "申购费率") or 0.0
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
    if fee_rate < 0:
        raise LedgerError("申购费率不能为负数")
    if fee_rate >= 1:
        raise LedgerError("申购费率应小于 100%（请用小数，如 0.0015 表示 0.15%）")
    if kind != "buy":
        fee_rate = 0.0
    amount = round(amount, 2)
    shares = round(shares, 4)
    fee_rate = round(fee_rate, 6)

    txns = db.txns(active_only=True)
    if kind == "confirm":
        # 在途确认可覆盖“本可自动确认”的买入批次：先用原始流水看在途余额，
        # 若历史流水已依赖自动确认份额导致原始重放失败，再退回动态重放。
        try:
            states, _ = replay(cfg.holdings, txns)
        except LedgerError:
            states, _ = _resolved_replay(db, cfg.holdings, txns, day)
    else:
        states, _ = _resolved_replay(db, cfg.holdings, txns, day)
    st = states[code]

    if kind == "buy":
        if amount <= 0:
            raise LedgerError("加仓/买入金额必须大于 0")
        if shares <= 0 and price:
            shares = round(_net_amount(amount, fee_rate) / price, 4)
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
    candidate = {
        "id": next_id, "date": date, "code": code, "kind": kind,
        "amount": amount, "shares": shares, "price": price, "fee_rate": fee_rate,
    }
    _resolved_replay(db, cfg.holdings, list(txns) + [candidate], day)

    txn_id = db.insert_txn(
        date=date, code=code, kind=kind, amount=amount, shares=shares, price=price,
        fee_rate=fee_rate, note=note, source=source, source_ref=source_ref,
    )
    try:
        all_txns = list_transactions(db, cfg, limit=None, today=day)
    except Exception:
        db.remove_txn(txn_id)
        raise
    txn = next((t for t in all_txns if t["id"] == txn_id), None)
    if txn is None:
        db.remove_txn(txn_id)
        raise LedgerError("写入交易流水后未能回读，已回滚")
    eff = _effective_map(db, cfg, today=day)[code]
    return {
        "transaction": txn,
        "holding": {"code": code, "shares": eff.shares, "cost": eff.cost, "in_transit": eff.in_transit},
    }


def list_transactions(db: Database, cfg: Config, limit: int | None = 30, today: str | None = None) -> list[dict]:
    """返回最近的交易流水（按日期、id 倒序），附带已实现盈亏、自动确认与在途标记。"""
    rows = db.txns(active_only=True)
    if not rows:
        return []
    day = _today_str(today)
    resolved, auto_meta = _resolve_pending_buys(db, rows, day)
    _, meta = replay(cfg.holdings, resolved)
    for rid, extra in auto_meta.items():
        entry = meta.setdefault(rid, {})
        entry.update(extra)
        if extra.get("auto_confirmed"):
            entry["pending"] = False
    resolved_by_id = {int(r["id"]): r for r in resolved}
    hmap = cfg.holding_map()
    plabels = cfg.platform_labels()
    max_items = None if limit is None else max(1, int(limit))
    out: list[dict] = []
    for row in reversed(sorted(rows, key=lambda r: (str(r["date"]), int(r["id"])))):
        if max_items is not None and len(out) >= max_items:
            break
        rid = int(row["id"])
        h = hmap.get(row["code"])
        m = meta.get(rid, {})
        eff_row = resolved_by_id.get(rid, row)
        amount_val = round(float(row["amount"] or 0.0), 2)
        rate = round(float(_row_value(row, "fee_rate", 0.0) or 0.0), 6)
        auto = bool(auto_meta.get(rid, {}).get("auto_confirmed"))
        out.append(
            {
                "id": rid,
                "date": row["date"],
                "code": row["code"],
                "name": h.name if h else row["code"],
                "platform": h.platform if h else "",
                "platform_label": plabels.get(h.platform, h.platform) if h else "",
                "kind": row["kind"],
                "kind_label": KIND_LABELS.get(row["kind"], row["kind"]),
                "amount": amount_val,
                "shares": round(float(eff_row["shares"] or 0.0), 6),
                "price": eff_row["price"],
                "fee_rate": rate,
                "fee": round(amount_val - _net_amount(amount_val, rate), 2) if row["kind"] == "buy" else 0.0,
                "note": row["note"] or "",
                "realized_pnl": m.get("realized_pnl"),
                "pending": bool(m.get("pending")),
                "auto_confirmed": auto,
                "confirm_nav": auto_meta.get(rid, {}).get("confirm_nav"),
                "confirm_nav_date": auto_meta.get(rid, {}).get("confirm_nav_date"),
                "source": _row_value(row, "source", "manual") or "manual",
                "source_ref": _row_value(row, "source_ref", None),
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
        _resolved_replay(db, cfg.holdings, remaining)
    except LedgerError as exc:
        raise LedgerError(f"无法撤销：撤销后会导致后续交易份额不足（{exc}）") from exc
    db.void_txn(int(txn_id))
    eff = _effective_map(db, cfg).get(str(target["code"]))
    return {
        "voided": {"id": int(txn_id), "code": target["code"], "kind": target["kind"], "date": target["date"]},
        "holding": {"code": target["code"], "shares": eff.shares, "cost": eff.cost, "in_transit": eff.in_transit} if eff else None,
    }