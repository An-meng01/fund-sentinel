"""数据新鲜度与系统状态：给看板/日报提供可核验的“数据截止到哪一天”。

只读取数据库、配置目录与 reports/backups 元信息，不写任何文件。
状态取值：
  ok    正常
  warn  需要注意（QDII 滞后可接受、估值略旧、尚未跑过任务、备份缺失/过旧）
  stale 已明显过期或缺失（缺净值、净值超过阈值未更新）
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import ledger
from .config import Config
from .db import Database

DEFAULT_NAV_STALE_DAYS = 5
DEFAULT_EVA_STALE_DAYS = 5
DEFAULT_TASK_STALE_DAYS = 4
DEFAULT_BACKUP_STALE_DAYS = 14


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    text = str(value)[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _age_days(today: date, value: Any) -> int | None:
    d = _parse_date(value)
    return (today - d).days if d else None


def _iso_mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except OSError:
        return ""


def _latest_file(folder: Path, pattern: str) -> Path | None:
    try:
        files = [p for p in folder.glob(pattern) if p.is_file()]
    except OSError:
        return None
    if not files:
        return None
    return max(files, key=lambda p: (p.stat().st_mtime, p.name))


def _run_dict(row: Any) -> dict:
    return {
        "task": str(row["task"]),
        "run_date": str(row["run_date"]),
        "status": str(row["status"]),
        "detail": str(row["detail"] or ""),
        "created_at": str(row["created_at"] or ""),
    }


def build_data_status(
    db: Database,
    cfg: Config,
    snap: dict,
    today: str | None = None,
    nav_stale_days: int | None = None,
    eva_stale_days: int | None = None,
) -> dict[str, Any]:
    """汇总数据新鲜度、最近任务、待确认交易与备份状态。"""
    analysis_cfg = cfg.settings.get("analysis") if isinstance(cfg.settings.get("analysis"), dict) else {}
    nav_limit = int(nav_stale_days if nav_stale_days is not None else analysis_cfg.get("nav_stale_days", DEFAULT_NAV_STALE_DAYS))
    eva_limit = int(eva_stale_days if eva_stale_days is not None else analysis_cfg.get("eva_stale_days", DEFAULT_EVA_STALE_DAYS))
    task_limit = int(analysis_cfg.get("task_stale_days", DEFAULT_TASK_STALE_DAYS))
    backup_limit = int(analysis_cfg.get("backup_stale_days", DEFAULT_BACKUP_STALE_DAYS))

    today_d = _parse_date(today) or date.today()
    positions = list(snap.get("positions") or [])
    report_date = snap.get("date")
    total_value = float(snap.get("total_value") or 0.0)

    missing = sorted(str(c) for c in (snap.get("missing_nav") or []))
    stale_nav: list[dict] = []
    nav_ages: list[int] = []
    for p in positions:
        h = p.holding
        if p.unit is None:
            continue
        age = _age_days(today_d, p.nav_date)
        if age is not None:
            nav_ages.append(age)
            if age > nav_limit:
                stale_nav.append(
                    {
                        "code": h.code,
                        "name": h.name,
                        "nav_date": p.nav_date,
                        "age_days": age,
                    }
                )
    stale_nav.sort(key=lambda x: -x["age_days"])

    eva_date = snap.get("eva_date")
    eva_age = _age_days(today_d, eva_date)
    eva_stale = eva_age is None or eva_age > eva_limit

    # 最近任务：run_log 没有自增 id，用 rowid 倒序
    rows = db.conn.execute("SELECT rowid, * FROM run_log ORDER BY rowid DESC LIMIT 12").fetchall()
    last_by_task: dict[str, dict] = {}
    for row in rows:
        item = _run_dict(row)
        item["age_days"] = _age_days(today_d, item["run_date"])
        if item["task"] not in last_by_task:
            last_by_task[item["task"]] = item
    last_update = last_by_task.get("update")
    latest_run = _run_dict(rows[0]) if rows else None
    latest_run_age = _age_days(today_d, latest_run["run_date"]) if latest_run else None
    update_age = last_update.get("age_days") if last_update else None
    update_stale = last_update is None or (update_age is not None and update_age > task_limit)

    # 待确认交易（今日在途属正常，不扣分，只展示）
    pending_count = 0
    pending_amount = 0.0
    try:
        txns = ledger.list_transactions(db, cfg, limit=500)
        for t in txns:
            if t.get("pending"):
                pending_count += 1
                pending_amount += float(t.get("amount") or 0.0)
    except Exception:  # noqa: BLE001  状态栏不能因流水读取失败拖垮看板
        txns = []

    latest_report = _latest_file(cfg.reports_dir, "daily-*.md")
    latest_report_at = _iso_mtime(latest_report) if latest_report else ""
    backup_dir = cfg.root / "backups"
    backups = sorted(backup_dir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True) if backup_dir.exists() else []
    latest_backup = backups[0] if backups else None
    backup_at = _iso_mtime(latest_backup) if latest_backup else ""
    backup_age = _age_days(today_d, backup_at) if backup_at else None

    issues: list[dict] = []
    if missing:
        issues.append(
            {
                "level": "error",
                "key": "missing_nav",
                "title": "有基金缺少净值",
                "detail": f"{len(missing)} 只基金没有可用净值，市值与盈亏按成本暂估：{'、'.join(missing[:8])}{'…' if len(missing) > 8 else ''}",
            }
        )
    if stale_nav:
        issues.append(
            {
                "level": "warn",
                "key": "stale_nav",
                "title": "部分净值更新滞后",
                "detail": f"{len(stale_nav)} 只基金净值超过 {nav_limit} 天未更新（最旧 {stale_nav[0]['nav_date']}，{stale_nav[0]['age_days']} 天）。",
            }
        )
    if report_date is None and positions:
        issues.append({"level": "error", "key": "no_nav", "title": "暂无净值数据", "detail": "尚未抓取净值，无法计算市值。"})
    if eva_date is None:
        issues.append({"level": "warn", "key": "no_eva", "title": "暂无指数估值快照", "detail": "估值定投倍数与雷达需要先执行一次抓净值。"})
    elif eva_stale:
        issues.append(
            {
                "level": "warn",
                "key": "stale_eva",
                "title": "指数估值快照偏旧",
                "detail": f"估值日期 {eva_date}，距今 {eva_age} 天（阈值 {eva_limit} 天）。",
            }
        )
    if positions and update_stale:
        detail = (
            f"最近一次抓取在 {last_update['run_date']}（{update_age} 天前，状态 {last_update['status']}）。"
            if last_update
            else "尚未执行过抓取任务（update）。"
        )
        issues.append({"level": "warn", "key": "stale_update", "title": "行情更新不及时", "detail": detail})
    if positions and total_value > 0 and not latest_backup:
        issues.append({"level": "info", "key": "no_backup", "title": "尚未创建备份", "detail": "建议在分析页下载一次备份，或在命令行运行 python -m backend backup。"})
    elif backup_age is not None and backup_age > backup_limit:
        issues.append({"level": "info", "key": "old_backup", "title": "备份较旧", "detail": f"最近备份在 {backup_at[:10]}，距今 {backup_age} 天。"})

    # 总体状态：缺净值/无净值 → stale；其余提醒 → warn
    if not positions or total_value <= 0:
        overall = "empty"
    elif missing or report_date is None:
        overall = "stale"
    elif stale_nav or eva_stale or update_stale:
        overall = "warn"
    else:
        overall = "ok"

    # 给顶部状态条用的紧凑条目
    nav_ok = len(positions) - len(missing) - len(stale_nav)
    items = [
        {
            "key": "nav",
            "label": "净值",
            "value": report_date or "—",
            "status": "stale" if (missing or report_date is None) else ("warn" if stale_nav else "ok"),
            "detail": f"{max(0, nav_ok)}/{len(positions)} 只新鲜" + (f"，净值日期 {report_date}" if report_date else ""),
        },
        {
            "key": "eva",
            "label": "估值",
            "value": eva_date or "—",
            "status": "warn" if eva_stale else "ok",
            "detail": f"距今 {eva_age} 天" if eva_age is not None else "暂无估值",
        },
        {
            "key": "update",
            "label": "最近更新",
            "value": (latest_run["created_at"][5:16] if latest_run and latest_run.get("created_at") else "—"),
            "status": "warn" if update_stale else "ok",
            "detail": (
                f"{latest_run['task']} · {latest_run['status']} · {latest_run['run_date']}"
                if latest_run
                else "尚未运行任务"
            ),
        },
        {
            "key": "pending",
            "label": "待确认",
            "value": f"{pending_count} 笔",
            "status": "ok",
            "detail": f"在途金额 {pending_amount:,.2f} 元" if pending_count else "没有在途买入",
        },
        {
            "key": "backup",
            "label": "备份",
            "value": backup_at[5:16] if backup_at else "暂无",
            "status": "ok" if (backup_at and (backup_age is None or backup_age <= backup_limit)) else "warn",
            "detail": f"最近备份 {backup_at}" if backup_at else "尚未创建备份",
        },
    ]

    return {
        "overall": overall,
        "as_of": today_d.isoformat(),
        "report_date": report_date,
        "nav": {
            "date": report_date,
            "age_days": max(nav_ages) if nav_ages else None,
            "total": len(positions),
            "fresh": max(0, len(positions) - len(missing) - len(stale_nav)),
            "missing": missing,
            "stale": stale_nav,
            "stale_limit_days": nav_limit,
        },
        "eva": {
            "date": eva_date,
            "age_days": eva_age,
            "stale": eva_stale,
            "limit_days": eva_limit,
        },
        "tasks": {
            "latest": latest_run,
            "latest_age_days": latest_run_age,
            "last_update": last_update,
            "last_update_age_days": update_age,
            "last_check": last_by_task.get("check"),
            "last_daily": last_by_task.get("daily"),
            "last_dca": last_by_task.get("dca"),
        },
        "pending": {"count": pending_count, "amount": round(pending_amount, 2)},
        "reports": {
            "latest_daily": latest_report.name if latest_report else None,
            "latest_daily_at": latest_report_at,
        },
        "backup": {
            "latest": latest_backup.name if latest_backup else None,
            "created_at": backup_at,
            "age_days": backup_age,
            "count": len(backups),
            "limit_days": backup_limit,
        },
        "items": items,
        "issues": issues,
    }