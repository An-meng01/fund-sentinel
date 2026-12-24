"""本地 Web 看板：内置 HTTP 服务 + 单页前端（无第三方依赖）。

用法：
    python -m backend serve        # 启动看板并自动打开浏览器 http://127.0.0.1:8765/
    python -m backend dashboard    # 只生成静态快照 reports/dashboard.html（双击可看，无操作按钮）

接口：
    GET  /                 单页看板（HTML，CSS/JS 全部内联）
    GET  /api/overview     组合快照 / 信号 / 定投倍数 / 估值雷达
    GET  /api/nav?code=&days=   某只基金最近 N 个交易日净值
    POST /api/run          触发任务 {"task": "update"|"check"|"report"|"daily"}
"""
from __future__ import annotations

import json
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .calc import portfolio_snapshot, valuation_tier
from .config import Config, load_config
from .db import Database
from .radar import EVA_LABELS, build_radar
from .report import ACTION_LABELS, RULE_NAMES

# 前端单页位于仓库根目录的 frontend/，与后端代码物理分离
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
INDEX_FILE = FRONTEND_DIR / "index.html"
BOOT_TOKEN = "__BOOT_DATA__"
NAV_POINTS_STATIC = 250

_TASK_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# 数据组装
# --------------------------------------------------------------------------- #
def _action_label(action: str) -> str:
    if action.startswith("dca_"):
        return f"定投 {action[4:]}"
    if action.startswith("take_profit_t"):
        return f"分批止盈 · 第{action[-1]}档"
    return ACTION_LABELS.get(action, action)


def _signal_object(fund_code: str, snap: dict) -> str:
    if fund_code.startswith("cat:"):
        cat = fund_code[4:]
        return f"{snap['by_category'].get(cat, {}).get('label', cat)}（大类）"
    for p in snap["positions"]:
        if p.holding.code == fund_code:
            return f"{p.holding.name}（{fund_code}）"
    return fund_code


