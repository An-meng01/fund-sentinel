"""定投计划：登记每日/每周/每月自动定投，并按交易日自动写入交易账本。

设计口径：
- 计划只存于本地数据库（dca_plan），不写 config/funds.yaml；
- 到期执行时通过 ledger.add_transaction 写入一笔 share=0 的 buy 流水（计入在途与成本），
  待平台确认份额后，再用「在途确认」转为份额；
- 每个 (plan_id, date) 在 dca_exec 中唯一，重复运行/停服补跑不会重复扣款；
- 交易日判定优先使用数据库里已沉淀的 nav 日期（所有持仓都无净值时才退化为周一至周五）；
- 暂停后重新启用会把 active_from 设为当天，不会补写暂停期间的定投；
- 删除计划 = 停用（保留历史执行与流水，保证可追溯）。
"""
from __future__ import annotations

import math
from datetime import date as _date
from datetime import datetime, timedelta
from typing import Any

from . import ledger
from .config import Config
from .db import Database

FREQUENCIES = ("daily", "weekly", "monthly")
FREQUENCY_LABELS = {"daily": "每交易日", "weekly": "每周", "monthly": "每月"}
WEEKDAY_LABELS = {0: "周一", 1: "周二", 2: "周三", 3: "周四", 4: "周五", 5: "周六", 6: "周日"}
_DATE_FMT = "%Y-%m-%d"


class DcaError(ValueError):
    """定投计划校验/执行错误（HTTP 400）。"""


def _today_str() -> str:
    return datetime.now().strftime(_DATE_FMT)


def _next_day(date_str: str) -> str:
    return (datetime.strptime(date_str, _DATE_FMT).date() + timedelta(days=1)).strftime(_DATE_FMT)


def _parse_date(value: Any, label: str, allow_empty: bool = False) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if allow_empty:
            return None
        raise DcaError(f"{label}不能为空")
    if not isinstance(value, str):
        raise DcaError(f"{label}格式应为 YYYY-MM-DD")
    text = value.strip()
    try:
        dt = datetime.strptime(text, _DATE_FMT)
    except ValueError as exc:
        raise DcaError(f"{label}格式应为 YYYY-MM-DD") from exc
    if dt.strftime(_DATE_FMT) != text:
        raise DcaError(f"{label}格式应为 YYYY-MM-DD")
    return text


def _parse_amount(value: Any) -> float:
    if value is None or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
        raise DcaError("定投金额不能为空")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise DcaError("定投金额必须是数字") from exc
    if not math.isfinite(num):
        raise DcaError("定投金额必须是有限数字")
    if num <= 0:
        raise DcaError("定投金额必须大于 0")
    if num > 1_000_000:
        raise DcaError("定投金额过大（单次上限 1,000,000 元）")
    return round(num, 2)


def _parse_schedule(payload: dict, current: dict | None = None) -> dict:
    base = dict(current or {})
    frequency = str(payload.get("frequency", base.get("frequency", "daily")) or "daily").strip()
    if frequency not in FREQUENCIES:
        raise DcaError(f"未知定投频率：{frequency}")
    weekdays_only = bool(payload.get("weekdays_only", base.get("weekdays_only", True)))
    day_of_week = payload.get("day_of_week", base.get("day_of_week"))
    day_of_month = payload.get("day_of_month", base.get("day_of_month"))
    if frequency == "weekly":
        try:
            day_of_week = int(day_of_week)
        except (TypeError, ValueError) as exc:
            raise DcaError("每周定投需要选择星期（0=周一 … 6=周日）") from exc
        if not 0 <= day_of_week <= 6:
            raise DcaError("星期必须在 0~6 之间")
        if weekdays_only and day_of_week >= 5:
            raise DcaError("已勾选仅交易日执行，不能选择周六/周日")
        day_of_month = None
    elif frequency == "monthly":
        try:
            day_of_month = int(day_of_month)
        except (TypeError, ValueError) as exc:
            raise DcaError("每月定投需要选择日期（1~28）") from exc
        if not 1 <= day_of_month <= 28:
            raise DcaError("每月定投日期必须在 1~28 之间")
        day_of_week = None
    else:
        day_of_week = None
        day_of_month = None
    return {
        "frequency": frequency,
        "day_of_week": day_of_week,
        "day_of_month": day_of_month,
        "weekdays_only": weekdays_only,
    }


def schedule_label(plan: Any) -> str:
    freq = str(plan["frequency"])
    if freq == "weekly":
        return f"每周{WEEKDAY_LABELS.get(int(plan['day_of_week'] or 0), '')}"
    if freq == "monthly":
        return f"每月 {int(plan['day_of_month'] or 1)} 日"
    return "每个交易日" if plan["weekdays_only"] else "每日"


def _validate_unique_enabled(db: Database, code: str, exclude_id: int | None = None) -> None:
    for p in db.dca_plans(enabled_only=True):
        if str(p["code"]) == code and int(p["id"]) != int(exclude_id or 0):
            raise DcaError(f"该基金已有启用中的定投计划（#{p['id']}），请先暂停或删除后再新建")


