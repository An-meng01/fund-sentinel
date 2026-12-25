"""v0.13 新增能力测试：基金详情页入口、路由壳与详情所需数据字段。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from backend.dashboard import build_dashboard_data, render_dashboard  # noqa: E402
from backend.config import load_config  # noqa: E402
from backend.strategy import _trigger_plan_text  # noqa: E402
from test_core import close_dbs, make_env  # noqa: E402


class TestFundDetailShell(unittest.TestCase):
    def test_rendered_page_contains_detail_shell_and_handlers(self):
        html = render_dashboard({"live": False})
        for marker in (
            'id="fundDetailPage"',
            'data-page="fund"',
            'id="fundDetailContent"',
            "function renderFundDetail",
            "function loadFundSparkline",
            "data-fd-overview",
            "'#/fund/'",
            "'/api/nav?code='",
            "查看基金详情",
            "单只基金投资规划",
            "fd-trigger-plan",
            "fd-cap-alert",
            "position_alert",
            "function movingAverage",
            "fd-trigger-line",
            "什么时候买 / 什么时候卖",
            "策略触发记录",
            "fundTriggerHistoryNote",
            "strategyEventHintHtml",
            "trigger-event-hint",
        ):
            self.assertIn(marker, html, marker)
        self.assertNotIn("__STYLE__", html)
        self.assertNotIn("__APP__", html)


class TestFundDetailData(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.holdings = [
            {"code": "EQ", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100,
             "tracked_index": "SH000300"},
        ]
        self.strategy = {
            "anchor_date": "2026-12-23",
            "funds": {
                "EQ": {
                    "role": "core_value",
                    "strategy": "测试策略名",
                    "profile": "测试画像",
                    "thesis": "测试持仓逻辑",
                    "indicators": ["观察指标A", "观察指标B"],
                    "buy_rule": "测试买入规则",
                    "sell_rule": "测试卖出规则",
                    "exit_rule": "测试退出规则",
                    "budget_yuan": 1000,
                    "max_weight": 0.5,
                    "triggers": [
                        {"side": "buy", "kind": "nav_below", "nav": 0.95, "amount_yuan": 100, "label": "回踩0.95"}
                    ],
                }
            },
        }
        self.db = make_env(
            self.tmp,
            self.holdings,
            [{"id": "grid", "enabled": False}],
            strategy=self.strategy,
        )
        self.db.upsert_nav([
            ("EQ", "2026-12-23", 1.0, 1.0, 0.0),
            ("EQ", "2026-12-22", 1.02, 1.02, 0.0),
        ])
        self.cfg = load_config(self.tmp)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def test_boot_contains_detail_fields_for_position(self):
        data = build_dashboard_data(self.db, self.cfg, include_nav=False)
        pos = next(p for p in data["positions"] if p["code"] == "EQ")
        strat = next(s for s in data["strategies"] if s["code"] == "EQ")
        self.assertEqual(pos["tracked_index"], "SH000300")
        self.assertEqual(strat["profile"], "测试画像")
        self.assertEqual(strat["thesis"], "测试持仓逻辑")
        self.assertEqual(strat["indicators"], ["观察指标A", "观察指标B"])
        self.assertEqual(strat["buy_rule"], "测试买入规则")
        self.assertEqual(strat["sell_rule"], "测试卖出规则")
        self.assertEqual(strat["exit_rule"], "测试退出规则")
        self.assertEqual(strat["strategy_name"], "测试策略名")
        self.assertIn("what_if", strat)
        self.assertEqual(len(strat["triggers"]), 1)
        self.assertEqual(strat["triggers"][0]["status"], "等待回落")
        plan = strat["triggers"][0]["plan_text"]
        self.assertIn("净值回落到 0.9500", plan)
        self.assertIn("还需下跌 5.00%", plan)
        self.assertIn("买入约 100.00 元", plan)

    def test_triggered_plan_text_uses_done_wording(self):
        sell_above = _trigger_plan_text({
            "side": "sell", "kind": "nav_above", "threshold_nav": 1.36, "current_nav": 1.367,
            "distance_pct": -0.0051, "triggered": True, "status": "已触发",
            "raw_amount_yuan": 300, "amount_yuan": 300,
        })
        self.assertIn("净值已站上 1.3600", sell_above)
        self.assertNotIn("还需下跌", sell_above)
        sell_below = _trigger_plan_text({
            "side": "sell", "kind": "nav_below", "threshold_nav": 0.93, "current_nav": 0.9227,
            "distance_pct": 0.0079, "triggered": True, "status": "已触发",
            "raw_amount_yuan": 218.18, "amount_yuan": 218.18,
        })
        self.assertIn("净值已跌破 0.9300", sell_below)
        self.assertNotIn("还需上涨", sell_below)


if __name__ == "__main__":
    unittest.main()