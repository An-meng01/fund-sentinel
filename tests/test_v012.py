"""v0.12 新增能力测试：组合分析、数据状态、备份恢复、仓位上限 what-if 与网格约束。"""
from __future__ import annotations

import json
import stat
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from backend import analytics, backup, status  # noqa: E402
from backend.calc import portfolio_snapshot  # noqa: E402
from backend.config import load_config  # noqa: E402
from backend.dashboard import build_dashboard_data, render_dashboard  # noqa: E402
from backend.db import Database  # noqa: E402
from backend.rules import run_rules  # noqa: E402
from backend.strategy import build_strategies  # noqa: E402
from test_core import close_dbs, make_env  # noqa: E402


class TestAnalytics(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.holdings = [
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 400, "cost": 400},
            {"code": "EQ", "name": "宽基C", "category": "a_core", "shares": 600, "cost": 600},
        ]
        self.db = make_env(
            self.tmp,
            self.holdings,
            [{"id": "grid", "enabled": False}],
            targets={"bond": 0.4, "a_core": 0.6},
            strategy={"anchor_date": "2026-12-23", "funds": {}},
        )

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def test_xirr_pure_math(self):
        self.assertAlmostEqual(analytics.xirr([("2024-01-01", -1000), ("2025-01-01", 1100)]), 0.10, places=3)
        self.assertAlmostEqual(analytics.xirr([("2024-01-01", -1000), ("2025-01-01", 1000)]), 0.0, places=5)
        self.assertIsNone(analytics.xirr([("2024-01-01", -1000)]))
        self.assertIsNone(analytics.xirr([("2024-01-01", 100), ("2024-06-01", 100)]))
        self.assertIsNone(analytics.xirr([("bad-date", -100), ("2025-01-01", 110)]))

    def test_portfolio_curve_metrics_and_account(self):
        start = date(2026, 8, 1)
        # 债基平稳；股基先涨、途中回撤 20% 再回到 1.2
        eq_rows = []
        d = start
        i = 0
        while len(eq_rows) < 70:
            if d.weekday() < 5:
                if i < 25:
                    unit = 1.0 + 0.01 * i
                elif i < 35:
                    unit = 1.24 - 0.014 * (i - 24)
                else:
                    unit = 1.10 + 0.01 * (i - 34)
                eq_rows.append(("EQ", d.isoformat(), round(unit, 4), round(unit, 4), 0.0))
                i += 1
            d += timedelta(days=1)
        bnd_rows = [("BND", r[1], 1.0, 1.0, 0.0) for r in eq_rows]
        self.db.upsert_nav(bnd_rows + eq_rows)
        cfg = load_config(self.tmp)
        a = analytics.build_analytics(self.db, cfg, today="2026-12-23")
        self.assertEqual(set(a["periods"].keys()), {"6m", "1y", "3y"})
        p = a["periods"]["6m"]
        self.assertTrue(p["available"], p.get("reason"))
        self.assertEqual(p["end"], eq_rows[-1][1])
        self.assertGreater(p["cum_return"], 0.05)
        self.assertGreater(p["annualized_return"], 0.0)
        self.assertIsNotNone(p["max_drawdown"])
        self.assertLess(p["max_drawdown"], -0.06)
        self.assertGreater(p["volatility"], 0.0)
        self.assertLessEqual(len(p["curve"]), analytics.CURVE_MAX_POINTS)
        self.assertEqual(len(p["curve"]), len({x["d"] for x in p["curve"]}))
        self.assertIsNotNone(p["sharpe"])
        self.assertIsNotNone(p["calmar"])
        self.assertEqual(p["lookback_days"], 183)
        self.assertEqual(p["label"], "近6个月")
        # 历史只有约 3 个月：三个窗口都能算，但起点相同
        self.assertTrue(a["periods"]["3y"]["available"])

        eq_last = float(eq_rows[-1][2])
        eq_w = (600 * eq_last) / (600 * eq_last + 400)
        conc = a["concentration"]
        self.assertAlmostEqual(conc["top1"], eq_w, places=4)
        self.assertAlmostEqual(conc["top5"], 1.0, places=4)
        self.assertAlmostEqual(conc["hhi"], eq_w ** 2 + (1 - eq_w) ** 2, places=4)
        self.assertAlmostEqual(conc["effective_n"], 1 / (eq_w ** 2 + (1 - eq_w) ** 2), places=2)
        self.assertEqual(conc["tiny_count"], 0)
        self.assertAlmostEqual(a["risk_asset_weight"], eq_w, places=4)

        acct = a["account"]
        self.assertIsNone(acct["xirr"])
        self.assertIn("还没有交易流水", acct["xirr_reason"])
        self.assertEqual(acct["realized_pnl"], 0.0)

        h = a["health"]
        self.assertEqual(len(h["dimensions"]), 4)
        self.assertAlmostEqual(sum(h["weights"].values()), 1.0)
        self.assertIn(h["tier"], ("excellent", "good", "fair", "attention"))
        self.assertTrue(h["disclaimer"])
        self.assertEqual(a["as_of"], eq_rows[-1][1])
        # 缺净值截图：end 与体检独立
        self.assertIn("method", a)

    def test_concentration_merges_ac_share_classes(self):
        holdings = [
            {"code": "F1", "name": "示例基金A", "category": "a_satellite", "shares": 10, "cost": 10},
            {"code": "F2", "name": "示例基金C", "category": "a_satellite", "shares": 30, "cost": 30},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 60, "cost": 60},
        ]
        tmp2 = tempfile.TemporaryDirectory()
        try:
            db = make_env(Path(tmp2.name), holdings, [{"id": "grid", "enabled": False}])
            db.upsert_nav([(h["code"], "2026-12-23", 1.0, 1.0, 0.0) for h in holdings])
            snap = portfolio_snapshot(db, load_config(Path(tmp2.name)))
            conc = analytics.build_concentration(snap)
            self.assertEqual(len(conc["families_duplicated"]), 1)
            dup = conc["families_duplicated"][0]
            self.assertAlmostEqual(dup["weight"], 0.4, places=4)
            self.assertEqual(sorted(c["code"] for c in dup["codes"]), ["F1", "F2"])
            self.assertEqual(conc["top1"], 0.6)  # 单只最大 BND 60%（A/C 单只分别为 10% 与 30%）
            self.assertEqual(conc["tiny_count"], 0)  # 最小权重 F1 10% > 1.5%
        finally:
            close_dbs()
            tmp2.cleanup()

    def test_health_penalizes_concentrated_single_position(self):
        holdings = [
            {"code": "EQ", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 5, "cost": 5},
        ]
        tmp2 = tempfile.TemporaryDirectory()
        try:
            db = make_env(Path(tmp2.name), holdings, [{"id": "grid", "enabled": False}],
                          targets={"a_core": 0.5, "bond": 0.5}, strategy={"funds": {}})
            db.upsert_nav([(h["code"], "2026-12-23", 1.0, 1.0, 0.0) for h in holdings])
            cfg = load_config(Path(tmp2.name))
            a = analytics.build_analytics(db, cfg, today="2026-12-23")
            cfg_dim = next(d for d in a["health"]["dimensions"] if d["key"] == "allocation")
            self.assertLess(cfg_dim["score"], 100)
            self.assertTrue((a["health"].get("observations") or []))
        finally:
            close_dbs()
            tmp2.cleanup()


