"""看板数据组装、HTML 渲染与离线静态快照（不负责 HTTP 服务与任务编排）。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from . import analytics as analytics_service
from . import dca as dca_service
from . import strategy as strategy_service
from .calc import portfolio_snapshot, rebalance_band, valuation_score, valuation_tier
from .config import Config, fund_type_info
from .db import Database
from .ledger import list_transactions
from .presenters import KNOWN_RULE_IDS, action_label, rule_name, signal_object
from .radar import EVA_LABELS, build_radar
from .status import build_data_status

# 前端单页位于仓库根目录的 frontend/，与后端代码物理分离
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
INDEX_FILE = FRONTEND_DIR / "index.html"
STYLE_FILE = FRONTEND_DIR / "styles.css"
APP_FILE = FRONTEND_DIR / "app.js"
BOOT_TOKEN = "__BOOT_DATA__"
STYLE_TOKEN = "/*__STYLE__*/"
APP_TOKEN = "/*__APP__*/"
NAV_POINTS_STATIC = 250


def build_dashboard_data(db: Database, cfg: Config, include_nav: bool = False) -> dict[str, Any]:
    snap = portfolio_snapshot(db, cfg)
    report_date = snap["date"] or datetime.now().strftime("%Y-%m-%d")
    evas = db.latest_eva_map()
    hmap = cfg.holding_map()
    low_pct = float(cfg.settings.get("valuation", {}).get("low_percentile", 0.30))

    categories = []
    for cat, c in sorted(snap["by_category"].items(), key=lambda kv: -kv[1]["value"]):
        if c["target"] is None:
            status, dev, band = "未设目标", None, None
        else:
            dev = c["deviation"]
            band = rebalance_band(c["target"])
            status = "超配" if dev > band else ("低配" if dev < -band else "均衡")
        categories.append(
            {
                "key": cat,
                "label": c["label"],
                "value": round(c["value"], 2),
                "weight": c["weight"],
                "target": c["target"],
                "deviation": dev,
                "band": band,
                "status": status,
                "pnl": round(c["pnl"], 2),
            }
        )

    positions = []
    for p in sorted(snap["positions"], key=lambda p: -p.est_value):
        h = p.holding
        fund_type, fund_type_label, fund_subtype_label = fund_type_info(h.name, h.category)
        positions.append(
            {
                "code": h.code,
                "name": h.name,
                "category": h.category,
                "label": p.label,
                "fund_type": fund_type,
                "fund_type_label": fund_type_label,
                "fund_subtype_label": fund_subtype_label,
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
    for s in db.signals(date=report_date, limit=50, rule_ids=KNOWN_RULE_IDS):
        signals.append(
            {
                "rule_id": s["rule_id"],
                "rule_name": rule_name(s["rule_id"]),
                "action": s["action"],
                "action_label": action_label(s["action"]),
                "date": s["date"],
                "fund_code": s["fund_code"],
                "object": signal_object(s["fund_code"], snap),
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
            if eva and valuation_score(eva) is not None:
                score = valuation_score(eva)
                tier = valuation_tier(cfg.rules, score)
                row["pe_pct"] = eva["pe_pct"]
                row["pb_pct"] = eva["pb_pct"]
                row["score"] = score
                row["mult"] = float(tier.get("mult", 1.0)) if tier else 1.0
                row["label"] = tier.get("label", "—") if tier else "—"
            dca.append(row)

    strategies = strategy_service.build_strategies(db, cfg, snap, today=snap["date"])
    strategy_summary = strategy_service.strategy_summary(strategies)
    dca_plans = dca_service.list_plans(db, cfg)
    data_status = build_data_status(db, cfg, snap)
    analytics = analytics_service.build_analytics(
        db, cfg, snap, strategies=strategies, status=data_status
    )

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
        "transactions": list_transactions(db, cfg, limit=30),
        "dca": dca,
        "dca_plans": dca_plans,
        "strategies": strategies,
        "strategy_summary": strategy_summary,
        "data_status": data_status,
        "analytics": analytics,
        "radar": radar_out,
        "thresholds": {
            "low": low_pct,
            "high": float(cfg.settings.get("valuation", {}).get("high_percentile", 0.70)),
            "band": 0.05,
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
    """把 boot 数据、样式与脚本内联成单个 HTML（实时页与离线快照共用）。"""
    html = INDEX_FILE.read_text(encoding="utf-8")
    if STYLE_TOKEN in html:
        css = STYLE_FILE.read_text(encoding="utf-8")
        html = html.replace(STYLE_TOKEN, css.replace("</style", "<\\/style"))
    if APP_TOKEN in html:
        js = APP_FILE.read_text(encoding="utf-8").replace("</script", "<\\/script")
        html = html.replace(APP_TOKEN, js)
    payload = json.dumps(boot, ensure_ascii=False, separators=(",", ":"))
    # 防止数据中的 </script> 提前闭合脚本块
    payload = payload.replace("</", "<\\/")
    return html.replace(BOOT_TOKEN, payload)


def write_dashboard_static(db: Database, cfg: Config) -> Path:
    """把当前快照写成单文件 reports/dashboard.html（离线可看）。"""
    strategy_service.sync_trigger_events(db, cfg)
    data = build_dashboard_data(db, cfg, include_nav=True)
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    path = cfg.reports_dir / "dashboard.html"
    path.write_text(render_dashboard(data), encoding="utf-8")
    return path