"""命令行入口：python -m backend <command>。

命令：
  update   拉取持仓基金净值 + 蛋卷指数估值快照
  report   生成 reports/daily-YYYY-MM-DD.md（默认用最新净值日期，--date 可指定并重新生成）
  check    跑规则引擎，把触发结果写入 signal 表
  radar    打印全市场指数 PE 分位从低到高的低位雷达（--low 只看低估，--top N）
  dca      执行到期定投计划（写入在途买入流水；daily 会自动先执行）
  push     推送到飞书（需在 config/settings.yaml 中启用并填 webhook）
  daily    update → dca → check → report → push（每日定时任务用这个）
  serve    启动本地 Web 看板（默认 http://127.0.0.1:8765/ 并自动打开浏览器）
  dashboard 生成离线静态看板 reports/dashboard.html（双击可看）
  backup   备份数据库与本地配置到 backups/fund-sentinel-*.zip
  restore  校验并恢复备份（会覆盖本地数据库/配置，需 --yes）
  status   查看数据库与配置概况
  dossier  生成单只/全部基金的策略研究证据包 reports/dossiers/*.md（--stdout 直接打印）
  lint     静态检查 strategy.yaml：规则族/证据/失效条件/重复触发/同质化等

本模块只负责参数解析、日志初始化和控制台输出；任务流水线在 tasks.py，
看板数据/渲染在 dashboard.py，HTTP 服务在 web.py。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime

from . import __version__
from .calc import portfolio_snapshot
from .config import load_config
from .db import Database
from .notify import push as do_push
from .radar import build_radar, radar_table
from .tasks import run_check, run_daily, run_dca, run_report, run_update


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
        f"定投计划：{len(db.dca_plans(enabled_only=True))} 个启用中 / 共 {len(db.dca_plans())} 个",
        f"总市值（按最新净值）：{snap['total_value']:,.2f} 元；成本 {snap['total_cost']:,.2f} 元；浮盈亏 {snap['total_pnl']:+,.2f} 元",
        f"推送：enabled={cfg.settings['notify'].get('enabled')} webhook={'已填' if cfg.settings['notify'].get('webhook') else '未填'}",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m backend", description="基金哨兵 Fund Sentinel：本地基金估值监控与买卖提示")
    p.add_argument("--root", default=None, help="项目根目录（默认仓库根目录）")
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
    pe = sub.add_parser("dca", help="执行到期定投计划（写入在途）")
    pe.add_argument("--date", default=None, help="覆盖执行日期 YYYY-MM-DD（默认今天）")
    pe = sub.add_parser("push", help="推送到飞书")
    pe.add_argument("--date", default=None)
    sp = sub.add_parser("serve", help="启动本地 Web 看板（自动打开浏览器）")
    sp.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机可访问）")
    sp.add_argument("--port", type=int, default=8765, help="端口（默认 8765）")
    sp.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    sub.add_parser("dashboard", help="只生成离线静态看板 reports/dashboard.html")
    sp = sub.add_parser("backup", help="备份数据库与本地配置（zip，带 manifest 校验）")
    sp.add_argument("--out", default=None, help="输出路径（默认 backups/fund-sentinel-时间戳.zip）")
    sp = sub.add_parser("restore", help="校验并恢复备份（覆盖当前数据库/配置）")
    sp.add_argument("archive", help="备份 zip 路径")
    sp.add_argument("--yes", action="store_true", help="确认覆盖当前数据库与配置（恢复前仍会自动创建 pre-restore 备份）")
    sub.add_parser("daily", help="update → dca → check → report → push")
    sub.add_parser("status", help="查看数据库与配置概况")
    sp = sub.add_parser("dossier", help="生成单只基金策略研究证据包（Markdown）")
    sp.add_argument("code", nargs="?", default=None, help="基金代码（配合 --all 可省略）")
    sp.add_argument("--all", action="store_true", help="为全部持仓生成证据包")
    sp.add_argument("--out", default=None, help="输出目录（默认 reports/dossiers）")
    sp.add_argument("--stdout", action="store_true", help="直接打印 Markdown，不写文件")
    sp = sub.add_parser("lint", help="静态检查 strategy.yaml（规则族/证据/失效条件/重复/同质化）")
    sp.add_argument("--json", action="store_true", help="以 JSON 输出")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(root=args.root)
    _setup_logging(cfg)
    if args.cmd == "serve":
        from .web import serve

        try:
            serve(root=args.root, host=args.host, port=args.port, open_browser=not args.no_open)
        except OSError as exc:
            print(f"看板启动失败：{exc}（端口 {args.port} 可能被占用，可用 --port 8766 换一个端口）")
            return 1
        return 0
    if args.cmd == "backup":
        from . import backup as backup_service

        try:
            res = backup_service.create_backup(cfg, output=args.out)
        except backup_service.BackupError as exc:
            print(f"备份失败：{exc}")
            return 1
        stats = res["manifest"]["stats"]
        print(f"备份已创建：{res['path']}（{res['size'] / 1024:.1f} KB；净值 {stats.get('nav', 0)} 条 / 流水 {stats.get('txn', 0)} 条 / 定投计划 {stats.get('dca_plan', 0)} 个）")
        print("提示：备份包含个人持仓与策略配置，请勿提交或公开分享。")
        return 0
    if args.cmd == "restore":
        from . import backup as backup_service

        if not args.yes:
            print("恢复会覆盖当前数据库与配置。确认请追加 --yes（恢复前仍会自动创建 pre-restore 备份）。")
            return 2
        try:
            res = backup_service.restore_backup(args.archive, cfg)
        except backup_service.BackupError as exc:
            print(f"恢复失败：{exc}")
            return 1
        print(f"恢复完成：{res['archive']} → {', '.join(res['restored'])}")
        if res.get("pre_backup"):
            print(f"恢复前状态已自动备份：{res['pre_backup']}")
        print("请重新运行看板或刷新页面；若备份来自旧版本，数据库会在下次启动时自动迁移。")
        return 0
    with Database(cfg.db_path) as db:
        cmd = args.cmd
        if cmd == "update":
            u = run_update(db, cfg)
            print(f"净值：成功 {len(u['ok_funds'])} 只，失败 {len(u['fail_funds'])} 只，写入/更新 {u['nav_rows']} 条；估值快照：{u['eva_count']} 个指数" + (f"（失败：{u['eva_err']}）" if u["eva_err"] else "") + f"；策略触发记录新增 {u['trigger_events']['inserted']} 条")
            for code, err in u["fail_funds"]:
                print(f"  ✗ {code}: {err}")
            return 0 if u["ok_funds"] or u["eva_count"] else 1
        if cmd == "check":
            r = run_check(db, cfg, date=args.date)
            print(f"规则检查完成（信号日期 {r['date']}）：新信号 {len(r['new'])} 条（扫描触发 {len(r['created'])} 条）；策略触发记录新增 {r['trigger_events']['inserted']} 条")
            for s in r["new"]:
                print(f"  · [{s['rule_id']}] {s['fund_code']} {s['action']}\n    {s['message']}")
            return 0
        if cmd == "report":
            path = run_report(db, cfg, date=args.date)
            print(f"报告已生成：{path}")
            return 0
        if cmd == "radar":
            print(cmd_radar(db, cfg, top=args.top, low=args.low))
            return 0
        if cmd == "dca":
            r = run_dca(db, cfg, today=args.date)
            print(r["message"])
            for x in r["created"]:
                print(f"  · {x['date']} {x['name']}（{x['code']}）{x['amount']:,.2f} 元 → 在途流水 #{x['txn_id']}")
            return 0
        if cmd == "push":
            status, detail = do_push(db, cfg, date=args.date)
            print(f"推送结果：{status}（{detail}）")
            return 0 if status in ("sent", "skipped") else 1
        if cmd == "daily":
            run_daily(db, cfg)
            return 0
        if cmd == "dashboard":
            from .dashboard import write_dashboard_static

            path = write_dashboard_static(db, cfg)
            print(f"静态看板已生成：{path}")
            return 0
        if cmd == "status":
            print(cmd_status(db, cfg))
            return 0
        if cmd == "dossier":
            from .dossier import DossierError, build_dossier, render_dossier_markdown, write_dossier

            codes = [h.code for h in cfg.holdings] if args.all else ([args.code] if args.code else [])
            if not codes:
                print("用法：python -m backend dossier <基金代码>，或 python -m backend dossier --all [--out 目录] [--stdout]")
                return 2
            failed = 0
            for code in codes:
                try:
                    if args.stdout:
                        print(render_dossier_markdown(build_dossier(db, cfg, code)))
                    else:
                        path = write_dossier(db, cfg, code, out_dir=args.out)
                        print(f"证据包已生成：{path}")
                except DossierError as exc:
                    failed += 1
                    print(f"跳过 {code}：{exc}")
            return 0 if failed < len(codes) else 1
        if cmd == "lint":
            from .lint import format_lint, lint_strategies, lint_summary

            items = lint_strategies(cfg, db=db)
            if args.json:
                print(json.dumps({"summary": lint_summary(items), "items": items}, ensure_ascii=False, indent=2))
            else:
                print(format_lint(items))
            return 1 if lint_summary(items)["error"] > 0 else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())