class TestDataStatus(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.holdings = [
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 100, "cost": 100},
            {"code": "EQ", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100,
             "tracked_index": "SH000300"},
        ]
        self.db = make_env(self.tmp, self.holdings, [{"id": "grid", "enabled": False}])
        self.cfg = load_config(self.tmp)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def test_missing_data_reports_stale(self):
        snap = portfolio_snapshot(self.db, self.cfg)
        st = status.build_data_status(self.db, self.cfg, snap, today="2026-12-23")
        self.assertEqual(st["overall"], "stale")
        self.assertEqual(len(st["items"]), 5)
        self.assertEqual(st["items"][0]["status"], "stale")
        keys = {i["key"] for i in st["issues"]}
        self.assertIn("no_nav", keys)
        self.assertIn("no_eva", keys)
        self.assertIn("stale_update", keys)

    def test_fresh_data_ok_and_stale_threshold(self):
        self.db.upsert_nav([
            ("BND", "2026-12-23", 1.0, 1.0, 0.0),
            ("EQ", "2026-12-23", 1.0, 1.0, 0.0),
        ])
        self.db.upsert_index_eva([
            {"index_code": "SH000300", "date": "2026-12-23", "name": "沪深300", "pe": 12.0, "pb": 1.2,
             "pe_pct": 0.4, "pb_pct": 0.4, "dividend_yield": 0.02, "eva_type": "index", "source": "test"}
        ])
        self.db.log_run("update", "2026-12-23", "ok", "test")
        snap = portfolio_snapshot(self.db, self.cfg)
        fresh = status.build_data_status(self.db, self.cfg, snap, today="2026-12-23")
        self.assertEqual(fresh["overall"], "ok")
        self.assertEqual(fresh["items"][0]["status"], "ok")
        self.assertIn("no_backup", {i["key"] for i in fresh["issues"]})
        # 8 天后未更新：warn；缺净值仍 stale
        stale = status.build_data_status(self.db, self.cfg, snap, today="2026-12-31")
        self.assertEqual(stale["overall"], "warn")
        self.assertEqual(stale["items"][0]["status"], "warn")
        self.assertEqual(stale["items"][1]["status"], "warn")
        self.assertEqual(stale["items"][2]["status"], "warn")
        self.assertIn("stale_nav", {i["key"] for i in stale["issues"]})
        self.assertIn("stale_update", {i["key"] for i in stale["issues"]})

    def test_dashboard_boot_contains_analysis_and_status(self):
        self.db.upsert_nav([
            ("BND", "2026-12-23", 1.0, 1.0, 0.0),
            ("EQ", "2026-12-23", 1.0, 1.0, 0.0),
        ])
        self.db.log_run("update", "2026-12-23", "ok", "test")
        data = build_dashboard_data(self.db, self.cfg, include_nav=False)
        self.assertIn("data_status", data)
        self.assertIn("analytics", data)
        self.assertIn("periods", data["analytics"])
        html = render_dashboard(data)
        for marker in ('id="dataStatusBar"', 'id="healthCard"', 'id="analyticsCard"',
                       'data-page="analysis"', 'renderDataStatusBar', '组合体检'):
            self.assertIn(marker, html, marker)
        self.assertNotIn("__STYLE__", html)
        self.assertNotIn("__APP__", html)
        self.assertNotIn("__BOOT_DATA__", html)