def build_dashboard_data(db: Database, cfg: Config, include_nav: bool = False) -> dict[str, Any]:
    snap = portfolio_snapshot(db, cfg)
    report_date = snap["date"] or datetime.now().strftime("%Y-%m-%d")
    evas = db.latest_eva_map()
    hmap = cfg.holding_map()
    band = 0.05
    rb = cfg.rule("rebalance")
    if rb:
        band = float(rb.get("band", 0.05))
    low_pct = float(cfg.settings.get("valuation", {}).get("low_percentile", 0.30))

    categories = []
    for cat, c in sorted(snap["by_category"].items(), key=lambda kv: -kv[1]["value"]):
        if c["target"] is None:
            status, dev = "未设目标", None
        else:
            dev = c["deviation"]
            status = "超配" if dev > band else ("低配" if dev < -band else "均衡")
        categories.append(
            {
                "key": cat,
                "label": c["label"],
                "value": round(c["value"], 2),
                "weight": c["weight"],
                "target": c["target"],
                "deviation": dev,
                "status": status,
                "pnl": round(c["pnl"], 2),
            }
        )

    positions = []
    for p in sorted(snap["positions"], key=lambda p: -p.est_value):
        h = p.holding
        positions.append(
            {
                "code": h.code,
                "name": h.name,
                "category": h.category,
                "label": p.label,
                "shares": h.shares,
                "cost": h.cost,
                "unit": p.unit,
                "nav_date": p.nav_date,
                "daily_pct": p.daily_pct,
                "market_value": p.market_value,
                "pnl": p.pnl,
                "ret": p.ret,
                "weight": p.weight,
                "platform": p.platform,
                "platform_label": p.platform_label,
                "in_transit": p.in_transit,
                "tracked_index": h.tracked_index,
                "index_proxy": h.index_proxy,
            }
        )

    signals = []
    for s in db.signals(date=report_date, limit=50):
        signals.append(
            {
                "rule_id": s["rule_id"],
                "rule_name": RULE_NAMES.get(s["rule_id"], s["rule_id"]),
                "action": s["action"],
                "action_label": _action_label(s["action"]),
                "date": s["date"],
                "fund_code": s["fund_code"],
                "object": _signal_object(s["fund_code"], snap),
                "message": s["message"],
            }
        )

    dca = []
    dca_rule = cfg.rule("valuation_dca")
    if dca_rule:
        for b in dca_rule.get("bindings") or []:
            idx, fund = b.get("index"), str(b.get("fund", ""))
            h = hmap.get(fund)
            eva = evas.get(idx)
            row = {
                "index": idx,
                "index_name": eva["name"] if eva else idx,
                "fund_code": fund,
                "fund_name": h.name if h else fund,
                "proxy": bool(h and h.index_proxy),
                "pe_pct": eva["pe_pct"] if eva else None,
                "eva_type": eva["eva_type"] if eva else "",
                "mult": None,
                "label": "暂无估值",
            }
            if eva and eva["pe_pct"] is not None:
                tier = valuation_tier(cfg.rules, eva["pe_pct"])
                row["mult"] = float(tier.get("mult", 1.0)) if tier else 1.0
                row["label"] = tier.get("label", "—") if tier else "—"
            dca.append(row)

    radar = build_radar(db, cfg, top_n=500)
    radar_out = [
        {
            "index_code": it["index_code"],
            "name": it["name"],
            "pe": it["pe"],
            "pb": it["pb"],
            "pe_pct": it["pe_pct"],
            "pb_pct": it["pb_pct"],
            "dividend_yield": it["dividend_yield"],
            "eva_type": it["eva_type"],
            "eva_label": EVA_LABELS.get(it["eva_type"], it["eva_type"] or "—"),
            "is_tracked": it["is_tracked"],
        }
        for it in radar
    ]

    data: dict[str, Any] = {
        "live": False,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dates": {"nav": snap["date"], "eva": snap["eva_date"], "report": report_date},
        "missing_nav": snap["missing_nav"],
        "total": {
            "value": snap["total_value"],
            "cost": snap["total_cost"],
            "pnl": snap["total_pnl"],
            "ret": snap["total_ret"],
            "count": len(snap["positions"]),
            "signal_count": len(signals),
            "in_transit": snap.get("total_in_transit", 0.0),
        },
        "platforms": [
            {"key": k, "label": v["label"], "value": v["value"], "cost": v["cost"], "pnl": v["pnl"], "count": v["count"]}
            for k, v in sorted(snap.get("by_platform", {}).items(), key=lambda kv: -kv[1]["value"])
        ],
        "categories": categories,
        "positions": positions,
        "signals": signals,
        "dca": dca,
        "radar": radar_out,
        "thresholds": {
            "low": low_pct,
            "high": float(cfg.settings.get("valuation", {}).get("high_percentile", 0.70)),
            "band": band,
        },
        "disclaimer": cfg.settings.get("report", {}).get("disclaimer", ""),
    }

    if include_nav:
        nav_series: dict[str, list[dict]] = {}
        for h in cfg.holdings:
            rows = db.nav_history(h.code, limit=NAV_POINTS_STATIC)
            nav_series[h.code] = [
                {"d": r["date"], "u": r["unit"], "p": r["daily_pct"]} for r in rows if r["unit"] is not None
            ]
        data["nav_series"] = nav_series
    return data


