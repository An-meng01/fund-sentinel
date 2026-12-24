"""后台任务编排：CLI、Web API 与定时任务共用的唯一流水线实现。

本模块只负责"按什么顺序调用哪些步骤"并返回结构化结果；
具体展示（命令行文本、HTTP message）由 cli.py / web.py 各自负责。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from .calc import portfolio_snapshot
from .config import Config, load_config
from .dashboard import write_dashboard_static
from .db import Database
from .fetch import fetch_index_eva, fetch_nav_history
from .notify import push as do_push
from .report import write_report
from .rules import run_rules

TASKS = ("update", "check", "report", "daily")

_TASK_LOCK = threading.Lock()


def run_update(db: Database, cfg: Config) -> dict:
    """抓取全部持仓净值与指数估值快照，写入数据库并记 run_log。"""
    fcfg = cfg.settings["fetch"]
    ua = fcfg["user_agent"]
    timeout = float(fcfg.get("timeout_sec", 15))
    retry = int(fcfg.get("retry", 2))
    sleep = float(fcfg.get("sleep_sec", 0.6))
    ok_funds, fail_funds = [], []
    nav_rows_total = 0
    for i, h in enumerate(cfg.holdings):
        try:
            name, rows = fetch_nav_history(h.code, ua, timeout=timeout, retry=retry)
            nav_rows_total += db.upsert_nav([(h.code, d, unit, acc, pct) for d, unit, acc, pct in rows])
            ok_funds.append(h.code)
            logging.getLogger("update").info(
                "净值 %s %s：%d 条，最新 %s", h.code, name or h.name, len(rows), rows[-1][0] if rows else "-"
            )
        except Exception as exc:  # noqa: BLE001
            fail_funds.append((h.code, str(exc)))
            logging.getLogger("update").warning("净值 %s 抓取失败：%s", h.code, exc)
        if i < len(cfg.holdings) - 1:
            time.sleep(sleep)
    eva_count, eva_err = 0, None
    try:
        evas = fetch_index_eva(ua, timeout=timeout, retry=retry)
        eva_count = db.upsert_index_eva(evas)
        logging.getLogger("update").info("指数估值快照：%d 个指数（日期 %s）", eva_count, evas[0]["date"] if evas else "-")
    except Exception as exc:  # noqa: BLE001
        eva_err = str(exc)
        logging.getLogger("update").warning("指数估值抓取失败：%s", exc)
    run_date = datetime.now().strftime("%Y-%m-%d")
    status = "ok" if not fail_funds else ("partial" if ok_funds else "failed")
    db.log_run("update", run_date, status, f"nav_ok={len(ok_funds)} nav_fail={len(fail_funds)} eva={eva_count} eva_err={eva_err}")
    return {"ok_funds": ok_funds, "fail_funds": fail_funds, "nav_rows": nav_rows_total, "eva_count": eva_count, "eva_err": eva_err}


def run_check(db: Database, cfg: Config, date: str | None = None) -> dict:
    """跑规则引擎；返回 {"date", "created", "new"}。"""
    snap = portfolio_snapshot(db, cfg)
    today = date or snap["date"] or datetime.now().strftime("%Y-%m-%d")
    created = run_rules(db, cfg, today)
    new = [s for s in created if s["created"]]
    db.log_run("check", datetime.now().strftime("%Y-%m-%d"), "ok", f"date={today} fired={len(new)} scanned={len(created)}")
    return {"date": today, "created": created, "new": new}


def run_report(db: Database, cfg: Config, date: str | None = None) -> Path:
    return write_report(db, cfg, date=date)


def run_daily(db: Database, cfg: Config) -> dict:
    """完整每日流水线：update → check → report → 静态看板 → push。"""
    log = logging.getLogger("daily")
    log.info("===== daily 开始 =====")
    u = run_update(db, cfg)
    log.info("update 完成：净值成功 %d 只，失败 %d 只，估值 %d 个指数", len(u["ok_funds"]), len(u["fail_funds"]), u["eva_count"])
    c = run_check(db, cfg)
    log.info("check 完成（%s）：触发 %d 条新信号 / 扫描 %d 条", c["date"], len(c["new"]), len(c["created"]))
    for s in c["new"]:
        log.info("  [%s] %s %s", s["rule_id"], s["fund_code"], s["action"])
    path = run_report(db, cfg)
    log.info("report 已生成：%s", path)
    dpath: Path | None = None
    try:
        dpath = write_dashboard_static(db, cfg)
        log.info("dashboard 静态快照已生成：%s", dpath)
    except Exception as exc:  # noqa: BLE001
        log.warning("dashboard 快照生成失败：%s", exc)
    pstatus, pdetail = do_push(db, cfg, c["date"])
    log.info("push：%s（%s）", pstatus, pdetail)
    status = "ok" if not u["fail_funds"] else "partial"
    db.log_run(
        "daily",
        datetime.now().strftime("%Y-%m-%d"),
        status,
        f"signals={len(c['new'])} report={path.name} push={pstatus}",
    )
    log.info("===== daily 结束 =====")
    return {
        "update": u,
        "check": c,
        "report": path,
        "dashboard": dpath,
        "push": {"status": pstatus, "detail": pdetail},
    }


def run_task(task: str, root: Path | str | None = None) -> dict:
    """供 Web API 调用的任务入口：加锁后执行与 CLI 相同的任务函数。"""
    if task not in TASKS:
        return {"ok": False, "message": f"未知任务：{task}"}
    with _TASK_LOCK:
        cfg = load_config(root=root)
        with Database(cfg.db_path) as db:
            if task == "update":
                t0 = time.time()
                u = run_update(db, cfg)
                write_dashboard_static(db, cfg)
                msg = (
                    f"净值成功 {len(u['ok_funds'])} 只、失败 {len(u['fail_funds'])} 只；"
                    f"指数估值 {u['eva_count']} 个（耗时 {time.time() - t0:.1f} 秒）"
                )
                return {"ok": True, "message": msg}
            if task == "check":
                c = run_check(db, cfg)
                write_dashboard_static(db, cfg)
                return {"ok": True, "message": f"{c['date']} 触发 {len(c['new'])} 条新信号"}
            if task == "report":
                path = run_report(db, cfg)
                write_dashboard_static(db, cfg)
                return {"ok": True, "message": f"报告与看板快照已生成：{path.name}"}
            r = run_daily(db, cfg)
            u, c, path = r["update"], r["check"], r["report"]
            msg = (
                f"更新完成：净值 {len(u['ok_funds'])}/{len(u['ok_funds']) + len(u['fail_funds'])} 只，"
                f"估值 {u['eva_count']} 个，新信号 {len(c['new'])} 条，{path.name}"
            )
            return {"ok": True, "message": msg}