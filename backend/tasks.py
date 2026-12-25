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

from . import dca, ledger, strategy
from .calc import portfolio_snapshot
from .config import Config, load_config
from .dashboard import write_dashboard_static
from .db import Database
from .fetch import fetch_index_eva, fetch_nav_history
from .notify import push as do_push
from .report import write_report
from .rules import run_rules

TASKS = ("update", "check", "report", "dca", "daily")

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
    trigger_events = strategy.sync_trigger_events(db, cfg)
    db.log_run(
        "update", run_date, status,
        f"nav_ok={len(ok_funds)} nav_fail={len(fail_funds)} eva={eva_count} eva_err={eva_err} trigger_events={trigger_events['inserted']}",
    )
    return {
        "ok_funds": ok_funds,
        "fail_funds": fail_funds,
        "nav_rows": nav_rows_total,
        "eva_count": eva_count,
        "eva_err": eva_err,
        "trigger_events": trigger_events,
    }


def run_check(db: Database, cfg: Config, date: str | None = None, supersede: bool = False) -> dict:
    """跑规则引擎；返回 {"date", "created", "new"}。supersede=True 先把该日旧建议标记失效。"""
    snap = portfolio_snapshot(db, cfg)
    today = date or snap["date"] or datetime.now().strftime("%Y-%m-%d")
    if supersede:
        db.supersede_signals(today)
    created = run_rules(db, cfg, today)
    new = [s for s in created if s["created"]]
    trigger_events = strategy.sync_trigger_events(db, cfg)
    db.log_run(
        "check", datetime.now().strftime("%Y-%m-%d"), "ok",
        f"date={today} fired={len(new)} scanned={len(created)} trigger_events={trigger_events['inserted']}",
    )
    return {"date": today, "created": created, "new": new, "trigger_events": trigger_events}


def run_report(db: Database, cfg: Config, date: str | None = None) -> Path:
    strategy.sync_trigger_events(db, cfg)
    return write_report(db, cfg, date=date)


def run_dca(db: Database, cfg: Config, today: str | None = None) -> dict:
    """执行到期定投计划：写入在途买入流水；返回 {"date", "created", "amount", "message"}。"""
    result = dca.apply_due_plans(db, cfg, today=today)
    today = result["date"]
    db.log_run("dca", datetime.now().strftime("%Y-%m-%d"), "ok", f"date={today} created={len(result['created'])} amount={result['amount']:.2f}")
    return result


def run_daily(db: Database, cfg: Config) -> dict:
    """完整每日流水线：update → dca → check → report → 静态看板 → push。"""
    log = logging.getLogger("daily")
    log.info("===== daily 开始 =====")
    u = run_update(db, cfg)
    log.info("update 完成：净值成功 %d 只，失败 %d 只，估值 %d 个指数", len(u["ok_funds"]), len(u["fail_funds"]), u["eva_count"])
    dc = run_dca(db, cfg)
    log.info("dca 完成（%s）：写入 %d 笔，共 %.2f 元", dc["date"], len(dc["created"]), dc["amount"])
    c = run_check(db, cfg)
    u_events = u.get("trigger_events") or c.get("trigger_events") or {}
    log.info("check 完成（%s）：触发 %d 条新信号 / 扫描 %d 条；策略触发记录新增 %d 条", c["date"], len(c["new"]), len(c["created"]), int(u_events.get("inserted") or 0))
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
        f"dca={len(dc['created'])} dca_amount={dc['amount']:.2f} signals={len(c['new'])} trigger_events={int(u_events.get('inserted') or 0)} report={path.name} push={pstatus}",
    )
    log.info("===== daily 结束 =====")
    return {
        "update": u,
        "dca": dc,
        "check": c,
        "trigger_events": u_events,
        "report": path,
        "dashboard": dpath,
        "push": {"status": pstatus, "detail": pdetail},
    }