# --------------------------------------------------------------------------- #
# HTML 渲染
# --------------------------------------------------------------------------- #
def render_dashboard(boot: dict) -> str:
    html = INDEX_FILE.read_text(encoding="utf-8")
    payload = json.dumps(boot, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return html.replace(BOOT_TOKEN, payload)


def write_dashboard_static(db: Database, cfg: Config) -> Path:
    """把当前快照写成单文件 reports/dashboard.html（离线可看）。"""
    data = build_dashboard_data(db, cfg, include_nav=True)
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    path = cfg.reports_dir / "dashboard.html"
    path.write_text(render_dashboard(data), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# 任务执行（供 POST /api/run 调用）
# --------------------------------------------------------------------------- #
def run_task(task: str, root: Path | str | None = None) -> dict:
    if task not in ("update", "check", "report", "daily"):
        return {"ok": False, "message": f"未知任务：{task}"}
    with _TASK_LOCK:
        cfg = load_config(root=root)
        with Database(cfg.db_path) as db:
            if task == "update":
                from .cli import cmd_update

                t0 = time.time()
                u = cmd_update(db, cfg)
                write_dashboard_static(db, cfg)
                msg = (
                    f"净值成功 {len(u['ok_funds'])} 只、失败 {len(u['fail_funds'])} 只；"
                    f"指数估值 {u['eva_count']} 个（耗时 {time.time() - t0:.1f} 秒）"
                )
                return {"ok": True, "message": msg}
            if task == "check":
                from .cli import cmd_check

                today, created = cmd_check(db, cfg)
                new = [s for s in created if s["created"]]
                write_dashboard_static(db, cfg)
                return {"ok": True, "message": f"{today} 触发 {len(new)} 条新信号"}
            if task == "report":
                from .cli import cmd_report

                path = cmd_report(db, cfg)
                write_dashboard_static(db, cfg)
                return {"ok": True, "message": f"报告与看板快照已生成：{path.name}"}
            # daily：完整流水线
            from .cli import cmd_check, cmd_report, cmd_update
            from .notify import push as do_push

            u = cmd_update(db, cfg)
            today, created = cmd_check(db, cfg)
            new = [s for s in created if s["created"]]
            path = cmd_report(db, cfg)
            write_dashboard_static(db, cfg)
            pstatus, _detail = do_push(db, cfg, today)
            db.log_run("daily", datetime.now().strftime("%Y-%m-%d"), "ok", f"web-triggered signals={len(new)} push={pstatus}")
            return {
                "ok": True,
                "message": f"更新完成：净值 {len(u['ok_funds'])}/{len(u['ok_funds']) + len(u['fail_funds'])} 只，"
                f"估值 {u['eva_count']} 个，新信号 {len(new)} 条，{path.name}",
            }


# --------------------------------------------------------------------------- #
# HTTP 服务
# --------------------------------------------------------------------------- #
def make_handler(root: Path | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "FundSentinel"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # 安静一点，出错才打印
            if args and str(args[0]).startswith(("4", "5")):
                print(f"[web] {self.address_string()} {fmt % args}")

        # ---- helpers ----
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        # ---- GET ----
        def do_GET(self):
            url = urlparse(self.path)
            path = url.path
            if path in ("/", "/index.html"):
                try:
                    html = render_dashboard({"live": True})
                except OSError as exc:
                    self._json({"ok": False, "message": f"前端文件缺失：{exc}"}, 500)
                    return
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path == "/api/overview":
                try:
                    cfg = load_config(root=root)
                    with Database(cfg.db_path) as db:
                        data = build_dashboard_data(db, cfg, include_nav=False)
                    data["live"] = True
                    self._json({"ok": True, "data": data})
                except Exception as exc:  # noqa: BLE001
                    self._json({"ok": False, "message": str(exc)}, 500)
                return
            if path == "/api/nav":
                qs = parse_qs(url.query)
                code = (qs.get("code") or [""])[0]
                try:
                    days = int((qs.get("days") or ["250"])[0])
                except ValueError:
                    days = 250
                days = max(20, min(days, 4000))
                try:
                    cfg = load_config(root=root)
                    if code not in cfg.holding_map():
                        self._json({"ok": False, "message": "未找到该基金"}, 404)
                        return
                    with Database(cfg.db_path) as db:
                        rows = db.nav_history(code, limit=days)
                    series = [{"d": r["date"], "u": r["unit"], "p": r["daily_pct"]} for r in rows if r["unit"] is not None]
                    self._json({"ok": True, "code": code, "series": series})
                except Exception as exc:  # noqa: BLE001
                    self._json({"ok": False, "message": str(exc)}, 500)
                return
            self._json({"ok": False, "message": "not found"}, 404)

        # ---- POST ----
        def do_POST(self):
            url = urlparse(self.path)
            if url.path != "/api/run":
                self._json({"ok": False, "message": "not found"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                payload = json.loads(raw.decode("utf-8") or "{}")
                task = str(payload.get("task") or "")
            except (ValueError, UnicodeDecodeError) as exc:
                self._json({"ok": False, "message": f"请求格式错误：{exc}"}, 400)
                return
            try:
                result = run_task(task, root)
                self._json(result, 200 if result.get("ok") else 400)
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "message": f"任务执行失败：{exc}"}, 500)

    return Handler


def serve(root: Path | str | None = None, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    root_path = Path(root) if root else None
    httpd = ThreadingHTTPServer((host, port), make_handler(root_path))
    url = f"http://{host}:{port}/"
    print(f"基金哨兵看板已启动：{url}")
    print("按 Ctrl+C 停止服务。")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n看板服务已停止。")
    finally:
        httpd.server_close()