class TestStrategyWhatIf(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def _env(self, holdings, strategy):
        db = make_env(
            self.tmp, holdings,
            [{"id": "grid", "enabled": False}],
            targets={"bond": 0.4, "a_satellite": 0.6},
            strategy=strategy,
        )
        db.upsert_nav([(h["code"], "2026-12-23", 1.0, 1.0, 0.0) for h in holdings])
        return db, load_config(self.tmp)

    def test_buy_not_capped_by_group_max_weight_and_what_if(self):
        holdings = [
            {"code": "ACT", "name": "主动优选C", "category": "a_satellite", "shares": 450, "cost": 450},
            {"code": "AC", "name": "主动优选A", "category": "a_satellite", "shares": 20, "cost": 20},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 530, "cost": 530},
        ]
        strategy = {
            "anchor_date": "2026-12-23",
            "funds": {
                "BND": {"role": "bond"},
                "AC": {"role": "active", "max_weight": 0.5},
                "ACT": {"role": "active", "max_weight": 0.5, "budget_yuan": 1000,
                        "triggers": [{"side": "buy", "kind": "nav_above", "nav": 1.05,
                                      "amount_yuan": 200, "label": "站上1.05"}]},
            },
        }
        db, cfg = self._env(holdings, strategy)
        db.upsert_nav([
            ("ACT", "2026-12-22", 1.0, 1.0, 0.0),
            ("ACT", "2026-12-23", 1.0, 1.0, 0.0),
            ("ACT", "2026-12-24", 1.06, 1.06, 0.06),
        ])
        snap = portfolio_snapshot(db, cfg)
        out = {s["code"]: s for s in build_strategies(db, cfg, snap, today=snap["date"])}
        act = out["ACT"]
        total = snap["total_value"]
        group_before = (450 * 1.06 + 20) / total
        self.assertEqual(act["action_kind"], "buy")
        self.assertAlmostEqual(act["amount_yuan"], 200.0, places=2)
        self.assertNotIn("受仓位上限约束", act["reason"])
        wi = act["what_if"]
        self.assertTrue(wi["actionable"])
        self.assertAlmostEqual(wi["group_weight_before"], group_before, places=5)
        self.assertAlmostEqual(wi["group_weight_after"], group_before + 200.0 / total, places=5)
        self.assertLess(wi["cap_room_after"], 0.0)
        self.assertTrue(wi["will_exceed_cap"])
        self.assertAlmostEqual(wi["budget_remaining_before"] - wi["budget_remaining_after"], act["amount_yuan"], places=2)
        self.assertAlmostEqual(wi["weight_after"] - wi["weight_before"], act["amount_yuan"] / total, places=5)

    def test_buy_allowed_when_over_max_weight(self):
        holdings = [
            {"code": "ACT", "name": "主动优选C", "category": "a_satellite", "shares": 450, "cost": 450},
            {"code": "AC", "name": "主动优选A", "category": "a_satellite", "shares": 20, "cost": 20},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 530, "cost": 530},
        ]
        strategy = {
            "anchor_date": "2026-12-23",
            "funds": {
                "BND": {"role": "bond"},
                "AC": {"role": "active", "max_weight": 0.4840},
                "ACT": {"role": "active", "max_weight": 0.4840, "budget_yuan": 1000,
                        "triggers": [{"side": "buy", "kind": "nav_above", "nav": 1.05,
                                      "amount_yuan": 200, "label": "站上1.05"}]},
            },
        }
        db, cfg = self._env(holdings, strategy)
        db.upsert_nav([
            ("ACT", "2026-12-22", 1.0, 1.0, 0.0),
            ("ACT", "2026-12-23", 1.0, 1.0, 0.0),
            ("ACT", "2026-12-24", 1.06, 1.06, 0.06),
        ])
        snap = portfolio_snapshot(db, cfg)
        act = {s["code"]: s for s in build_strategies(db, cfg, snap, today=snap["date"])}["ACT"]
        self.assertEqual(act["action_kind"], "buy")
        self.assertAlmostEqual(act["amount_yuan"], 200.0, places=2)
        self.assertTrue(act["what_if"]["will_exceed_cap"])

    def test_overcap_active_buy_trigger_without_budget_yuan(self):
        holdings = [
            {"code": "ACT", "name": "主动优选C", "category": "a_satellite", "shares": 600, "cost": 600},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 400, "cost": 400},
        ]
        strategy = {
            "anchor_date": "2026-12-23",
            "funds": {
                "BND": {"role": "bond"},
                "ACT": {"role": "active", "max_weight": 0.5,
                        "triggers": [{"side": "buy", "kind": "nav_above", "nav": 0.95,
                                      "amount_yuan": 150, "label": "站上0.95买150"}]},
            },
        }
        db, cfg = self._env(holdings, strategy)
        snap = portfolio_snapshot(db, cfg)
        act = {s["code"]: s for s in build_strategies(db, cfg, snap, today=snap["date"])}["ACT"]
        self.assertEqual(act["action_kind"], "buy")
        self.assertAlmostEqual(act["amount_yuan"], 150.0, places=2)
        self.assertFalse(act["triggers"][0]["budget_blocked"])
        self.assertIsNone(act["strategy_budget_yuan"])
        self.assertTrue(act["position_alert"]["over_cap"])
        self.assertTrue(act["what_if"]["will_exceed_cap"])
        self.assertIsNone(act["what_if"]["budget_remaining_before"])

    def test_overcap_core_value_triggers_not_replaced_by_mechanical_sell(self):
        holdings = [
            {"code": "CORE", "name": "核心指数C", "category": "a_core", "shares": 600, "cost": 600},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 400, "cost": 400},
        ]
        strategy = {
            "anchor_date": "2026-12-23",
            "funds": {
                "BND": {"role": "bond"},
                "CORE": {"role": "core_value", "max_weight": 0.5, "grid_budget": 0,
                         "triggers": [{"side": "buy", "kind": "nav_above", "nav": 0.95,
                                       "amount_yuan": 100, "label": "站上0.95买100"}]},
            },
        }
        db, cfg = self._env(holdings, strategy)
        snap = portfolio_snapshot(db, cfg)
        act = {s["code"]: s for s in build_strategies(db, cfg, snap, today=snap["date"])}["CORE"]
        self.assertEqual(act["action_kind"], "buy")
        self.assertAlmostEqual(act["amount_yuan"], 100.0, places=2)
        self.assertTrue(act["position_alert"]["over_cap"])
        self.assertNotEqual(act["action"], "超上限减仓")

    def test_sell_what_if_and_budget_release(self):
        holdings = [
            {"code": "ACT", "name": "主动优选C", "category": "a_satellite", "shares": 600, "cost": 600},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 400, "cost": 400},
        ]
        strategy = {
            "anchor_date": "2026-12-23",
            "funds": {
                "BND": {"role": "bond"},
                "ACT": {"role": "active", "max_weight": 0.5, "budget_yuan": 1000,
                        "triggers": [{"side": "sell", "kind": "nav_above", "nav": 0.95,
                                      "amount_yuan": 100, "label": "反弹减仓100"}]},
            },
        }
        db, cfg = self._env(holdings, strategy)
        snap = portfolio_snapshot(db, cfg)
        act = {s["code"]: s for s in build_strategies(db, cfg, snap, today=snap["date"])}["ACT"]
        self.assertEqual(act["action_kind"], "sell")
        self.assertAlmostEqual(act["amount_yuan"], 100.0, places=2)
        self.assertTrue(act["position_alert"]["over_cap"])
        self.assertAlmostEqual(act["position_alert"]["trim_amount_yuan"], 100.0, places=2)
        wi = act["what_if"]
        self.assertTrue(wi["actionable"])
        self.assertAlmostEqual(wi["weight_before"], 0.6, places=4)
        self.assertAlmostEqual(wi["weight_after"], 0.5, places=4)
        self.assertAlmostEqual(wi["budget_remaining_before"], 400.0, places=2)
        self.assertAlmostEqual(wi["budget_remaining_after"], 500.0, places=2)
        self.assertFalse(wi["will_exceed_cap"])

    def test_overcap_active_follows_plan_instead_of_mechanical_sell(self):
        holdings = [
            {"code": "ACT", "name": "主动优选C", "category": "a_satellite", "shares": 600, "cost": 600},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 400, "cost": 400},
        ]
        strategy = {
            "anchor_date": "2026-12-23",
            "funds": {
                "BND": {"role": "bond"},
                "ACT": {"role": "active", "max_weight": 0.5, "budget_yuan": 1000,
                        "buy_rule": "站上MA60并站稳5日后再考虑",
                        "sell_rule": "反弹到1.10先减100元",
                        "triggers": [{"side": "sell", "kind": "nav_above", "nav": 1.10,
                                      "amount_yuan": 100, "label": "反弹1.10减100"}]},
            },
        }
        db, cfg = self._env(holdings, strategy)
        snap = portfolio_snapshot(db, cfg)
        act = {s["code"]: s for s in build_strategies(db, cfg, snap, today=snap["date"])}["ACT"]
        # 超过 max_weight 只做仓位提醒，不覆盖单只基金自己的买卖计划
        self.assertEqual(act["action_kind"], "hold")
        self.assertEqual(act["action"], "按计划等待触发")
        self.assertEqual(act["amount_yuan"], 0.0)
        self.assertIn("单只基金计划", act["reason"])
        self.assertIn("1.1000", act["reason"])
        self.assertIn("不阻断本基金自身买卖计划", act["reason"])
        alert = act["position_alert"]
        self.assertTrue(alert["over_cap"])
        self.assertAlmostEqual(alert["trim_amount_yuan"], 100.0, places=2)
        self.assertIn("不等于立即卖出指令", alert["text"])
        self.assertIn("不阻断本基金自身", alert["text"])
        self.assertIn("还需上涨 10.00%", act["triggers"][0]["plan_text"])
        self.assertIn("卖出约 100.00 元", act["triggers"][0]["plan_text"])