def _validate_note(note: Any) -> str:
    if note is None:
        return ""
    if not isinstance(note, str):
        raise DcaError("备注必须是文本")
    note = note.strip()
    if len(note) > 200:
        raise DcaError("备注不能超过 200 个字符")
    return note


def create_plan(db: Database, cfg: Config, payload: dict, today: str | None = None) -> dict:
    """新建定投计划；默认从今天开始，今天之后（含今天）的到期交易日会自动执行。"""
    if not isinstance(payload, dict):
        raise DcaError("请求体必须是 JSON 对象")
    today = today or _today_str()
    code = str(payload.get("code") or "").strip()
    if code not in cfg.holding_map():
        raise DcaError(f"未找到持仓基金：{code or '（空）'}")
    amount = _parse_amount(payload.get("amount"))
    schedule = _parse_schedule(payload)
    weekdays_only = schedule["weekdays_only"]
    start_date = _parse_date(payload.get("start_date"), "开始日期") if payload.get("start_date") else today
    if start_date < today:
        raise DcaError("开始日期不能早于今天（历史定投请用「今日操作」手工补记，避免一次性倒扣历史流水）")
    end_date = _parse_date(payload.get("end_date"), "结束日期", allow_empty=True)
    if end_date and end_date < start_date:
        raise DcaError("结束日期不能早于开始日期")
    note = _validate_note(payload.get("note"))
    _validate_unique_enabled(db, code)
    # 登记当天不自动补写：即使今天正好是交易日，今天也可能已在平台手工买入。
    # 首次自动执行从“开始日期”和“明天”中较晚的一天开始，避免重复记账。
    active_from = max(start_date, _next_day(today))
    plan_id = db.insert_dca_plan(
        code=code,
        amount=amount,
        frequency=schedule["frequency"],
        day_of_week=schedule["day_of_week"],
        day_of_month=schedule["day_of_month"],
        weekdays_only=weekdays_only,
        start_date=start_date,
        active_from=active_from,
        end_date=end_date,
        note=note,
    )
    return {"plan": plan_detail(db, cfg, plan_id)}


def update_plan(db: Database, cfg: Config, plan_id: int, payload: dict, today: str | None = None) -> dict:
    """修改/暂停/恢复定投计划。开始日期不可改；恢复时从当天重新起算，不补暂停期。"""
    if not isinstance(payload, dict):
        raise DcaError("请求体必须是 JSON 对象")
    row = db.get_dca_plan(plan_id)
    if row is None:
        raise DcaError("未找到该定投计划")
    today = today or _today_str()
    current = dict(row)
    fields: dict[str, Any] = {}
    if "amount" in payload:
        fields["amount"] = _parse_amount(payload.get("amount"))
    if any(k in payload for k in ("frequency", "day_of_week", "day_of_month", "weekdays_only")):
        merged = {**current, **payload}
        schedule = _parse_schedule(merged, current)
        fields.update(schedule)
    if "end_date" in payload:
        end_date = _parse_date(payload.get("end_date"), "结束日期", allow_empty=True)
        if end_date and end_date < str(current["start_date"]):
            raise DcaError("结束日期不能早于开始日期")
        fields["end_date"] = end_date
    if "note" in payload:
        fields["note"] = _validate_note(payload.get("note"))
    if "enabled" in payload:
        enabled = bool(payload.get("enabled"))
        if enabled and not int(current["enabled"]):
            _validate_unique_enabled(db, str(current["code"]), exclude_id=plan_id)
            fields["active_from"] = _next_day(today)
        fields["enabled"] = enabled
    if not fields:
        raise DcaError("没有可更新的字段")
    db.update_dca_plan(plan_id, fields)
    return {"plan": plan_detail(db, cfg, plan_id)}


def disable_plan(db: Database, cfg: Config, plan_id: int) -> dict:
    row = db.get_dca_plan(plan_id)
    if row is None:
        raise DcaError("未找到该定投计划")
    if not int(row["enabled"]):
        raise DcaError("该定投计划已经停用")
    db.update_dca_plan(plan_id, {"enabled": False})
    return {"plan": plan_detail(db, cfg, plan_id)}