def _refresh_after_ledger(db: Database, cfg: Config) -> dict:
    """交易流水变化后：旧信号标记失效 → 重算规则信号 → 刷新日报与静态看板（不联网抓净值）。"""
    snap = portfolio_snapshot(db, cfg)
    c = run_check(db, cfg, date=snap.get("date"), supersede=True)
    path = run_report(db, cfg)
    dpath = write_dashboard_static(db, cfg)
    return {"new_signals": len(c["new"]), "signal_date": c["date"], "report": path.name, "dashboard": dpath.name}


def _txn_message(txn: dict, refresh: dict) -> str:
    kind = txn["kind"]
    head = f"{txn['date']} {txn['name']}（{txn['code']}）{txn['kind_label']}："
    if kind == "buy":
        if txn.get("auto_confirmed"):
            body = (
                f"实付 {txn['amount']:,.2f} 元，按 {txn['confirm_nav_date']} 净值 "
                f"{float(txn['confirm_nav']):.4f} 自动确认 {txn['shares']:,.4f} 份"
            )
        elif txn["shares"] > 0:
            body = f"实付 {txn['amount']:,.2f} 元，确认 {txn['shares']:,.4f} 份"
        else:
            body = f"实付 {txn['amount']:,.2f} 元，记入在途待确认"
    elif kind == "sell":
        body = f"卖出 {txn['shares']:,.4f} 份"
        if txn["amount"] > 0:
            body += f"，到手 {txn['amount']:,.2f} 元"
        if txn.get("realized_pnl") is not None:
            body += f"，已实现盈亏 {txn['realized_pnl']:+,.2f} 元"
    elif kind == "confirm":
        body = f"确认在途 {txn['amount']:,.2f} 元，增加 {txn['shares']:,.4f} 份"
    elif kind == "dividend":
        body = f"现金分红 {txn['amount']:,.2f} 元（冲减持仓成本）"
    else:  # reinvest
        body = f"再投 {txn['shares']:,.4f} 份" + (f"（分红金额 {txn['amount']:,.2f} 元）" if txn["amount"] > 0 else "")
    return f"{head}{body}；新信号 {refresh['new_signals']} 条，日报与看板已刷新"


def apply_transaction(payload: dict, root: Path | str | None = None) -> dict:
    """Web/CLI 共用：写入交易流水并自动刷新规则、日报与静态看板。"""
    with _TASK_LOCK:
        cfg = load_config(root=root)
        with Database(cfg.db_path) as db:
            result = ledger.add_transaction(db, cfg, payload)
            refresh = _refresh_after_ledger(db, cfg)
            return {
                "ok": True,
                "message": _txn_message(result["transaction"], refresh),
                "transaction": result["transaction"],
                "holding": result["holding"],
                "refresh": refresh,
            }


def void_transaction(txn_id: int, root: Path | str | None = None) -> dict:
    """Web/CLI 共用：撤销交易流水并自动刷新规则、日报与静态看板。"""
    with _TASK_LOCK:
        cfg = load_config(root=root)
        with Database(cfg.db_path) as db:
            result = ledger.void_transaction(db, cfg, txn_id)
            refresh = _refresh_after_ledger(db, cfg)
            v = result["voided"]
            msg = f"已撤销操作 #{v['id']}（{v['date']} {v['code']} {ledger.KIND_LABELS.get(v['kind'], v['kind'])}）；新信号 {refresh['new_signals']} 条，日报与看板已刷新"
            return {"ok": True, "message": msg, "voided": v, "holding": result["holding"], "refresh": refresh}


def _refresh_after_plan(db: Database, cfg: Config) -> dict:
    """定投计划/锚点变化后刷新报告与静态看板（不联网）。"""
    path = run_report(db, cfg)
    dpath = write_dashboard_static(db, cfg)
    return {"report": path.name, "dashboard": dpath.name}


def apply_dca_plan(payload: dict, root: Path | str | None = None) -> dict:
    with _TASK_LOCK:
        cfg = load_config(root=root)
        with Database(cfg.db_path) as db:
            result = dca.create_plan(db, cfg, payload)
            refresh = _refresh_after_plan(db, cfg)
            p = result["plan"]
            return {
                "ok": True,
                "message": f"已登记定投计划 #{p['id']}：{p['name']}（{p['code']}）{p['amount']:,.2f} 元 · {p['schedule_label']}，首次自动执行 {p['active_from']}（登记当天不补写）",
                "plan": p,
                "refresh": refresh,
            }


