"""基金哨兵核心逻辑测试（离线，不访问网络）。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.calc import drawdown_from_high, valuation_multiplier  # noqa: E402
from backend.config import load_config  # noqa: E402
from backend.db import Database  # noqa: E402
from backend.fetch.danjuan import _norm_date, _to_pct  # noqa: E402
from backend.fetch.eastmoney import parse_pingzhong  # noqa: E402
from backend.radar import build_radar  # noqa: E402
from backend.report import build_report  # noqa: E402
from backend.rules import run_rules  # noqa: E402


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8")


_OPEN_DBS: list[Database] = []


def close_dbs() -> None:
    while _OPEN_DBS:
        _OPEN_DBS.pop().close()


def make_env(tmp: Path, holdings: list[dict], rules: list[dict], targets: dict | None = None) -> Database:
    """在临时目录搭一个最小可运行环境。"""
    import yaml

    _write(
        tmp / "config" / "settings.yaml",
        f"""
        paths:
          funds: config/funds.yaml
          rules: config/rules.yaml
          database: data/test.db
          reports: reports
        valuation: {{low_percentile: 0.30, high_percentile: 0.70}}
        fetch: {{timeout_sec: 5, retry: 0, sleep_sec: 0, user_agent: "test"}}
        radar: {{top_n: 5, exclude_types: []}}
        report: {{top_signal: 10, disclaimer: "测试免责声明"}}
        notify: {{enabled: false, webhook: ""}}
        """,
    )
    funds = {
        "category_labels": {"bond": "债券", "a_core": "A股宽基", "a_satellite": "A股卫星", "overseas": "海外QDII", "gold": "黄金"},
        "category_targets": targets or {"bond": 0.40, "a_core": 0.20, "a_satellite": 0.08, "overseas": 0.22, "gold": 0.10},
        "holdings": holdings,
    }
    (tmp / "config" / "funds.yaml").write_text(yaml.safe_dump(funds, allow_unicode=True), encoding="utf-8")
    (tmp / "config" / "rules.yaml").write_text(yaml.safe_dump({"rules": rules}, allow_unicode=True), encoding="utf-8")
    cfg = load_config(root=tmp)
    db = Database(cfg.db_path)
    _OPEN_DBS.append(db)
    return db


def default_dca_rule(bindings: list[dict], tiers: list[dict] | None = None) -> dict:
    return {
        "id": "valuation_dca",
        "enabled": True,
        "cooldown_days": 5,
        "tiers": tiers
        or [
            {"below": 0.30, "mult": 1.5, "label": "low"},
            {"below": 0.70, "mult": 1.0, "label": "mid"},
            {"below": 1.01, "mult": 0.5, "label": "high"},
        ],
        "bindings": bindings,
    }


class TestFetchParsing(unittest.TestCase):
    def test_parse_pingzhong(self):
        text = (
            'var fS_name = "测试基金";'
            'var Data_netWorthTrend = [{"x":1797955200000,"y":1.5,"equityReturn":2.0},'
            '{"x":1797868800000,"y":1.47,"equityReturn":-1.5},{"x":1797782400000,"y":1.4924,"equityReturn":0}];'
            "var Data_ACWorthTrend = [[1797955200000,2.0],[1797868800000,1.9]];"
        )
        name, rows = parse_pingzhong(text)
        self.assertEqual(name, "测试基金")
        self.assertEqual(len(rows), 3)
        # 日期按东八区换算，equityReturn 的百分数量纲转成小数
        self.assertEqual(rows[0], ("2026-12-23", 1.5, 2.0, 0.02))
        self.assertEqual(rows[0][0], "2026-12-23")
        self.assertAlmostEqual(rows[1][3], -0.015)
        self.assertEqual(rows[2][3], 0.0)
        self.assertIsNone(rows[2][2])  # ACC 表没有这一天的数据

    def test_parse_pingzhong_invalid(self):
        from backend.fetch.eastmoney import FetchError

        with self.assertRaises(FetchError):
            parse_pingzhong("var nothing = 1;")

    def test_danjuan_helpers(self):
        self.assertEqual(_norm_date("12-23", "2026-12-24"), "2026-12-23")
        self.assertEqual(_norm_date("2025-01-02", "2026-12-24"), "2025-01-02")
        self.assertEqual(_norm_date("1-5", "2026-12-24"), "2026-01-05")
        self.assertEqual(_norm_date("garbage", "2026-12-24"), "2026-12-24")
        self.assertAlmostEqual(_to_pct(3.4), 0.034)
        self.assertAlmostEqual(_to_pct(0.4), 0.4)
        self.assertIsNone(_to_pct("--"))


class TestCalc(unittest.TestCase):
    def test_drawdown_from_high(self):
        rows = [{"unit": 1.0}, {"unit": 2.0}, {"unit": 1.5}, {"unit": 1.0}]
        dd, high, latest = drawdown_from_high(rows, 3)
        self.assertEqual(high, 2.0)
        self.assertEqual(latest, 1.0)
        self.assertAlmostEqual(dd, -0.5)
        # 只回看最近 2 条：高点是 1.5
        dd2, high2, _ = drawdown_from_high(rows, 2)
        self.assertEqual(high2, 1.5)
        self.assertAlmostEqual(dd2, 1.0 / 1.5 - 1)

    def test_valuation_multiplier(self):
        rules = [default_dca_rule([], None)]
        self.assertEqual(valuation_multiplier(rules, 0.10), 1.5)
        self.assertEqual(valuation_multiplier(rules, 0.50), 1.0)
        self.assertEqual(valuation_multiplier(rules, 0.85), 0.5)
        self.assertIsNone(valuation_multiplier(rules, None))


class TestRules(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def _nav(self, db: Database, code: str, series: list[tuple[str, float]]):
        db.upsert_nav([(code, d, u, u, None) for d, u in series])

    def _eva(self, db: Database, code: str, pct: float, day: str = "2026-12-23", name: str = "测试指数"):
        db.upsert_index_eva(
            [{"index_code": code, "date": day, "name": name, "pe": 10.0, "pb": 1.0, "pe_pct": pct, "pb_pct": 0.2, "dividend_yield": 0.02, "eva_type": "low", "source": "test"}]
        )

    def test_valuation_dca_fires_only_when_mult_ne_1_and_respects_cooldown(self):
        holdings = [{"code": "000001", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100, "tracked_index": "SH000300"}]
        db = make_env(self.tmp, holdings, [default_dca_rule([{"index": "SH000300", "fund": "000001"}])])
        self._nav(db, "000001", [("2026-12-22", 1.0), ("2026-12-23", 1.0)])
        self._eva(db, "SH000300", 0.20)
        sig = run_rules(db, load_config(self.tmp), "2026-12-23")
        self.assertEqual([s["action"] for s in sig], ["dca_1.5x"])
        # 冷却期内不重复触发
        again = run_rules(db, load_config(self.tmp), "2026-12-24")
        self.assertEqual(again, [])
        # 估值回到 1.0x 不打扰
        self._eva(db, "SH000300", 0.55, day="2026-12-25")
        sig3 = run_rules(db, load_config(self.tmp), "2026-12-25")
        self.assertEqual(sig3, [])

    def test_take_profit_state_machine(self):
        holdings = [{"code": "000002", "name": "卫星C", "category": "a_satellite", "shares": 100, "cost": 100}]
        rule = {
            "id": "take_profit",
            "enabled": True,
            "cooldown_days": 0,
            "categories": ["a_satellite"],
            "tiers": [{"gain": 0.50, "sell_ratio": 0.5, "label": "高"}, {"gain": 0.30, "sell_ratio": 0.5, "label": "低"}],
            "reset_below": 0.15,
            "min_market_value": 0,
        }
        db = make_env(self.tmp, holdings, [rule], targets={"a_satellite": 1.0})
        cfg = load_config(self.tmp)

        self._nav(db, "000002", [("2026-12-23", 1.31)])  # +31% → 触发第一档
        s1 = [s for s in run_rules(db, cfg, "2026-12-23") if s["rule_id"] == "take_profit"]
        self.assertEqual([s["action"] for s in s1], ["take_profit_t1"])

        self._nav(db, "000002", [("2026-12-24", 1.40)])  # +40% 同一档，不重复
        self.assertEqual([s for s in run_rules(db, cfg, "2026-12-24") if s["rule_id"] == "take_profit"], [])

        self._nav(db, "000002", [("2026-12-25", 1.60)])  # +60% → 第二档
        s2 = [s for s in run_rules(db, cfg, "2026-12-25") if s["rule_id"] == "take_profit"]
        self.assertEqual([s["action"] for s in s2], ["take_profit_t2"])

        self._nav(db, "000002", [("2026-12-26", 1.48)])  # +48%，仍高于 reset_below，不重置
        self.assertEqual([s for s in run_rules(db, cfg, "2026-12-26") if s["rule_id"] == "take_profit"], [])

        self._nav(db, "000002", [("2026-12-27", 1.10)])  # +10% < 15% → 状态重置
        self.assertEqual([s for s in run_rules(db, cfg, "2026-12-27") if s["rule_id"] == "take_profit"], [])
        self.assertEqual(db.get_state("take_profit", "000002")["tier"], 0)

        self._nav(db, "000002", [("2026-12-28", 1.35)])  # 再次 +35% → 新一轮第一档
        s3 = [s for s in run_rules(db, cfg, "2026-12-28") if s["rule_id"] == "take_profit"]
        self.assertEqual([s["action"] for s in s3], ["take_profit_t1"])

    def test_rebalance_buy_and_sell(self):
        holdings = [
            {"code": "B1", "name": "债基", "category": "bond", "shares": 1, "cost": 100},
            {"code": "S1", "name": "卫星", "category": "a_satellite", "shares": 1, "cost": 50},
        ]
        rule = {"id": "rebalance", "enabled": True, "cooldown_days": 30, "band": 0.05, "min_amount": 0, "priority": ["bond", "a_satellite"]}
        db = make_env(self.tmp, holdings, [rule], targets={"bond": 0.40, "a_satellite": 0.08})
        self._nav(db, "B1", [("2026-12-23", 100.0)])   # 债 100 元（66.7%）
        self._nav(db, "S1", [("2026-12-23", 50.0)])    # 卫星 50 元（33.3%）
        sig = [s for s in run_rules(db, load_config(self.tmp), "2026-12-23") if s["rule_id"] == "rebalance"]
        by_code = {s["fund_code"]: s["action"] for s in sig}
        self.assertEqual(by_code.get("cat:bond"), "rebalance_sell")
        self.assertEqual(by_code.get("cat:a_satellite"), "rebalance_sell")
        # 冷却期内不重复
        self.assertEqual([s for s in run_rules(db, load_config(self.tmp), "2026-12-24") if s["rule_id"] == "rebalance"], [])

    def test_drawdown_requires_index_when_configured(self):
        holdings = [
            {"code": "D1", "name": "有指数", "category": "a_core", "shares": 1000, "cost": 1000, "tracked_index": "SH000300"},
            {"code": "D2", "name": "无指数主动基", "category": "a_satellite", "shares": 1000, "cost": 1000},
        ]
        rule = {
            "id": "drawdown_buy",
            "enabled": True,
            "cooldown_days": 20,
            "lookback_days": 10,
            "drawdown": -0.15,
            "max_index_percentile": 0.50,
            "require_index": True,
            "categories": ["a_core", "a_satellite"],
            "min_market_value": 100,
        }
        db = make_env(self.tmp, holdings, [rule], targets={"a_core": 1.0})
        self._nav(db, "D1", [("2026-12-20", 2.0), ("2026-12-23", 1.5)])  # 回撤 -25%
        self._nav(db, "D2", [("2026-12-20", 2.0), ("2026-12-23", 1.5)])  # 回撤 -25% 但无指数
        self._eva(db, "SH000300", 0.30)
        sig = [s for s in run_rules(db, load_config(self.tmp), "2026-12-23") if s["rule_id"] == "drawdown_buy"]
        self.assertEqual([s["fund_code"] for s in sig], ["D1"])

        # 估值偏贵时不触发（换一天 + 清状态，避开冷却）
        db.conn.execute("DELETE FROM rule_state")
        db.conn.commit()
        self._eva(db, "SH000300", 0.80, day="2026-12-24")
        sig2 = [s for s in run_rules(db, load_config(self.tmp), "2026-12-24") if s["rule_id"] == "drawdown_buy"]
        self.assertEqual(sig2, [])

    def test_position_cap(self):
        holdings = [
            {"code": "B1", "name": "债基", "category": "bond", "shares": 1, "cost": 100},
            {"code": "S1", "name": "卫星", "category": "a_satellite", "shares": 100, "cost": 100},
        ]
        rule = {"id": "position_cap", "enabled": True, "cooldown_days": 30, "max_weight": 0.08, "exclude_categories": ["bond"]}
        db = make_env(self.tmp, holdings, [rule], targets={"bond": 1.0})
        self._nav(db, "B1", [("2026-12-23", 900.0)])
        self._nav(db, "S1", [("2026-12-23", 1.0)])   # 100 元，占总资产 10% > 8%；债基被排除
        sig = [s for s in run_rules(db, load_config(self.tmp), "2026-12-23") if s["rule_id"] == "position_cap"]
        self.assertEqual([s["fund_code"] for s in sig], ["S1"])

    def test_signal_dedup_and_report(self):
        holdings = [{"code": "000001", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100, "tracked_index": "SH000300"}]
        db = make_env(self.tmp, holdings, [default_dca_rule([{"index": "SH000300", "fund": "000001"}])], targets={"a_core": 1.0})
        self._nav(db, "000001", [("2026-12-23", 1.2)])
        self._eva(db, "SH000300", 0.10, name="沪深300")
        self._eva(db, "SZ399975", 0.01, name="证券公司")
        cfg = load_config(self.tmp)
        run_rules(db, cfg, "2026-12-23")
        run_rules(db, cfg, "2026-12-23")  # 同一天重复跑不应重复入库
        self.assertEqual(len(db.signals(date="2026-12-23")), 1)

        radar = build_radar(db, cfg, top_n=5)
        self.assertEqual([r["index_code"] for r in radar], ["SZ399975", "SH000300"])
        self.assertTrue(radar[1]["is_tracked"])

        day, md = build_report(db, cfg, date="2026-12-23")
        self.assertEqual(day, "2026-12-23")
        for needle in ["账户概览", "今日信号", "资产配置 vs 目标", "估值定投倍数", "持仓明细", "指数估值低位雷达", "测试免责声明", "沪深300", "定投 1.5x"]:
            self.assertIn(needle, md)

    def test_multi_platform_and_in_transit(self):
        from backend.calc import portfolio_snapshot
        from backend.config import load_config as _load

        holdings = [
            {"code": "A1", "name": "支付宝债基", "category": "bond", "shares": 100, "cost": 100},
            {"code": "T1", "name": "天天债基", "category": "bond", "platform": "tiantian", "shares": 100, "cost": 110, "in_transit": 20},
            {"code": "T2", "name": "天天在途", "category": "bond", "platform": "tiantian", "shares": 0, "cost": 50, "in_transit": 50},
        ]
        db = make_env(self.tmp, holdings, [], targets={"bond": 1.0})
        cfg = _load(self.tmp)
        # 默认 platform 为 alipay；在途金额计入市值但不随净值波动
        self.assertEqual([h.platform for h in cfg.holdings], ["alipay", "tiantian", "tiantian"])
        self.assertEqual(cfg.platform_labels()["alipay"], "支付宝")
        self.assertEqual(cfg.platform_labels()["tiantian"], "天天基金")

        self._nav(db, "A1", [("2026-12-23", 1.0)])   # 100
        self._nav(db, "T1", [("2026-12-23", 0.9)])   # 90 + 20 在途 = 110
        self._nav(db, "T2", [("2026-12-23", 1.2)])   # 0 + 50 在途 = 50
        snap = portfolio_snapshot(db, cfg)
        self.assertEqual(snap["total_value"], 260.0)
        self.assertEqual(snap["total_cost"], 260.0)
        self.assertEqual(snap["total_in_transit"], 70.0)
        by_code = {r.holding.code: r for r in snap["positions"]}
        self.assertEqual(by_code["T1"].market_value, 110.0)
        self.assertEqual(by_code["T1"].holding.shares, 100.0)
        self.assertAlmostEqual(by_code["T1"].pnl, 0.0)
        self.assertEqual(by_code["T2"].market_value, 50.0)
        self.assertEqual(by_code["T2"].holding.shares, 0.0)
        self.assertEqual(snap["by_platform"]["alipay"]["value"], 100.0)
        self.assertEqual(snap["by_platform"]["tiantian"]["value"], 160.0)
        self.assertEqual(snap["by_platform"]["tiantian"]["count"], 2)

        day, md = build_report(db, cfg, date="2026-12-23")
        self.assertEqual(day, "2026-12-23")
        for needle in ["平台分布", "支付宝 100.00 元（1 只", "天天基金 160.00 元（2 只", "其中在途金额", "70.00 元", "天天基金（在途 50.00）", "| 平台 |"]:
            self.assertIn(needle, md)

        from backend.dashboard import build_dashboard_data

        data = build_dashboard_data(db, cfg, include_nav=False)
        self.assertEqual(data["total"]["in_transit"], 70.0)
        self.assertEqual([p["key"] for p in data["platforms"]], ["tiantian", "alipay"])
        t2 = [p for p in data["positions"] if p["code"] == "T2"][0]
        self.assertEqual(t2["platform"], "tiantian")
        self.assertEqual(t2["platform_label"], "天天基金")
        self.assertEqual(t2["in_transit"], 50.0)


class TestPresenters(unittest.TestCase):
    def test_rule_and_action_labels(self):
        from backend.presenters import action_label, rule_name

        self.assertEqual(rule_name("valuation_dca"), "估值定投倍数")
        self.assertEqual(rule_name("unknown_rule"), "unknown_rule")
        self.assertEqual(action_label("dca_1.5x"), "定投 1.5x")
        self.assertEqual(action_label("take_profit_t1"), "分批止盈（第 1 档）")
        self.assertEqual(action_label("take_profit_t2"), "分批止盈（第 2 档）")
        self.assertEqual(action_label("rebalance_buy"), "买入/补仓")
        self.assertEqual(action_label("rebalance_sell"), "减仓/停止加仓")
        self.assertEqual(action_label("drawdown_buy"), "回撤加仓")
        self.assertEqual(action_label("position_cap"), "仓位上限")
        self.assertEqual(action_label("custom_action"), "custom_action")

    def test_signal_object_for_fund_and_category(self):
        from types import SimpleNamespace

        from backend.presenters import signal_object

        snap = {
            "positions": [SimpleNamespace(holding=SimpleNamespace(code="000001", name="宽基C"))],
            "by_category": {"bond": {"label": "债券"}},
        }
        self.assertEqual(signal_object("000001", snap), "宽基C（000001）")
        self.assertEqual(signal_object("cat:bond", snap), "债券（大类）")
        self.assertEqual(signal_object("cat:unknown", snap), "unknown（大类）")
        self.assertEqual(signal_object("999999", snap), "999999")


class TestWeb(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        holdings = [{"code": "000001", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100, "tracked_index": "SH000300"}]
        self.db = make_env(self.tmp, holdings, [default_dca_rule([{"index": "SH000300", "fund": "000001"}])], targets={"a_core": 1.0})
        self.db.upsert_nav([("000001", "2026-12-22", 1.1, 1.1, 0.01), ("000001", "2026-12-23", 1.2, 1.2, 0.02)])
        self.db.upsert_index_eva(
            [
                {"index_code": "SH000300", "date": "2026-12-23", "name": "沪深300", "pe": 12.0, "pb": 1.3, "pe_pct": 0.10, "pb_pct": 0.2, "dividend_yield": 0.02, "eva_type": "low", "source": "test"},
                {"index_code": "SZ399975", "date": "2026-12-23", "name": "证券公司", "pe": 11.0, "pb": 1.1, "pe_pct": 0.01, "pb_pct": 0.05, "dividend_yield": 0.025, "eva_type": "low", "source": "test"},
            ]
        )
        from backend.rules import run_rules

        run_rules(self.db, load_config(self.tmp), "2026-12-23")

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def test_dashboard_data_and_static_html(self):
        from backend.config import load_config
        from backend.dashboard import BOOT_TOKEN, INDEX_FILE, build_dashboard_data, render_dashboard, write_dashboard_static

        self.assertTrue(INDEX_FILE.exists(), "前端 index.html 应随包存在")
        cfg = load_config(self.tmp)
        data = build_dashboard_data(self.db, cfg, include_nav=True)
        self.assertEqual(data["live"], False)
        self.assertEqual(data["total"]["count"], 1)
        self.assertAlmostEqual(data["total"]["value"], 120.0)
        self.assertEqual(len(data["dca"]), 1)
        self.assertEqual(data["dca"][0]["mult"], 1.5)
        self.assertEqual(data["signals"][0]["action_label"], "定投 1.5x")
        self.assertGreaterEqual(len(data["radar"]), 2)
        self.assertEqual(data["radar"][0]["index_code"], "SZ399975")  # 分位最低排最前
        self.assertEqual(len(data["nav_series"]["000001"]), 2)
        self.assertIn("categories", data)
        self.assertEqual(data["categories"][0]["status"], "均衡")

        html = render_dashboard(data)
        self.assertNotIn(BOOT_TOKEN, html)
        self.assertIn("基金哨兵", html)
        self.assertIn('"live":false', html.replace(" ", ""))
        self.assertIn("1.5x", html)  # 嵌入的 boot 数据里带定投倍数

        path = write_dashboard_static(self.db, cfg)
        self.assertTrue(path.exists())
        self.assertIn("window.__BOOT__ = ", path.read_text(encoding="utf-8"))

        live_html = render_dashboard({"live": True})
        self.assertIn('"live":true', live_html.replace(" ", ""))

    def test_signal_presentation_consistent_between_report_and_dashboard(self):
        from backend.config import load_config
        from backend.dashboard import build_dashboard_data
        from backend.report import build_report

        self.db.add_signal("2026-12-23", "take_profit", "000001", "take_profit_t1", "测试止盈提示")
        cfg = load_config(self.tmp)
        data = build_dashboard_data(self.db, cfg, include_nav=False)
        by_action = {s["action"]: s for s in data["signals"]}
        self.assertEqual(by_action["take_profit_t1"]["action_label"], "分批止盈（第 1 档）")
        self.assertEqual(by_action["take_profit_t1"]["rule_name"], "止盈阶梯")
        self.assertEqual(by_action["take_profit_t1"]["object"], "宽基C（000001）")
        self.assertEqual(by_action["dca_1.5x"]["action_label"], "定投 1.5x")
        self.assertEqual(by_action["dca_1.5x"]["object"], "宽基C（000001）")

        _, md = build_report(self.db, cfg, date="2026-12-23")
        self.assertIn("| 止盈阶梯 | 宽基C（000001） | 分批止盈（第 1 档） | 测试止盈提示 |", md)
        self.assertIn("| 估值定投倍数 | 宽基C（000001） | 定投 1.5x |", md)

    def test_http_endpoints(self):
        import json
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer

        from backend.web import make_handler

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.tmp))
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(base + "/", timeout=10) as r:
                html = r.read().decode("utf-8")
            self.assertIn("基金哨兵", html)
            self.assertIn('"live":true', html.replace(" ", ""))

            with urllib.request.urlopen(base + "/api/overview", timeout=10) as r:
                ov = json.loads(r.read())
            self.assertTrue(ov["ok"])
            self.assertEqual(ov["data"]["total"]["count"], 1)
            self.assertTrue(ov["data"]["live"])

            with urllib.request.urlopen(base + "/api/nav?code=000001&days=60", timeout=10) as r:
                nav = json.loads(r.read())
            self.assertTrue(nav["ok"])
            self.assertEqual(len(nav["series"]), 2)
            self.assertEqual(nav["series"][-1]["d"], "2026-12-23")

            # 不存在的基金 → 404
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(base + "/api/nav?code=999999", timeout=10)
            self.assertEqual(ctx.exception.code, 404)

            # 合法任务 report → 200 且 ok
            req = urllib.request.Request(base + "/api/run", data=json.dumps({"task": "report"}).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                res = json.loads(r.read())
            self.assertTrue(res["ok"])
            self.assertIn("daily-2026-12-23.md", res["message"])
            self.assertTrue((self.tmp / "reports" / "dashboard.html").exists())

            # 未知任务 → 400
            req = urllib.request.Request(base + "/api/run", data=json.dumps({"task": "drop"}).encode(), headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(ctx.exception.code, 400)
            body = json.loads(ctx.exception.read())
            self.assertFalse(body["ok"])
        finally:
            httpd.shutdown()
            httpd.server_close()
            th.join(timeout=5)


    def test_transaction_http_flow(self):
            import json
            import threading
            import urllib.error
            import urllib.request
            from http.server import ThreadingHTTPServer

            from backend.web import make_handler

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.tmp))
            port = httpd.server_address[1]
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{port}"
            try:
                def get(path):
                    with urllib.request.urlopen(base + path, timeout=10) as r:
                        return json.loads(r.read())

                def post_json(path, payload):
                    req = urllib.request.Request(
                        base + path,
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=20) as r:
                        return json.loads(r.read())

                self.assertEqual(get("/api/transactions")["transactions"], [])
                res = post_json(
                    "/api/transactions",
                    {"code": "000001", "kind": "buy", "date": "2026-12-24", "amount": 120, "shares": 100, "note": "测试加仓"},
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["holding"], {"code": "000001", "shares": 200.0, "cost": 220.0, "in_transit": 0.0})
                self.assertIn("加仓/买入", res["message"])
                self.assertIn("日报与看板已刷新", res["message"])
                txn_id = res["transaction"]["id"]
                self.assertTrue((self.tmp / "reports" / "dashboard.html").exists())
                report = (self.tmp / "reports" / "daily-2026-12-23.md").read_text(encoding="utf-8")
                self.assertIn("最近操作记录", report)
                self.assertIn("测试加仓", report)

                ov = get("/api/overview")
                self.assertEqual(ov["data"]["total"]["value"], 240.0)
                self.assertEqual(ov["data"]["total"]["cost"], 220.0)
                self.assertEqual(len(ov["data"]["transactions"]), 1)
                self.assertEqual(ov["data"]["transactions"][0]["note"], "测试加仓")
                self.assertEqual(get("/api/transactions")["transactions"][0]["id"], txn_id)

                # 超卖校验 → 400
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    post_json("/api/transactions", {"code": "000001", "kind": "sell", "date": "2026-12-24", "shares": 999})
                self.assertEqual(ctx.exception.code, 400)
                body = json.loads(ctx.exception.read())
                self.assertFalse(body["ok"])
                self.assertIn("超过可用份额", body["message"])

                # 撤销 → 持仓回到期初，流水列表清空
                req = urllib.request.Request(base + f"/api/transactions/{txn_id}", method="DELETE")
                with urllib.request.urlopen(req, timeout=20) as r:
                    deleted = json.loads(r.read())
                self.assertTrue(deleted["ok"])
                self.assertEqual(deleted["holding"], {"code": "000001", "shares": 100.0, "cost": 100.0, "in_transit": 0.0})
                ov = get("/api/overview")
                self.assertEqual(ov["data"]["total"]["value"], 120.0)
                self.assertEqual(ov["data"]["transactions"], [])

                # 重复撤销 / 非法编号 → 400
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(urllib.request.Request(base + f"/api/transactions/{txn_id}", method="DELETE"), timeout=10)
                self.assertEqual(ctx.exception.code, 400)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(urllib.request.Request(base + "/api/transactions/abc", method="DELETE"), timeout=10)
                self.assertEqual(ctx.exception.code, 400)
            finally:
                httpd.shutdown()
                httpd.server_close()
                th.join(timeout=5)


class TestLedger(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        holdings = [
            {"code": "000001", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100, "tracked_index": "SH000300"},
            {"code": "000002", "name": "在途债基", "category": "bond", "shares": 0, "cost": 50, "in_transit": 50},
        ]
        self.db = make_env(self.tmp, holdings, [default_dca_rule([{"index": "SH000300", "fund": "000001"}])], targets={"a_core": 1.0})
        self.db.upsert_nav([("000001", "2026-12-23", 1.2, 1.2, 0.0), ("000002", "2026-12-23", 1.0, 1.0, 0.0)])
        self.cfg = load_config(self.tmp)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def _eff(self) -> dict:
        from backend.ledger import effective_holdings

        return {h.code: h for h in effective_holdings(self.db, self.cfg)}

    def test_buy_pending_confirm_sell_dividend_reinvest_accounting(self):
        from backend.ledger import add_transaction, list_transactions

        # 期初 100 份 / 成本 100 / 净值 1.2 → 市值 120
        self.assertEqual(self._eff()["000001"].shares, 100.0)
        self.assertEqual(self._eff()["000001"].cost, 100.0)

        # 已确认加仓：实付 120，确认 100 份
        r = add_transaction(self.db, self.cfg, {"code": "000001", "kind": "buy", "date": "2026-12-24", "amount": 120, "shares": 100})
        self.assertEqual(r["holding"], {"code": "000001", "shares": 200.0, "cost": 220.0, "in_transit": 0.0})

        # 在途加仓：实付 100，份额留空 → 在途 100，成本 320
        r = add_transaction(self.db, self.cfg, {"code": "000001", "kind": "buy", "date": "2026-12-24", "amount": 100})
        self.assertTrue(r["transaction"]["pending"])
        self.assertEqual(r["holding"], {"code": "000001", "shares": 200.0, "cost": 320.0, "in_transit": 100.0})

        # 在途确认：确认 100 元，到账 50 份 → 在途 0，份额 250，成本不变
        r = add_transaction(self.db, self.cfg, {"code": "000001", "kind": "confirm", "date": "2026-12-24", "amount": 100, "shares": 50})
        self.assertEqual(r["holding"], {"code": "000001", "shares": 250.0, "cost": 320.0, "in_transit": 0.0})

        # 卖出 50 份，到手 80：移动加权成本 = 320/250 = 1.28 → 成本减少 64，已实现盈亏 +16
        r = add_transaction(self.db, self.cfg, {"code": "000001", "kind": "sell", "date": "2026-12-24", "shares": 50, "amount": 80})
        self.assertEqual(r["holding"], {"code": "000001", "shares": 200.0, "cost": 256.0, "in_transit": 0.0})
        self.assertAlmostEqual(r["transaction"]["realized_pnl"], 16.0)

        # 现金分红 10：成本 246，份额不变
        r = add_transaction(self.db, self.cfg, {"code": "000001", "kind": "dividend", "date": "2026-12-24", "amount": 10})
        self.assertEqual(r["holding"], {"code": "000001", "shares": 200.0, "cost": 246.0, "in_transit": 0.0})

        # 红利再投 10 份：份额 210，成本不变
        r = add_transaction(self.db, self.cfg, {"code": "000001", "kind": "reinvest", "date": "2026-12-24", "shares": 10})
        self.assertEqual(r["holding"], {"code": "000001", "shares": 210.0, "cost": 246.0, "in_transit": 0.0})

        # 通过金额 + 确认净值估算份额
        r = add_transaction(self.db, self.cfg, {"code": "000002", "kind": "confirm", "date": "2026-12-24", "amount": 50, "price": 1.25})
        self.assertEqual(r["holding"], {"code": "000002", "shares": 40.0, "cost": 50.0, "in_transit": 0.0})

        # 原配置 base 不被账本改写；快照按账本生效
        from backend.calc import portfolio_snapshot

        self.assertEqual(self.cfg.holdings[0].shares, 100)
        self.assertEqual(self.cfg.holdings[0].cost, 100)
        snap = portfolio_snapshot(self.db, self.cfg)
        by_code = {p.holding.code: p for p in snap["positions"]}
        self.assertEqual(by_code["000001"].holding.shares, 210.0)
        self.assertEqual(by_code["000001"].market_value, 252.0)
        self.assertEqual(by_code["000001"].cost, 246.0)
        self.assertEqual(by_code["000001"].pnl, 6.0)
        self.assertEqual(by_code["000002"].market_value, 40.0)
        self.assertEqual(snap["total_in_transit"], 0.0)

        # 流水倒序返回，卖出带已实现盈亏，在途标记正确
        txns = list_transactions(self.db, self.cfg, limit=20)
        self.assertEqual(len(txns), 7)
        self.assertEqual(txns[0]["kind"], "confirm")
        self.assertEqual(txns[0]["code"], "000002")
        sell_txn = next(t for t in txns if t["kind"] == "sell")
        self.assertAlmostEqual(sell_txn["realized_pnl"], 16.0)
        pending_txn = next(t for t in txns if t["code"] == "000001" and t["kind"] == "buy" and t["pending"])
        self.assertEqual(pending_txn["amount"], 100.0)

        # 日报/看板同步展示操作记录
        from backend.dashboard import build_dashboard_data

        day, md = build_report(self.db, self.cfg, date="2026-12-23")
        self.assertEqual(day, "2026-12-23")
        self.assertIn("## 二、最近操作记录", md)
        self.assertIn("现金分红", md)
        self.assertIn("移动加权平均法", md)
        data = build_dashboard_data(self.db, self.cfg, include_nav=False)
        self.assertEqual(len(data["transactions"]), 7)
        p2 = [p for p in data["positions"] if p["code"] == "000002"][0]
        self.assertEqual(p2["in_transit"], 0.0)
        self.assertEqual(p2["shares"], 40.0)

    def test_validation_errors(self):
        from backend.ledger import LedgerError, add_transaction

        base = {"code": "000001", "kind": "buy", "date": "2026-12-24", "amount": 10, "shares": 10}
        bad_cases = [
            {},
            {**base, "code": "999999"},
            {**base, "kind": "unknown"},
            {**base, "date": "2026-13-40"},
            {**base, "date": "2099-01-01"},
            {**base, "amount": "abc"},
            {**base, "amount": -1},
            {**base, "amount": 0},
            {**base, "shares": -1},
            {**base, "price": 0},
            {"code": "000001", "kind": "sell", "date": "2026-12-24", "shares": 100.0001},
            {"code": "000001", "kind": "sell", "date": "2026-12-24", "shares": 0},
            {"code": "000001", "kind": "confirm", "date": "2026-12-24", "amount": 10, "shares": 10},
            {"code": "000002", "kind": "confirm", "date": "2026-12-24", "amount": 100},
            {"code": "000001", "kind": "dividend", "date": "2026-12-24", "amount": 0},
            {"code": "000001", "kind": "dividend", "date": "2026-12-24", "amount": 10, "shares": 1},
            {"code": "000001", "kind": "reinvest", "date": "2026-12-24"},
            {**base, "note": "x" * 201},
        ]
        for payload in bad_cases:
            with self.subTest(payload=payload):
                with self.assertRaises(LedgerError):
                    add_transaction(self.db, self.cfg, payload)
        self.assertEqual(self._eff()["000001"].shares, 100.0)
        self.assertEqual(self._eff()["000002"].in_transit, 50.0)

    def test_void_transaction_and_reject_invalid_undo(self):
        from backend.ledger import LedgerError, add_transaction, list_transactions, void_transaction

        buy = add_transaction(self.db, self.cfg, {"code": "000001", "kind": "buy", "date": "2026-12-24", "amount": 12, "shares": 10})
        self.assertEqual(self._eff()["000001"].shares, 110.0)
        sell = add_transaction(self.db, self.cfg, {"code": "000001", "kind": "sell", "date": "2026-12-24", "shares": 105})
        self.assertEqual(self._eff()["000001"].shares, 5.0)
        # 撤销前面买入会导致后面卖出超卖 → 必须拒绝且不改账本
        with self.assertRaises(LedgerError) as ctx:
            void_transaction(self.db, self.cfg, buy["transaction"]["id"])
        self.assertIn("无法撤销", str(ctx.exception))
        self.assertEqual(self._eff()["000001"].shares, 5.0)
        self.assertEqual(len(list_transactions(self.db, self.cfg)), 2)

        # 先撤销后面的卖出，再撤销买入 → 回到期初 100 份
        void_transaction(self.db, self.cfg, sell["transaction"]["id"])
        self.assertEqual(self._eff()["000001"].shares, 110.0)
        self.assertEqual(len(list_transactions(self.db, self.cfg)), 1)
        void_transaction(self.db, self.cfg, buy["transaction"]["id"])
        self.assertEqual(self._eff()["000001"].shares, 100.0)
        self.assertEqual(len(list_transactions(self.db, self.cfg)), 0)
        with self.assertRaises(LedgerError):
            void_transaction(self.db, self.cfg, 99999)


class TestTasks(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        holdings = [{"code": "000001", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100, "tracked_index": "SH000300"}]
        self.db = make_env(self.tmp, holdings, [default_dca_rule([{"index": "SH000300", "fund": "000001"}])], targets={"a_core": 1.0})
        self.db.upsert_nav([("000001", "2026-12-23", 1.2, 1.2, 0.02)])

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def test_unknown_task(self):
        from backend.tasks import run_task

        self.assertEqual(run_task("bogus", self.tmp), {"ok": False, "message": "未知任务：bogus"})

    def test_daily_task_uses_shared_pipeline_and_logs(self):
        from unittest.mock import patch

        from backend import tasks

        fake_u = {"ok_funds": ["000001"], "fail_funds": [], "nav_rows": 1, "eva_count": 1, "eva_err": None}
        fake_c = {"date": "2026-12-23", "created": [], "new": []}
        with (
            patch.object(tasks, "run_update", return_value=fake_u) as m_update,
            patch.object(tasks, "run_check", return_value=fake_c) as m_check,
            patch.object(tasks, "do_push", return_value=("skipped", "test")) as m_push,
        ):
            res = tasks.run_task("daily", self.tmp)
        self.assertTrue(res["ok"])
        self.assertIn("净值 1/1 只", res["message"])
        self.assertIn("新信号 0 条", res["message"])
        self.assertIn("daily-2026-12-23.md", res["message"])
        self.assertEqual(m_update.call_count, 1)
        self.assertEqual(m_check.call_count, 1)
        self.assertEqual(m_push.call_count, 1)
        self.assertTrue((self.tmp / "reports" / "daily-2026-12-23.md").exists())
        self.assertTrue((self.tmp / "reports" / "dashboard.html").exists())
        row = self.db.conn.execute("SELECT status, detail FROM run_log WHERE task='daily'").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "ok")
        self.assertIn("signals=0", row["detail"])
        self.assertIn("report=daily-2026-12-23.md", row["detail"])
        self.assertIn("push=skipped", row["detail"])


if __name__ == "__main__":
    unittest.main()