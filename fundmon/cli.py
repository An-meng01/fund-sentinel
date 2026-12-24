"""命令行入口：python -m fundmon <command>。

命令：
  update   拉取持仓基金净值 + 蛋卷指数估值快照
  report   生成 reports/daily-YYYY-MM-DD.md（默认用最新净值日期，--date 可指定并重新生成）
  check    跑规则引擎，把触发结果写入 signal 表
  radar    打印全市场指数 PE 分位从低到高的低位雷达（--low 只看低估，--top N）
  push     推送到飞书（需在 config/settings.yaml 中启用并填 webhook）
  daily    update → check → report → push（每日定时任务用这个）
  serve    启动本地 Web 看板（默认 http://127.0.0.1:8765/ 并自动打开浏览器）
  dashboard 生成离线静态看板 reports/dashboard.html（双击可看）
  status   查看数据库与配置概况
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime

from . import __version__
from .calc import portfolio_snapshot
from .config import load_config
from .db import Database
from .fetch import fetch_index_eva, fetch_nav_history
from .notify import push as do_push
from .radar import build_radar, radar_table
from .report import build_report, write_report
from .rules import run_rules


def _setup_logging(cfg) -> None:
    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(cfg.log_dir / "fundmon.log", encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


# --------------------------------------------------------------------------- #
def cmd_update(db: Database, cfg) -> dict:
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
            logging.getLogger("update").info("净值 %s %s：%d 条，最新 %s", h.code, name or h.name, len(rows), rows[-1][0] if rows else "-")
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


def cmd_check(db: Database, cfg, date: str | None = None) -> tuple[str, list[dict]]:
    snap = portfolio_snapshot(db, cfg)
    today = date or snap["date"] or datetime.now().strftime("%Y-%m-%d")
    created = run_rules(db, cfg, today)
    new = [s for s in created if s["created"]]
    db.log_run("check", datetime.now().strftime("%Y-%m-%d"), "ok", f"date={today} fired={len(new)} scanned={len(created)}")
    return today, created


def cmd_report(db: Database, cfg, date: str | None = None):
    path = write_report(db, cfg, date=date)
    return path


def cmd_radar(db: Database, cfg, top: int | None = None, low: bool = False) -> str:
    low_pct = float(cfg.settings["valuation"]["low_percentile"]) if low else None
    items = build_radar(db, cfg, top_n=(top or 20) if low else (top or int(cfg.settings["radar"].get("top_n", 12))), max_percentile=low_pct)
    return radar_table(items)


def cmd_status(db: Database, cfg) -> str:
    snap = portfolio_snapshot(db, cfg)
    evas = db.latest_eva_map()
    nav_count = db.conn.execute("SELECT COUNT(*) FROM nav").fetchone()[0]
    fund_count = db.conn.execute("SELECT COUNT(DISTINCT code) FROM nav").fetchone()[0]
    sig_count = db.conn.execute("SELECT COUNT(*) FROM signal").fetchone()[0]
    lines = [
        f"fundmon v{__version__} · 项目目录 {cfg.root}",
        f"数据库：{cfg.db_path}（{db.path.stat().st_size / 1024:.1f} KB）" if db.path.exists() else "数据库：未创建",
        f"持仓基金：{len(cfg.holdings)} 只；已入库净值 {fund_count} 只 / {nav_count} 条；最新净值日期 {snap['date'] or '—'}",
        f"指数估值快照：{len(evas)} 个指数；最新日期 {snap['eva_date'] or '—'}",
        f"累计信号：{sig_count} 条；最近信号日期 {', '.join(db.signal_dates()[:3]) or '—'}",
        f"总市值（按最新净值）：{snap['total_value']:,.2f} 元；成本 {snap['total_cost']:,.2f} 元；浮盈亏 {snap['total_pnl']:+,.2f} 元",
        f"推送：enabled={cfg.settings['notify'].get('enabled')} webhook={'已填' if cfg.settings['notify'].get('webhook') else '未填'}",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
def cmd_daily(db: Database, cfg) -> int:
    log = logging.getLogger("daily")
    log.info("===== daily 开始 =====")
    u = cmd_update(db, cfg)
    log.info("update 完成：净值成功 %d 只，失败 %d 只，估值 %d 个指数", len(u["ok_funds"]), len(u["fail_funds"]), u["eva_count"])
    today, created = cmd_check(db, cfg)
    new = [s for s in created if s["created"]]
    log.info("check 完成（%s）：触发 %d 条新信号 / 扫描 %d 条", today, len(new), len(created))
    for s in new:
        log.info("  [%s] %s %s", s["rule_id"], s["fund_code"], s["action"])
    path = cmd_report(db, cfg)
    log.info("report 已生成：%s", path)
    try:
        from .web import write_dashboard_static

        dpath = write_dashboard_static(db, cfg)
        log.info("dashboard 静态快照已生成：%s", dpath)
    except Exception as exc:  # noqa: BLE001
        log.warning("dashboard 快照生成失败：%s", exc)
    status, detail = do_push(db, cfg, today)
    log.info("push：%s（%s）", status, detail)
    db.log_run("daily", datetime.now().strftime("%Y-%m-%d"), "ok" if not u["fail_funds"] else "partial", f"signals={len(new)} report={path.name} push={status}")
    log.info("===== daily 结束 =====")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m fundmon", description="基金哨兵 Fund Sentinel：本地基金估值监控与买卖提示")
    p.add_argument("--root", default=None, help="项目根目录（默认 fundmon 包所在目录）")
    p.add_argument("--version", action="version", version=f"fundmon {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("update", help="拉取净值与指数估值")
    sp = sub.add_parser("report", help="生成每日 Markdown 报告")
    sp.add_argument("--date", default=None, help="指定报告日期 YYYY-MM-DD（默认最新净值日期）")
    sp = sub.add_parser("check", help="运行规则引擎")
    sp.add_argument("--date", default=None, help="覆盖信号日期（默认最新净值日期）")
    sp = sub.add_parser("radar", help="打印低位指数雷达")
    sp.add_argument("--top", type=int, default=None, help="显示条数")
    sp.add_argument("--low", action="store_true", help="只显示低于低估阈值的指数（最多 20 条）")
    pe = sub.add_parser("push", help="推送到飞书")
    pe.add_argument("--date", default=None)
    sp = sub.add_parser("serve", help="启动本地 Web 看板（自动打开浏览器）")
    sp.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机可访问）")
    sp.add_argument("--port", type=int, default=8765, help="端口（默认 8765）")
    sp.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    sub.add_parser("dashboard", help="只生成离线静态看板 reports/dashboard.html")
    sub.add_parser("daily", help="update → check → report → push")
    sub.add_parser("status", help="查看数据库与配置概况")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(root=args.root)
    _setup_logging(cfg)
    with Database(cfg.db_path) as db:
        cmd = args.cmd
        if cmd == "update":
            u = cmd_update(db, cfg)
            print(f"净值：成功 {len(u['ok_funds'])} 只，失败 {len(u['fail_funds'])} 只，写入/更新 {u['nav_rows']} 条；估值快照：{u['eva_count']} 个指数" + (f"（失败：{u['eva_err']}）" if u["eva_err"] else ""))
            for code, err in u["fail_funds"]:
                print(f"  ✗ {code}: {err}")
            return 0 if u["ok_funds"] or u["eva_count"] else 1
        if cmd == "check":
            today, created = cmd_check(db, cfg, date=args.date)
            new = [s for s in created if s["created"]]
            print(f"规则检查完成（信号日期 {today}）：新信号 {len(new)} 条（扫描触发 {len(created)} 条）")
            for s in new:
                print(f"  · [{s['rule_id']}] {s['fund_code']} {s['action']}\n    {s['message']}")
            return 0
        if cmd == "report":
            path = cmd_report(db, cfg, date=args.date)
            print(f"报告已生成：{path}")
            return 0
        if cmd == "radar":
            print(cmd_radar(db, cfg, top=args.top, low=args.low))
            return 0
        if cmd == "push":
            status, detail = do_push(db, cfg, date=args.date)
            print(f"推送结果：{status}（{detail}）")
            return 0 if status in ("sent", "skipped") else 1
        if cmd == "daily":
            return cmd_daily(db, cfg)
        if cmd == "serve":
            from .web import serve

            try:
                serve(root=args.root, host=args.host, port=args.port, open_browser=not args.no_open)
            except OSError as exc:
                print(f"看板启动失败：{exc}（端口 {args.port} 可能被占用，可用 --port 8766 换一个端口）")
                return 1
            return 0
        if cmd == "dashboard":
            from .web import write_dashboard_static

            path = write_dashboard_static(db, cfg)
            print(f"静态看板已生成：{path}")
            return 0
        if cmd == "status":
            print(cmd_status(db, cfg))
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())