def update_dca_plan(plan_id: int, payload: dict, root: Path | str | None = None) -> dict:
    with _TASK_LOCK:
        cfg = load_config(root=root)
        with Database(cfg.db_path) as db:
            result = dca.update_plan(db, cfg, plan_id, payload)
            refresh = _refresh_after_plan(db, cfg)
            p = result["plan"]
            state_txt = "启用" if p["enabled"] else "暂停"
            return {
                "ok": True,
                "message": f"定投计划 #{p['id']} 已更新（{state_txt}）：{p['name']}（{p['code']}）{p['amount']:,.2f} 元 · {p['schedule_label']}",
                "plan": p,
                "refresh": refresh,
            }


def disable_dca_plan(plan_id: int, root: Path | str | None = None) -> dict:
    with _TASK_LOCK:
        cfg = load_config(root=root)
        with Database(cfg.db_path) as db:
            result = dca.disable_plan(db, cfg, plan_id)
            refresh = _refresh_after_plan(db, cfg)
            p = result["plan"]
            return {
                "ok": True,
                "message": f"已停用定投计划 #{p['id']}：{p['name']}（{p['code']}）；历史流水保留，之后不再自动扣款",
                "plan": p,
                "refresh": refresh,
            }


def reset_grid_anchor(code: str, root: Path | str | None = None) -> dict:
    with _TASK_LOCK:
        cfg = load_config(root=root)
        h = cfg.holding_map().get(str(code))
        if h is None:
            raise strategy.StrategyError(f"未找到持仓基金：{code}")
        with Database(cfg.db_path) as db:
            r = strategy.reset_grid_anchor(db, cfg, h)
            c = run_check(db, cfg)
            path = run_report(db, cfg)
            dpath = write_dashboard_static(db, cfg)
            return {
                "ok": True,
                "message": f"「{h.name}」（{h.code}）网格锚点已由 {r['old_anchor']:.4f} 重设为 {r['new_anchor']:.4f}（{r['date']}），步长 {r['step']:.1%}；历史记录已保留",
                "anchor": r,
                "refresh": {"new_signals": len(c["new"]), "signal_date": c["date"], "report": path.name, "dashboard": dpath.name},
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
                ev_n = int((u.get("trigger_events") or {}).get("inserted") or 0)
                msg = (
                    f"净值成功 {len(u['ok_funds'])} 只、失败 {len(u['fail_funds'])} 只；"
                    f"指数估值 {u['eva_count']} 个（耗时 {time.time() - t0:.1f} 秒）；"
                    f"策略触发记录新增 {ev_n} 条"
                )
                return {"ok": True, "message": msg}
            if task == "check":
                c = run_check(db, cfg)
                write_dashboard_static(db, cfg)
                ev_n = int((c.get("trigger_events") or {}).get("inserted") or 0)
                return {"ok": True, "message": f"{c['date']} 触发 {len(c['new'])} 条新信号；策略触发记录新增 {ev_n} 条"}
            if task == "report":
                path = run_report(db, cfg)
                write_dashboard_static(db, cfg)
                return {"ok": True, "message": f"报告与看板快照已生成：{path.name}"}
            if task == "dca":
                dc = run_dca(db, cfg)
                run_check(db, cfg)
                run_report(db, cfg)
                write_dashboard_static(db, cfg)
                return {"ok": True, "message": dc["message"]}
            r = run_daily(db, cfg)
            u, dc, c, path = r["update"], r["dca"], r["check"], r["report"]
            ev_n = int((r.get("trigger_events") or {}).get("inserted") or 0)
            msg = (
                f"更新完成：净值 {len(u['ok_funds'])}/{len(u['ok_funds']) + len(u['fail_funds'])} 只，"
                f"定投 {dc['message']}，估值 {u['eva_count']} 个，新信号 {len(c['new'])} 条，"
                f"策略触发记录新增 {ev_n} 条，{path.name}"
            )
            return {"ok": True, "message": msg}