class TestGridCapAlertOnly(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def _run(self, max_weight, global_cap=0.05):
        holdings = [
            {"code": "GRID", "name": "卫星联接C", "category": "a_satellite", "shares": 80, "cost": 80,
             "tracked_index": "SH000300"},
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 120, "cost": 120},
        ]
        strategy = {
            "anchor_date": "2026-12-23",
            "funds": {
                "BND": {"role": "bond"},
                "GRID": {"role": "grid", "grid_budget": 1000, "grid_step": 0.10, "max_weight": max_weight},
            },
        }
        db = make_env(
            self.tmp, holdings,
            [{"id": "position_cap", "enabled": True, "max_weight": global_cap},
             {"id": "grid", "enabled": True}],
            targets={"a_satellite": 0.6, "bond": 0.4}, strategy=strategy,
        )
        db.upsert_nav([
            ("GRID", "2026-12-23", 1.0, 1.0, 0.0),
            ("GRID", "2026-12-24", 0.88, 0.88, -0.12),
            ("BND", "2026-12-24", 1.0, 1.0, 0.0),
        ])
        cfg = load_config(self.tmp)
        self.snap = portfolio_snapshot(db, cfg)
        run_rules(db, cfg, "2026-12-24")
        all_signals = db.signals(date="2026-12-24")
        grid_signals = [s for s in all_signals if s["fund_code"] == "GRID" and s["rule_id"] == "grid"]
        cap_signals = [s for s in all_signals if s["fund_code"] == "GRID" and s["rule_id"] == "position_cap"]
        return db, grid_signals, cap_signals

    def test_grid_buy_not_blocked_or_truncated_by_spec_max_weight(self):
        db, signals, _ = self._run(max_weight=0.45)
        self.assertEqual(len(signals), 1)
        msg = signals[0]["message"]
        self.assertIn("触发第1档买入 200.00 元", msg)
        self.assertNotIn("受同基金合并上限", msg)
        state = db.get_state("strategy_grid", "GRID")
        self.assertEqual(state["open_levels"], [1])

    def test_grid_buy_not_blocked_when_over_global_cap_and_cap_only_alerts(self):
        db, signals, cap_signals = self._run(max_weight=0.37)
        self.assertEqual(len(signals), 1)
        self.assertIn("触发第1档买入 200.00 元", signals[0]["message"])
        state = db.get_state("strategy_grid", "GRID")
        self.assertEqual(state["open_levels"], [1])
        self.assertEqual(len(cap_signals), 1)
        self.assertIn("不等于减仓指令", cap_signals[0]["message"])
        self.assertIn("不阻断单只基金自身的买卖计划", cap_signals[0]["message"])


