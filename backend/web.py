"""本地 Web 看板 HTTP 服务（仅传输层；数据组装在 dashboard.py，任务编排在 tasks.py）。

用法：
    python -m backend serve        # 启动看板并自动打开浏览器 http://127.0.0.1:8765/

接口：
    GET  /                 单页看板（frontend/index.html，CSS/JS 全部内联）
    GET  /api/overview     组合快照 / 信号 / 定投倍数 / 估值雷达
    GET  /api/nav?code=&days=   某只基金最近 N 个交易日净值
    POST /api/run          触发任务 {"task": "update"|"check"|"report"|"daily"}
"""
from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .config import load_config
from .dashboard import build_dashboard_data, render_dashboard
from .db import Database
from .tasks import run_task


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