def plan_detail(db: Database, cfg: Config, plan_id: int) -> dict:
    row = db.get_dca_plan(plan_id)
    if row is None:
        raise DcaError("未找到该定投计划")
    hmap = cfg.holding_map()
    plabel = cfg.platform_labels()
    h = hmap.get(str(row["code"]))
    execs = db.dca_execs(plan_id)
    active = [e for e in execs if not e["txn_voided"]]
    return {
        "id": int(row["id"]),
        "code": row["code"],
        "name": h.name if h else row["code"],
        "platform": h.platform if h else "",
        "platform_label": plabel.get(h.platform, h.platform) if h else "",
        "amount": round(float(row["amount"]), 2),
        "frequency": row["frequency"],
        "frequency_label": FREQUENCY_LABELS.get(row["frequency"], row["frequency"]),
        "day_of_week": row["day_of_week"],
        "day_of_month": row["day_of_month"],
        "schedule_label": schedule_label(row),
        "weekdays_only": bool(row["weekdays_only"]),
        "start_date": row["start_date"],
        "active_from": row["active_from"],
        "end_date": row["end_date"],
        "enabled": bool(row["enabled"]),
        "note": row["note"] or "",
        "exec_count": len(active),
        "invested_amount": round(sum(float(e["amount"]) for e in active), 2),
        "last_exec_date": active[-1]["date"] if active else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_plans(db: Database, cfg: Config, enabled_only: bool = False) -> list[dict]:
    return [plan_detail(db, cfg, int(r["id"])) for r in db.dca_plans(enabled_only=enabled_only)]


def active_daily_amounts(db: Database) -> dict[str, dict]:
    """各基金启用中计划的日投合计（仅每日计划直接相加；周/月计划按频率折算展示）。"""
    out: dict[str, dict] = {}
    for r in db.dca_plans(enabled_only=True):
        code = str(r["code"])
        item = out.setdefault(code, {"daily_amount": 0.0, "monthly_amount": 0.0, "plan_count": 0})
        amount = float(r["amount"])
        item["plan_count"] += 1
        if r["frequency"] == "daily":
            item["daily_amount"] += amount
            item["monthly_amount"] += amount * 21.0
        elif r["frequency"] == "weekly":
            item["monthly_amount"] += amount * 4.33
        else:
            item["monthly_amount"] += amount
    for item in out.values():
        item["daily_amount"] = round(item["daily_amount"], 2)
        item["monthly_amount"] = round(item["monthly_amount"], 2)
    return out


def _scheduled_on(plan: Any, d: _date) -> bool:
    freq = str(plan["frequency"])
    weekdays_only = bool(plan["weekdays_only"])
    if weekdays_only and d.weekday() >= 5:
        return False
    if freq == "daily":
        return True
    if freq == "weekly":
        return d.weekday() == int(plan["day_of_week"] if plan["day_of_week"] is not None else 0)
    if freq == "monthly":
        return d.day == int(plan["day_of_month"] or 1)
    return False


def _iter_dates(start: str, end: str):
    cur = datetime.strptime(start, _DATE_FMT).date()
    last = datetime.strptime(end, _DATE_FMT).date()
    while cur <= last:
        yield cur
        cur += timedelta(days=1)


def apply_due_plans(db: Database, cfg: Config, today: str | None = None) -> dict:
    """把所有启用中的到期定投计划写入交易流水（在途），返回执行摘要。

    幂等：dca_exec(plan_id, date) 唯一；若用户撤销了自动生成的流水，也不会再次补写。
    """
    today = today or _today_str()
    plans = db.dca_plans(enabled_only=True)
    if not plans:
        return {"date": today, "created": [], "amount": 0.0, "message": "没有启用中的定投计划"}
    hmap = cfg.holding_map()
    has_nav = db.has_any_nav()
    created: list[dict] = []
    for plan in plans:
        code = str(plan["code"])
        if code not in hmap:
            continue
        start = max(str(plan["start_date"]), str(plan["active_from"]))
        end = min(today, str(plan["end_date"])) if plan["end_date"] else today
        if start > end:
            continue
        done = db.dca_exec_dates(int(plan["id"]))
        # 交易日历：若库里有任何净值，则只有当天的净值日期才是交易日；
        # 全部持仓都无净值时（新库/测试），退化为周一至周五。
        trading_dates = db.nav_dates_between(start, end) if has_nav else set()
        for d in _iter_dates(start, end):
            ds = d.strftime(_DATE_FMT)
            if ds in done or not _scheduled_on(plan, d):
                continue
            if has_nav and ds not in trading_dates:
                continue
            amount = round(float(plan["amount"]), 2)
            note = f"定投计划#{int(plan['id'])} · {schedule_label(plan)}"
            ref = f"dca:{int(plan['id'])}:{ds}"
            existing = db.txn_by_source_ref("dca", ref)
            if existing is not None:
                # 历史版本若在两步提交间中断，这里只补执行记录，不再写第二笔流水。
                with db.transaction():
                    db.insert_dca_exec(int(plan["id"]), ds, int(existing["id"]), amount)
                done.add(ds)
                continue
            with db.transaction():
                result = ledger.add_transaction(
                    db,
                    cfg,
                    {"code": code, "kind": "buy", "date": ds, "amount": amount, "note": note},
                    today=today,
                    source="dca",
                    source_ref=ref,
                )
                txn_id = int(result["transaction"]["id"])
                if not db.insert_dca_exec(int(plan["id"]), ds, txn_id, amount):
                    raise RuntimeError(f"定投执行记录冲突：计划 #{int(plan['id'])} {ds}")
            done.add(ds)
            created.append(
                {
                    "plan_id": int(plan["id"]),
                    "code": code,
                    "name": hmap[code].name,
                    "date": ds,
                    "amount": amount,
                    "txn_id": txn_id,
                }
            )
    total = round(sum(x["amount"] for x in created), 2)
    if created:
        msg = f"定投自动写入 {len(created)} 笔，共 {total:,.2f} 元（计入在途，待确认份额）"
    else:
        msg = f"{today} 没有到期的定投计划"
    return {"date": today, "created": created, "amount": total, "message": msg}