class TestBackup(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.holdings = [
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 100, "cost": 100},
        ]
        self.db = make_env(
            self.tmp, self.holdings, [{"id": "grid", "enabled": False}],
            strategy={"anchor_date": "2026-12-23", "funds": {"BND": {"role": "bond"}}},
        )
        self.db.upsert_nav([("BND", "2026-12-23", 1.0, 1.0, 0.0)])
        self.db.log_run("update", "2026-12-23", "ok", "before-backup")
        self.cfg = load_config(self.tmp)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def _make_backup(self) -> Path:
        out = self.tmp / "backup-test.zip"
        res = backup.create_backup(self.cfg, output=out, label="test")
        self.assertTrue(Path(res["path"]).exists())
        return out

    def test_create_and_inspect_backup_manifest(self):
        path = self._make_backup()
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
        self.assertIn("manifest.json", names)
        self.assertIn("data/fundmon.db", names)
        self.assertIn("config/funds.yaml", names)
        self.assertIn("config/strategy.yaml", names)
        self.assertIn("config/rules.yaml", names)
        self.assertIn("config/settings.yaml", names)
        info = backup.inspect_backup(path)
        self.assertEqual(info["format"], "fund-sentinel-backup")
        self.assertEqual(info["stats"]["nav"], 1)
        self.assertEqual(info["stats"]["run_log"], 1)
        self.assertEqual(info["label"], "test")
        for rel, meta in info["files"].items():
            self.assertIn(rel, names)
            self.assertRegex(meta["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreater(meta["size"], 0)
        # manifest 不含金额明细
        self.assertNotIn("BND", json.dumps(info, ensure_ascii=False))

    def test_restore_drill_restores_db_config_and_creates_safety_backup(self):
        path = self._make_backup()
        # 备份后修改数据库与配置
        self.db.upsert_nav([("BND", "2026-12-24", 9.9, 9.9, 0.0)])
        self.db.log_run("update", "2026-12-24", "ok", "after-backup")
        funds_path = self.tmp / "config" / "funds.yaml"
        funds_path.write_text(funds_path.read_text(encoding="utf-8") + "\n# mutated\n", encoding="utf-8")
        close_dbs()

        res = backup.restore_backup(path, self.cfg)
        self.assertTrue(res["pre_backup"] and Path(res["pre_backup"]).exists())
        self.assertIn("data/fundmon.db", res["restored"])
        self.assertIn("config/funds.yaml", res["restored"])
        self.assertNotIn("# mutated", funds_path.read_text(encoding="utf-8"))

        # 安全备份保留恢复前的状态
        safety_info = backup.inspect_backup(res["pre_backup"])
        self.assertEqual(safety_info["label"], "pre-restore")
        self.assertEqual(safety_info["stats"]["run_log"], 2)

        db2 = Database(self.cfg.db_path)
        try:
            rows = db2.conn.execute("SELECT date FROM nav WHERE code='BND'").fetchall()
            self.assertEqual([r[0] for r in rows], ["2026-12-23"])
            runs = db2.conn.execute("SELECT detail FROM run_log ORDER BY run_date").fetchall()
            self.assertEqual([r[0] for r in runs], ["before-backup"])
        finally:
            db2.close()

    def test_rejects_tampered_checksum_and_leaves_current_data(self):
        path = self._make_backup()
        # 篡改 rules.yaml 但不更新 manifest
        with zipfile.ZipFile(path) as zf:
            files = {n: zf.read(n) for n in zf.namelist()}
        # 等长替换一个字节：大小不变，只有 sha256 校验能发现
        self.assertIn(b"enabled", files["config/rules.yaml"])
        files["config/rules.yaml"] = files["config/rules.yaml"].replace(b"enabled", b"enablex", 1)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for n, data in files.items():
                zf.writestr(n, data)
        with self.assertRaises(backup.BackupError) as ctx:
            backup.inspect_backup(path)
        self.assertIn("校验和不匹配", str(ctx.exception))
        self.assertFalse((self.tmp / "backups").exists())

        self.db.upsert_nav([("BND", "2026-12-24", 9.9, 9.9, 0.0)])
        close_dbs()
        with self.assertRaises(backup.BackupError):
            backup.restore_backup(path, self.cfg)
        self.assertFalse((self.tmp / "backups").exists())  # 校验失败不创建安全备份
        db2 = Database(self.cfg.db_path)
        try:
            row = db2.conn.execute("SELECT unit FROM nav WHERE code='BND' AND date='2026-12-24'").fetchone()
            self.assertAlmostEqual(row[0], 9.9)
        finally:
            db2.close()

    def test_rejects_path_traversal_and_symlink_entries(self):
        bad = self.tmp / "bad.zip"
        valid = self._make_backup()
        with zipfile.ZipFile(valid) as zf:
            payload = {n: zf.read(n) for n in zf.namelist() if n != "manifest.json"}
            manifest = zf.read("manifest.json")
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("manifest.json", manifest)
            zf.writestr("../evil.txt", b"x")
            for n, data in payload.items():
                zf.writestr(n, data)
        with self.assertRaises(backup.BackupError) as ctx:
            backup.inspect_backup(bad)
        self.assertIn("不允许的路径", str(ctx.exception))

        link_zip = self.tmp / "link.zip"
        with zipfile.ZipFile(link_zip, "w") as zf:
            zf.writestr("manifest.json", manifest)
            info = zipfile.ZipInfo("config/link.yaml")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "target")
            zf.writestr("data/fundmon.db", payload["data/fundmon.db"])
        with self.assertRaises(backup.BackupError) as ctx:
            backup.inspect_backup(link_zip)
        self.assertIn("符号链接", str(ctx.exception))

    def test_rejects_wrong_format_and_missing_db(self):
        path = self._make_backup()
        with zipfile.ZipFile(path) as zf:
            files = {n: zf.read(n) for n in zf.namelist()}
        manifest = json.loads(files["manifest.json"])
        manifest["format"] = "other-app"
        files["manifest.json"] = json.dumps(manifest).encode("utf-8")
        wrong = self.tmp / "wrong.zip"
        with zipfile.ZipFile(wrong, "w") as zf:
            for n, data in files.items():
                zf.writestr(n, data)
        with self.assertRaises(backup.BackupError) as ctx:
            backup.inspect_backup(wrong)
        self.assertIn("不是基金哨兵备份文件", str(ctx.exception))

        empty = self.tmp / "empty.zip"
        with zipfile.ZipFile(empty, "w") as zf:
            zf.writestr("hello.txt", "hi")
        with self.assertRaises(backup.BackupError):
            backup.inspect_backup(empty)

    def test_restore_missing_archive_raises(self):
        with self.assertRaises(backup.BackupError) as ctx:
            backup.restore_backup(self.tmp / "nope.zip", self.cfg)
        self.assertIn("备份文件不存在", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()