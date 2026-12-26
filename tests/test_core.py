"""基金哨兵核心逻辑测试（离线，不访问网络）。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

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


def make_env(tmp: Path, holdings: list[dict], rules: list[dict], targets: dict | None = None, strategy: dict | None = None) -> Database:
    """在临时目录搭一个最小可运行环境。"""
    import yaml

    _write(
        tmp / "config" / "settings.yaml",
        f"""
        paths:
          funds: config/funds.yaml
          rules: config/rules.yaml
          strategy: config/strategy.yaml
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
    if strategy is not None:
        (tmp / "config" / "strategy.yaml").write_text(yaml.safe_dump(strategy, allow_unicode=True), encoding="utf-8")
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

    def test_fund_type_classification(self):
        from backend.config import fund_type_info

        self.assertEqual(fund_type_info("兴全恒悦180天持有期债券A", "bond")[:2], ("bond", "债基"))
        self.assertEqual(fund_type_info("华安黄金ETF联接I", "gold")[:2], ("gold", "黄金/商品"))
        self.assertEqual(fund_type_info("易方达科创创业50联接A", "a_core")[:2], ("index", "指数基金"))
        self.assertEqual(fund_type_info("国泰海通中证1000指数增强C", "a_satellite"), ("index", "指数基金", "指数增强"))
        # tracked_index 只是估值代理，主动基金不能误判为指数基金
        self.assertEqual(fund_type_info("国联医疗健康精选混合C", "a_satellite")[:2], ("active", "主动基金"))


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

    def test_valuation_dca_uses_composite_score_and_only_core_role(self):
        holdings = [
            {"code": "C1", "name": "核心宽基C", "category": "a_core", "shares": 100, "cost": 100, "tracked_index": "SH000300"},
            {"code": "L1", "name": "限额纳指A", "category": "overseas", "shares": 100, "cost": 100, "tracked_index": "SH000300"},
        ]
        rules = [default_dca_rule([{"index": "SH000300", "fund": "C1"}, {"index": "SH000300", "fund": "L1"}])]
        strategy = {
            "limited_dca_codes": ["L1"],
            "funds": {"C1": {"role": "core_value"}, "L1": {"role": "dca_limited"}},
        }
        db = make_env(self.tmp, holdings, rules, targets={"a_core": 0.5, "overseas": 0.5}, strategy=strategy)
        self._nav(db, "C1", [("2026-12-23", 1.0)])
        self._nav(db, "L1", [("2026-12-23", 1.0)])
        db.upsert_index_eva(
            [{"index_code": "SH000300", "date": "2026-12-23", "name": "沪深300", "pe": 10.0, "pb": 1.0, "pe_pct": 0.05, "pb_pct": 0.45, "dividend_yield": 0.02, "eva_type": "low", "source": "test"}]
        )
        sig = [s for s in run_rules(db, load_config(self.tmp), "2026-12-23") if s["rule_id"] == "valuation_dca"]
        # 综合分 = (0.05 + 0.45)/2 = 0.25 < 0.30 → 1.5x；限额基金即使绑定同指数也不产生估值信号
        self.assertEqual([s["fund_code"] for s in sig], ["C1"])
        self.assertEqual(sig[0]["action"], "dca_1.5x")
        self.assertIn("综合分 25%", sig[0]["message"])

    def test_grid_state_machine_anchor_and_rebase(self):
        holdings = [
            {"code": "G1", "name": "网格联接C", "category": "a_satellite", "shares": 100, "cost": 100, "tracked_index": "SH000300"},
        ]
        strategy = {
            "anchor_date": "2026-12-23",
            "review_days": 30,
            "funds": {"G1": {"role": "grid", "grid_budget": 1000, "grid_step": 0.10}},
        }
        db = make_env(self.tmp, holdings, [{"id": "grid", "enabled": True}], targets={"a_satellite": 1.0}, strategy=strategy)
        cfg = load_config(self.tmp)
        self._nav(db, "G1", [("2026-12-22", 1.0), ("2026-12-23", 1.0)])
        self.assertEqual([s for s in run_rules(db, cfg, "2026-12-23") if s["rule_id"] == "grid"], [])
        st = db.get_state("strategy_grid", "G1")
        self.assertEqual(st["anchor"], 1.0)
        self.assertEqual(st["step"], 0.1)

        self._nav(db, "G1", [("2026-12-24", 0.89)])   # 第1档 0.90 跌破
        s1 = [s for s in run_rules(db, cfg, "2026-12-24") if s["rule_id"] == "grid"]
        self.assertEqual([s["action"] for s in s1], ["grid_buy_l1"])
        self.assertIn("200.00 元", s1[0]["message"])

        self._nav(db, "G1", [("2026-12-25", 0.79)])   # 第2档 0.80 跌破
        s2 = [s for s in run_rules(db, cfg, "2026-12-25") if s["rule_id"] == "grid"]
        self.assertEqual([s["action"] for s in s2], ["grid_buy_l2"])
        self.assertIn("300.00 元", s2[0]["message"])

        self._nav(db, "G1", [("2026-12-26", 0.92)])   # 回到第2档卖出线 0.90 上方 → 卖第2档
        s3 = [s for s in run_rules(db, cfg, "2026-12-26") if s["rule_id"] == "grid"]
        self.assertEqual([s["action"] for s in s3], ["grid_sell_l2"])
        self.assertEqual(db.get_state("strategy_grid", "G1")["open_levels"], [1])

        self._nav(db, "G1", [("2026-12-27", 1.01)])   # 回到锚点上方 → 卖第1档
        s4 = [s for s in run_rules(db, cfg, "2026-12-27") if s["rule_id"] == "grid"]
        self.assertEqual([s["action"] for s in s4], ["grid_sell_l1"])
        self.assertEqual(db.get_state("strategy_grid", "G1")["open_levels"], [])

        # 满 30 天后：先给下跌净值，禁止重设锚点
        self._nav(db, "G1", [("2027-01-25", 0.90)])
        run_rules(db, cfg, "2027-01-25")
        self.assertEqual(db.get_state("strategy_grid", "G1")["anchor"], 1.0)
        # 回到锚点+0.5s 上方（1.05）才允许上移，并记录历史
        self._nav(db, "G1", [("2027-01-26", 1.06)])
        s5 = [s for s in run_rules(db, cfg, "2027-01-26") if s["rule_id"] == "grid"]
        self.assertEqual([s["action"] for s in s5], ["grid_rebase"])
        st2 = db.get_state("strategy_grid", "G1")
        self.assertEqual(st2["anchor"], 1.06)
        self.assertEqual(len(st2["history"]), 2)

    def test_active_review_never_tells_you_to_buy_the_dip(self):
        holdings = [
            {"code": "A1", "name": "主动混合C", "category": "a_satellite", "shares": 100, "cost": 200},
        ]
        rule = {"id": "active_review", "enabled": True, "cooldown_days": 30, "review_drawdown": -0.25}
        strategy = {"funds": {"A1": {"role": "active", "max_weight": 1.0}}}
        db = make_env(self.tmp, holdings, [rule], targets={"a_satellite": 1.0}, strategy=strategy)
        self._nav(db, "A1", [("2026-12-13", 2.0), ("2026-12-23", 1.4)])  # 回撤 -30%
        sig = [s for s in run_rules(db, load_config(self.tmp), "2026-12-23") if s["rule_id"] == "active_review"]
        self.assertEqual([s["action"] for s in sig], ["active_review_drawdown"])
        self.assertIn("不追加网格", sig[0]["message"])

    def test_position_cap_groups_a_and_c_share_classes(self):
        holdings = [
            {"code": "B1", "name": "债基", "category": "bond", "shares": 1, "cost": 100},
            {"code": "A1", "name": "测试基金A", "category": "a_satellite", "shares": 100, "cost": 100},
            {"code": "C1", "name": "测试基金C", "category": "a_satellite", "shares": 100, "cost": 100},
        ]
        rule = {"id": "position_cap", "enabled": True, "cooldown_days": 30, "max_weight": 0.08, "exclude_categories": ["bond"]}
        db = make_env(self.tmp, holdings, [rule], targets={"bond": 1.0})
        self._nav(db, "B1", [("2026-12-23", 900.0)])
        self._nav(db, "A1", [("2026-12-23", 1.0)])
        self._nav(db, "C1", [("2026-12-23", 1.0)])
        # 单只各 100 元 / 总 1100 ≈ 9.1%；合并同基金 200 元 ≈ 18.2%，只应提示一次
        sig = [s for s in run_rules(db, load_config(self.tmp), "2026-12-23") if s["rule_id"] == "position_cap"]
        self.assertEqual(len(sig), 1)
        self.assertIn("测试基金A", sig[0]["message"])
        self.assertIn("测试基金C", sig[0]["message"])
        self.assertIn("18.2%", sig[0]["message"])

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
        for needle in ["账户概览", "今日信号", "定投计划", "资产配置 vs 目标", "估值定投倍数", "逐只策略建议", "持仓明细", "指数估值低位雷达", "测试免责声明", "沪深300", "定投 1.5x"]:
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
        self.assertEqual(rule_name("grid"), "慢网格")
        self.assertEqual(rule_name("active_review"), "主动基金复核")
        self.assertEqual(rule_name("unknown_rule"), "unknown_rule")
        self.assertEqual(action_label("dca_1.5x"), "定投 1.5x")
        self.assertEqual(action_label("take_profit_t1"), "分批止盈（第 1 档）")
        self.assertEqual(action_label("take_profit_t2"), "分批止盈（第 2 档）")
        self.assertEqual(action_label("grid_buy_l2"), "网格买入（第 2 档）")
        self.assertEqual(action_label("grid_sell_l1"), "网格反弹卖出（第 1 档）")
        self.assertEqual(action_label("rebalance_buy"), "买入/补仓")
        self.assertEqual(action_label("rebalance_sell"), "减仓/停止加仓")
        self.assertEqual(action_label("position_cap"), "仓位上限")
        self.assertEqual(action_label("active_review_drawdown"), "回撤复核（不补仓）")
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


    def test_dca_plan_http_flow(self):
        import json
        import threading
        import urllib.error
        import urllib.request
        from datetime import date
        from http.server import ThreadingHTTPServer

        from backend.web import make_handler

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.tmp))
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{port}"
        today = date.today().isoformat()
        try:
            def req_json(path, method="GET", payload=None):
                data = None if payload is None else json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
                with urllib.request.urlopen(req, timeout=20) as r:
                    return json.loads(r.read())

            self.assertEqual(req_json("/api/dca-plans")["plans"], [])
            created = req_json("/api/dca-plans", "POST", {
                "code": "000001", "amount": 100, "frequency": "daily",
                "start_date": today, "note": "HTTP 测试定投",
            })
            self.assertTrue(created["ok"])
            pid = created["plan"]["id"]
            self.assertEqual(created["plan"]["active_from"], (date.fromordinal(date.fromisoformat(today).toordinal() + 1)).isoformat())
            self.assertEqual(len(req_json("/api/dca-plans")["plans"]), 1)
            self.assertTrue((self.tmp / "reports" / "dashboard.html").exists())

            patched = req_json(f"/api/dca-plans/{pid}", "PATCH", {"amount": 150, "enabled": False})
            self.assertTrue(patched["ok"])
            self.assertEqual(patched["plan"]["amount"], 150.0)
            self.assertFalse(patched["plan"]["enabled"])

            # 重复启用合法；再次创建同基金启用计划 → 400
            patched2 = req_json(f"/api/dca-plans/{pid}", "PATCH", {"enabled": True})
            self.assertTrue(patched2["plan"]["enabled"])
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                req_json("/api/dca-plans", "POST", {
                    "code": "000001", "amount": 50, "frequency": "daily", "start_date": today,
                })
            self.assertEqual(ctx.exception.code, 400)
            self.assertIn("已有启用中的定投计划", json.loads(ctx.exception.read())["message"])

            deleted = req_json(f"/api/dca-plans/{pid}", "DELETE")
            self.assertTrue(deleted["ok"])
            self.assertFalse(deleted["plan"]["enabled"])
            ov = req_json("/api/overview")
            self.assertEqual(len(ov["data"]["dca_plans"]), 1)
            self.assertFalse(ov["data"]["dca_plans"][0]["enabled"])
            self.assertIn("strategies", ov["data"])
            self.assertIn("strategy_summary", ov["data"])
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


class TestDca(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        holdings = [
            {"code": "L1", "name": "摩根纳指100A", "category": "overseas", "shares": 100, "cost": 100, "tracked_index": "NDX"},
        ]
        self.db = make_env(
            self.tmp,
            holdings,
            [],
            targets={"overseas": 1.0},
            strategy={"limited_dca_codes": ["L1"], "funds": {"L1": {"role": "dca_limited"}}},
        )
        # 交易日历：12/24 周四、12/25 周五、12/26 周六（异常样本，验证周末跳过）、12/28 周一、12/29 周二、12/30 周三、12/31 周四
        self.db.upsert_nav(
            [("L1", d, 1.0, 1.0, 0.0) for d in
             ("2026-12-24", "2026-12-25", "2026-12-26", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31")]
        )
        self.cfg = load_config(self.tmp)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def test_create_and_auto_apply_is_idempotent_and_skips_weekends(self):
        from backend import dca
        from backend.calc import portfolio_snapshot

        created = dca.create_plan(
            self.db,
            self.cfg,
            {"code": "L1", "amount": 100, "frequency": "daily", "start_date": "2026-12-24", "note": "每日最大额度"},
            today="2026-12-24",
        )["plan"]
        self.assertEqual(created["active_from"], "2026-12-25")  # 登记当天不自动补写
        self.assertTrue(created["enabled"])

        r1 = dca.apply_due_plans(self.db, self.cfg, today="2026-12-29")
        self.assertEqual([x["date"] for x in r1["created"]], ["2026-12-25", "2026-12-28", "2026-12-29"])
        self.assertEqual(r1["amount"], 300.0)
        # 重复执行不重复写入
        r2 = dca.apply_due_plans(self.db, self.cfg, today="2026-12-29")
        self.assertEqual(r2["created"], [])
        self.assertEqual(len(self.db.txns()), 3)
        txns = self.db.txns()
        self.assertTrue(all(t["kind"] == "buy" and t["shares"] == 0 for t in txns))
        self.assertTrue(all("定投计划#1" in t["note"] for t in txns))

        with patch("backend.ledger._today_str", return_value="2026-12-25"):
            snap = portfolio_snapshot(self.db, self.cfg)
        p = [x for x in snap["positions"] if x.holding.code == "L1"][0]
        self.assertEqual(p.holding.in_transit, 300.0)
        self.assertEqual(p.holding.cost, 400.0)
        self.assertEqual(snap["total_value"], 400.0)

        # 修改额度 + 暂停 + 恢复：暂停期间不补写，恢复后从下一天起按新额度执行
        dca.update_plan(self.db, self.cfg, created["id"], {"amount": 200}, today="2026-12-29")
        paused = dca.update_plan(self.db, self.cfg, created["id"], {"enabled": False}, today="2026-12-29")["plan"]
        self.assertFalse(paused["enabled"])
        self.assertEqual(dca.apply_due_plans(self.db, self.cfg, today="2026-12-30")["created"], [])
        resumed = dca.update_plan(self.db, self.cfg, created["id"], {"enabled": True}, today="2026-12-30")["plan"]
        self.assertEqual(resumed["active_from"], "2026-12-31")
        r3 = dca.apply_due_plans(self.db, self.cfg, today="2026-12-31")
        self.assertEqual([(x["date"], x["amount"]) for x in r3["created"]], [("2026-12-31", 200.0)])
        self.assertEqual(len(self.db.txns()), 4)

    def test_validation_and_disable_keeps_history(self):
        from backend import dca
        from backend.dca import DcaError

        base = {"code": "L1", "amount": 100, "frequency": "daily", "start_date": "2026-12-24"}
        bad = [
            {**base, "code": "999999"},
            {**base, "amount": 0},
            {**base, "amount": -5},
            {**base, "amount": "abc"},
            {**base, "start_date": "2026-12-23"},
            {**base, "start_date": "2026-13-01"},
            {**base, "frequency": "weekly"},
            {**base, "frequency": "monthly"},
            {**base, "frequency": "bogus"},
            {**base, "end_date": "2026-12-20"},
            {**base, "note": "x" * 201},
        ]
        for payload in bad:
            with self.subTest(payload=payload):
                with self.assertRaises(DcaError):
                    dca.create_plan(self.db, self.cfg, payload, today="2026-12-24")
        plan = dca.create_plan(self.db, self.cfg, base, today="2026-12-24")["plan"]
        with self.assertRaises(DcaError) as ctx:
            dca.create_plan(self.db, self.cfg, {**base, "amount": 50}, today="2026-12-24")
        self.assertIn("已有启用中的定投计划", str(ctx.exception))
        dca.apply_due_plans(self.db, self.cfg, today="2026-12-25")
        disabled = dca.disable_plan(self.db, self.cfg, plan["id"])["plan"]
        self.assertFalse(disabled["enabled"])
        self.assertEqual(disabled["exec_count"], 1)       # 历史流水保留
        self.assertEqual(disabled["invested_amount"], 100.0)
        with self.assertRaises(DcaError):
            dca.disable_plan(self.db, self.cfg, plan["id"])
        with self.assertRaises(DcaError):
            dca.update_plan(self.db, self.cfg, plan["id"], {}, today="2026-12-25")

    def test_weekly_and_monthly_schedule(self):
        from backend import dca

        # 2026-12-25 是周五；每周五执行
        weekly = dca.create_plan(
            self.db,
            self.cfg,
            {"code": "L1", "amount": 50, "frequency": "weekly", "day_of_week": 4, "start_date": "2026-12-24"},
            today="2026-12-24",
        )["plan"]
        r = dca.apply_due_plans(self.db, self.cfg, today="2026-12-31")
        self.assertEqual([x["date"] for x in r["created"]], ["2026-12-25"])
        dca.update_plan(self.db, self.cfg, weekly["id"], {"enabled": False}, today="2026-12-31")
        # 每月 28 日（12/28 是周一）
        monthly = dca.create_plan(
            self.db,
            self.cfg,
            {"code": "L1", "amount": 80, "frequency": "monthly", "day_of_month": 28, "start_date": "2026-12-24"},
            today="2026-12-24",
        )["plan"]
        self.assertTrue(monthly["enabled"])
        r2 = dca.apply_due_plans(self.db, self.cfg, today="2026-12-31")
        self.assertEqual([(x["date"], x["amount"]) for x in r2["created"]], [("2026-12-28", 80.0)])


class TestStrategy(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.holdings = [
            {"code": "BND", "name": "债基A", "category": "bond", "shares": 100, "cost": 100},
            {"code": "CORE", "name": "核心宽基C", "category": "a_core", "shares": 100, "cost": 100, "tracked_index": "SH000300"},
            {"code": "GRID", "name": "卫星联接C", "category": "a_satellite", "shares": 100, "cost": 100, "tracked_index": "SH000300"},
            {"code": "LIMIT", "name": "摩根纳指100A", "category": "overseas", "shares": 100, "cost": 100, "tracked_index": "NDX"},
            {"code": "ACT", "name": "主动混合C", "category": "a_satellite", "shares": 100, "cost": 100},
            {"code": "WATCH", "name": "迷你C", "category": "a_satellite", "shares": 100, "cost": 100},
        ]
        self.strategy = {
            "anchor_date": "2026-12-23",
            "review_days": 180,
            "risk_budget": 0.015,
            "limited_dca_codes": ["LIMIT"],
            "funds": {
                "BND": {"role": "bond"},
                "CORE": {"role": "core_value", "grid_budget": 1000, "grid_step": 0.10},
                "GRID": {"role": "grid", "grid_budget": 1000, "grid_step": 0.10},
                "LIMIT": {"role": "dca_limited"},
                "ACT": {"role": "active", "max_weight": 0.5},
                "WATCH": {"role": "watch"},
            },
        }
        self.db = make_env(
            self.tmp,
            self.holdings,
            [{"id": "grid", "enabled": True}],
            targets={"bond": 0.2, "a_core": 0.15, "a_satellite": 0.5, "overseas": 0.15},
            strategy=self.strategy,
        )
        self.db.upsert_nav([(h["code"], "2026-12-23", 1.0, 1.0, 0.0) for h in self.holdings])
        self.cfg = load_config(self.tmp)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def test_roles_grid_amounts_yuan_and_dca_not_grid(self):
        from backend import dca
        from backend.calc import portfolio_snapshot
        from backend.strategy import build_strategies, strategy_summary

        dca.create_plan(
            self.db,
            self.cfg,
            {"code": "LIMIT", "amount": 50, "frequency": "daily", "start_date": "2026-12-24"},
            today="2026-12-23",
        )
        snap = portfolio_snapshot(self.db, self.cfg)
        out = {s["code"]: s for s in build_strategies(self.db, self.cfg, snap)}
        self.assertEqual(out["BND"]["role"], "bond")
        self.assertEqual(out["BND"]["action_kind"], "hold")
        self.assertEqual(out["ACT"]["role"], "active")
        self.assertEqual(out["WATCH"]["action_kind"], "review")
        self.assertEqual(out["WATCH"]["amount_yuan"], 100.0)

        limit = out["LIMIT"]
        self.assertEqual(limit["role"], "dca_limited")
        self.assertEqual(limit["action_kind"], "dca")
        self.assertEqual(limit["action"], "每日定投")
        self.assertEqual(limit["amount_yuan"], 50.0)
        self.assertEqual(limit["amount_pct"], round(50.0 / 600.0, 6))
        self.assertEqual(limit["levels"], [])
        self.assertIsNone(limit["anchor"])
        self.assertIn("不做网格", limit["reason"])

        grid = out["GRID"]
        self.assertEqual(grid["role"], "grid")
        self.assertEqual(grid["anchor"]["p0"], 1.0)
        self.assertEqual(grid["anchor"]["step"], 0.10)
        self.assertEqual([l["nav"] for l in grid["levels"]], [0.9, 0.8, 0.7])
        self.assertEqual([l["sell_nav"] for l in grid["levels"]], [1.0, 0.9, 0.8])
        self.assertEqual(grid["grid_open_levels"], [])
        self.assertEqual([l["amount_yuan"] for l in grid["levels"]], [200.0, 300.0, 500.0])
        self.assertEqual(grid["levels"][0]["amount_pct"], round(200.0 / 600.0, 6))
        self.assertEqual(grid["action_kind"], "hold")

        summ = strategy_summary(list(out.values()))
        self.assertEqual(summ["counts"]["dca"], 1)
        self.assertEqual(summ["counts"]["review"], 1)
        self.assertEqual(summ["suggested_sell_yuan"], 0.0)

    def test_grid_trigger_advice_shows_yuan_and_pct(self):
        from backend.calc import portfolio_snapshot
        from backend.strategy import build_strategies

        self.db.upsert_nav([("GRID", "2026-12-24", 0.89, 0.89, -0.11)])
        snap = portfolio_snapshot(self.db, self.cfg)
        out = {s["code"]: s for s in build_strategies(self.db, self.cfg, snap)}
        grid = out["GRID"]
        self.assertEqual(grid["action_kind"], "buy")
        self.assertEqual(grid["action"], "第1档买入")
        self.assertEqual(grid["amount_yuan"], 200.0)
        # 总市值 = 500 + 89 = 589
        self.assertEqual(grid["amount_pct"], round(200.0 / 589.0, 6))
        self.assertEqual(grid["levels"][0]["status"], "已进入")
        self.assertEqual(grid["levels"][1]["status"], "等待")

    def test_limited_dca_gets_no_grid_even_if_budget_configured(self):
        from backend.calc import portfolio_snapshot
        from backend.strategy import build_strategies

        # 即使误配 grid_budget，dca_limited 也绝不生成网格档位
        cfg = load_config(self.tmp)
        cfg.strategy["funds"]["LIMIT"]["grid_budget"] = 9999
        snap = portfolio_snapshot(self.db, cfg)
        out = {s["code"]: s for s in build_strategies(self.db, cfg, snap)}
        self.assertEqual(out["LIMIT"]["levels"], [])
        self.assertEqual(out["LIMIT"]["grid_budget"], 0.0)

    def test_custom_nav_trigger_budget_and_category_overweight_do_not_freeze(self):
        from backend.calc import portfolio_snapshot
        from backend.strategy import build_strategies

        # 即使所在大类超配，单只基金的自定义触发仍应正常给出建议
        self.cfg.funds["category_targets"]["a_satellite"] = 0.05
        spec = self.cfg.strategy["funds"]["ACT"]
        spec.update({
            "strategy": "active", "profile": "测试主动基金", "thesis": "测试逻辑",
            "indicators": ["看 MA60"], "budget_yuan": 300,
            "triggers": [{"side": "buy", "kind": "nav_above", "nav": 1.05, "amount_yuan": 100, "label": "站上1.05"}],
            "sell_rule": "不用网格", "exit_rule": "逻辑破坏退出",
        })
        self.db.upsert_nav([
            ("ACT", "2026-12-22", 1.0, 1.0, 0.0),
            ("ACT", "2026-12-23", 1.0, 1.0, 0.0),
            ("ACT", "2026-12-24", 1.08, 1.08, 0.08),
        ])
        snap = portfolio_snapshot(self.db, self.cfg)
        out = {s["code"]: s for s in build_strategies(self.db, self.cfg, snap, today=snap["date"])}
        act = out["ACT"]
        self.assertEqual(act["action_kind"], "buy")
        self.assertAlmostEqual(act["amount_yuan"], 100.0)
        self.assertEqual(act["profile"], "测试主动基金")
        self.assertEqual(act["thesis"], "测试逻辑")
        self.assertEqual(act["exit_rule"], "逻辑破坏退出")
        self.assertAlmostEqual(act["strategy_budget_yuan"], 300.0)
        self.assertAlmostEqual(act["budget_used_yuan"], 100.0)
        self.assertAlmostEqual(act["budget_remaining_yuan"], 200.0)
        self.assertTrue(act["triggers"][0]["triggered"])
        # 次日继续在上方，不应重复发出穿越信号
        self.db.upsert_nav([("ACT", "2026-12-25", 1.09, 1.09, 0.01)])
        snap2 = portfolio_snapshot(self.db, self.cfg)
        out2 = {s["code"]: s for s in build_strategies(self.db, self.cfg, snap2, today=snap2["date"])}
        self.assertFalse(out2["ACT"]["triggers"][0]["triggered"])
        self.assertIn("已站上", out2["ACT"]["triggers"][0]["status"])

    def test_grid_not_blocked_by_category_overweight(self):
        from backend.calc import portfolio_snapshot
        from backend.strategy import build_strategies

        self.cfg.funds["category_targets"]["a_satellite"] = 0.05
        self.db.upsert_nav([("GRID", "2026-12-24", 0.89, 0.89, -0.11)])
        snap = portfolio_snapshot(self.db, self.cfg)
        out = {s["code"]: s for s in build_strategies(self.db, self.cfg, snap, today=snap["date"])}
        self.assertEqual(out["GRID"]["action_kind"], "buy")
        self.assertIn("第1档", out["GRID"]["action"])
        run_rules(self.db, self.cfg, "2026-12-24")
        sig = [s for s in self.db.signals(date="2026-12-24") if s["fund_code"] == "GRID" and s["rule_id"] == "grid"]
        self.assertTrue(sig, "大类超配不应阻断网格规则")

    def test_config_validation_rejects_bad_custom_trigger(self):
        import yaml

        from backend.config import ConfigError

        path = self.tmp / "config" / "strategy.yaml"
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        doc["funds"]["GRID"]["triggers"] = [{"side": "buy", "kind": "nav_below", "amount_yuan": 100}]
        path.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.tmp)
        doc["funds"]["GRID"]["triggers"] = [{"side": "sell", "kind": "nav_above", "nav": 1.2}]
        path.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.tmp)
        doc["funds"]["GRID"]["triggers"] = [{"side": "buy", "kind": "ma_above", "ma": 20, "amount_yuan": 100, "days": 5}]
        path.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
        self.assertEqual(load_config(self.tmp).strategy["funds"]["GRID"]["triggers"][0]["ma"], 20)

    def test_manual_anchor_reset_has_same_protection(self):
        from backend.calc import portfolio_snapshot
        from backend.strategy import StrategyError, reset_grid_anchor, build_strategies

        snap = portfolio_snapshot(self.db, self.cfg)
        self.db.upsert_nav([("GRID", "2026-12-24", 0.89, 0.89, -0.11)])
        run_rules(self.db, self.cfg, "2026-12-23")
        h = self.cfg.holding_map()["GRID"]
        with self.assertRaises(StrategyError) as ctx:
            reset_grid_anchor(self.db, self.cfg, h)
        self.assertIn("下跌中禁止", str(ctx.exception))
        self.db.upsert_nav([("GRID", "2026-12-25", 1.06, 1.06, 0.16)])
        r = reset_grid_anchor(self.db, self.cfg, h)
        self.assertEqual(r["old_anchor"], 1.0)
        self.assertEqual(r["new_anchor"], 1.06)
        out = {s["code"]: s for s in build_strategies(self.db, self.cfg, portfolio_snapshot(self.db, self.cfg))}
        self.assertEqual(out["GRID"]["anchor"]["p0"], 1.06)
        self.assertGreaterEqual(len(out["GRID"]["anchor"]["history"]), 2)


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

    def _eff(self, today: str | None = None) -> dict:
        from backend.ledger import effective_holdings

        return {h.code: h for h in effective_holdings(self.db, self.cfg, today=today)}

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
        buy_txn = next(t for t in txns if t["code"] == "000001" and t["kind"] == "buy" and t["amount"] == 100.0)
        self.assertFalse(buy_txn["pending"])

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

    def test_auto_confirm_prior_day_buy_and_today_stays_pending(self):
        from backend.ledger import add_transaction, list_transactions

        # 12-23 买入，12-24 回看：按 12-23 净值 1.2 自动确认 100 份
        r = add_transaction(
            self.db, self.cfg,
            {"code": "000001", "kind": "buy", "date": "2026-12-23", "amount": 120},
            today="2026-12-24",
        )
        t = r["transaction"]
        self.assertFalse(t["pending"])
        self.assertTrue(t["auto_confirmed"])
        self.assertEqual(t["confirm_nav_date"], "2026-12-23")
        self.assertAlmostEqual(t["confirm_nav"], 1.2)
        self.assertAlmostEqual(t["shares"], 100.0)
        self.assertEqual(r["holding"], {"code": "000001", "shares": 200.0, "cost": 220.0, "in_transit": 0.0})

        # 12-24 当天买入：即使已有当日净值也必须保持在途
        r = add_transaction(
            self.db, self.cfg,
            {"code": "000001", "kind": "buy", "date": "2026-12-24", "amount": 60},
            today="2026-12-24",
        )
        self.assertTrue(r["transaction"]["pending"])
        self.assertEqual(r["transaction"]["shares"], 0.0)
        self.assertEqual(r["holding"], {"code": "000001", "shares": 200.0, "cost": 280.0, "in_transit": 60.0})

        # 次日但 12-24 净值未更新：继续在途，不会拿旧净值乱确认
        eff = self._eff(today="2026-12-25")["000001"]
        self.assertEqual((eff.shares, eff.cost, eff.in_transit), (200.0, 280.0, 60.0))

        # 12-24 净值入库后再按 12-24 净值 1.5 自动确认 40 份
        self.db.upsert_nav([("000001", "2026-12-24", 1.5, 1.5, 0.0)])
        eff = self._eff(today="2026-12-25")["000001"]
        self.assertEqual((eff.shares, eff.cost, eff.in_transit), (240.0, 280.0, 0.0))
        txns = list_transactions(self.db, self.cfg, limit=None, today="2026-12-25")
        today_buy = next(x for x in txns if x["date"] == "2026-12-24" and x["kind"] == "buy")
        self.assertFalse(today_buy["pending"])
        self.assertTrue(today_buy["auto_confirmed"])
        self.assertEqual(today_buy["confirm_nav_date"], "2026-12-24")
        self.assertAlmostEqual(today_buy["shares"], 40.0)

    def test_auto_confirm_trading_day_fallback_and_fee_rate(self):
        from backend.ledger import add_transaction

        # 12-20 是周日，下一交易日 12-23 净值 1.0；费率 0.15% 按外扣法
        r = add_transaction(
            self.db, self.cfg,
            {"code": "000002", "kind": "buy", "date": "2026-12-20", "amount": 100, "fee_rate": 0.0015},
            today="2026-12-24",
        )
        t = r["transaction"]
        expected_shares = round(100 / 1.0015 / 1.0, 4)
        self.assertTrue(t["auto_confirmed"])
        self.assertFalse(t["pending"])
        self.assertEqual(t["confirm_nav_date"], "2026-12-23")
        self.assertAlmostEqual(t["shares"], expected_shares, places=4)
        self.assertAlmostEqual(t["fee"], 0.15, places=2)
        # 原有期初在途 50 保留；成本含实付 100
        self.assertEqual(r["holding"], {"code": "000002", "shares": expected_shares, "cost": 150.0, "in_transit": 50.0})

    def test_manual_confirm_overrides_auto_without_double_count(self):
        from backend.ledger import add_transaction, list_transactions

        add_transaction(
            self.db, self.cfg,
            {"code": "000001", "kind": "buy", "date": "2026-12-23", "amount": 100},
            today="2026-12-24",
        )
        # 用实际到账份额 80 手动确认，应覆盖自动确认（而不是自动 83.3333 + 手动 80 双算）
        r = add_transaction(
            self.db, self.cfg,
            {"code": "000001", "kind": "confirm", "date": "2026-12-24", "amount": 100, "shares": 80},
            today="2026-12-24",
        )
        self.assertEqual(r["holding"], {"code": "000001", "shares": 180.0, "cost": 200.0, "in_transit": 0.0})
        txns = list_transactions(self.db, self.cfg, limit=None, today="2026-12-24")
        buy = next(x for x in txns if x["kind"] == "buy")
        confirm = next(x for x in txns if x["kind"] == "confirm")
        self.assertFalse(buy["pending"])
        self.assertFalse(buy["auto_confirmed"])
        self.assertFalse(confirm["pending"])
        self.assertAlmostEqual(confirm["shares"], 80.0)
        self.assertEqual(self._eff(today="2026-12-24")["000001"].shares, 180.0)

    def test_fee_rate_column_migration_preserves_rows(self):
        import sqlite3

        legacy = self.tmp / "legacy.db"
        conn = sqlite3.connect(str(legacy))
        conn.executescript(
            """
            CREATE TABLE txn (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL, code TEXT NOT NULL, kind TEXT NOT NULL,
                amount REAL NOT NULL DEFAULT 0, shares REAL NOT NULL DEFAULT 0,
                price REAL, note TEXT NOT NULL DEFAULT '',
                voided INTEGER NOT NULL DEFAULT 0, voided_at TEXT, created_at TEXT NOT NULL
            );
            INSERT INTO txn(date,code,kind,amount,shares,price,note,voided,created_at)
            VALUES('2026-12-23','000001','buy',50,0,NULL,'legacy',0,'2026-12-23 10:00:00');
            """
        )
        conn.commit()
        conn.close()
        db = Database(legacy)
        try:
            cols = {r["name"] for r in db.conn.execute("PRAGMA table_info(txn)").fetchall()}
            self.assertIn("fee_rate", cols)
            row = db.conn.execute("SELECT amount, fee_rate FROM txn WHERE note='legacy'").fetchone()
            self.assertEqual(row["amount"], 50.0)
            self.assertEqual(row["fee_rate"], 0.0)
        finally:
            db.close()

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
            {**base, "fee_rate": -0.001},
            {**base, "fee_rate": 1.0},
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


class TestAuditRegressions(unittest.TestCase):
    """2026-12-24 技术审计中确认的 P0/P1/P2 缺陷回归测试。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._dbs: list[Database] = []

    def tearDown(self):
        for db in self._dbs:
            try:
                db.close()
            except Exception:
                pass
        close_dbs()
        self._tmp.cleanup()

    def _env(self, holdings, rules, targets=None, strategy=None) -> tuple[Database, object]:
        db = make_env(self.tmp, holdings, rules, targets=targets, strategy=strategy)
        self._dbs.append(db)
        return db, load_config(self.tmp)

    def test_grid_blocked_buy_does_not_leave_ghost_sell(self):
        holdings = [{"code": "G1", "name": "核心网格", "category": "a_core", "shares": 100, "cost": 100, "tracked_index": "SH000300"}]
        strategy = {"review_days": 30, "funds": {"G1": {"role": "core_value", "grid_budget": 1000, "grid_step": 0.10}}}
        db, cfg = self._env(holdings, [{"id": "grid", "enabled": True}], targets={"a_core": 1.0}, strategy=strategy)
        db.upsert_nav([("G1", "2026-12-22", 1.0, 1.0, 0.0), ("G1", "2026-12-23", 1.0, 1.0, 0.0)])
        db.upsert_index_eva([{"index_code": "SH000300", "date": "2026-12-23", "name": "沪深300", "pe": 20.0, "pb": 3.0,
                              "pe_pct": 0.90, "pb_pct": 0.90, "dividend_yield": 0.02, "eva_type": "high", "source": "test"}])
        run_rules(db, cfg, "2026-12-23")
        db.upsert_nav([("G1", "2026-12-24", 0.89, 0.89, -0.11)])
        sig = [s for s in run_rules(db, cfg, "2026-12-24") if s["rule_id"] == "grid"]
        self.assertEqual(sig, [])  # 估值 ≥80% 阻断买入
        self.assertEqual(db.get_state("strategy_grid", "G1")["open_levels"], [])
        # 反弹到卖出线也不能出现幽灵卖出
        db.upsert_nav([("G1", "2026-12-25", 1.01, 1.01, 0.13)])
        sig2 = [s for s in run_rules(db, cfg, "2026-12-25") if s["rule_id"] == "grid"]
        self.assertEqual(sig2, [])

    def test_strategy_does_not_repeat_buy_after_grid_triggered(self):
        from backend.calc import portfolio_snapshot
        from backend.strategy import build_strategies

        holdings = [{"code": "G2", "name": "卫星网格C", "category": "a_satellite", "shares": 100, "cost": 100}]
        strategy = {"review_days": 30, "funds": {"G2": {"role": "grid", "grid_budget": 1000, "grid_step": 0.10}}}
        db, cfg = self._env(holdings, [{"id": "grid", "enabled": True}], targets={"a_satellite": 1.0}, strategy=strategy)
        db.upsert_nav([("G2", "2026-12-22", 1.0, 1.0, 0.0), ("G2", "2026-12-23", 1.0, 1.0, 0.0)])
        run_rules(db, cfg, "2026-12-23")
        db.upsert_nav([("G2", "2026-12-24", 0.89, 0.89, -0.11)])
        # 规则尚未触发前，策略页应提示第 1 档买入
        s1 = next(s for s in build_strategies(db, cfg, portfolio_snapshot(db, cfg)) if s["code"] == "G2")
        self.assertEqual(s1["action_kind"], "buy")
        sig = [s for s in run_rules(db, cfg, "2026-12-24") if s["rule_id"] == "grid"]
        self.assertEqual([s["action"] for s in sig], ["grid_buy_l1"])
        # 次日同处第 1 档：规则不再发信号，策略也不再每天喊买入
        db.upsert_nav([("G2", "2026-12-25", 0.89, 0.89, 0.0)])
        sig2 = [s for s in run_rules(db, cfg, "2026-12-25") if s["rule_id"] == "grid"]
        self.assertEqual(sig2, [])
        s2 = next(s for s in build_strategies(db, cfg, portfolio_snapshot(db, cfg)) if s["code"] == "G2")
        self.assertEqual(s2["action_kind"], "hold")
        self.assertIn("已买入", s2["action"])

    def test_dca_transaction_rolls_back_and_retry_is_idempotent(self):
        from unittest.mock import patch

        from backend import dca
        from backend.db import Database as DbClass

        holdings = [{"code": "D1", "name": "限额纳指定投", "category": "overseas", "shares": 0, "cost": 0}]
        db, cfg = self._env(holdings, [], targets={"overseas": 1.0},
                            strategy={"limited_dca_codes": ["D1"], "funds": {"D1": {"role": "dca_limited"}}})
        db.upsert_nav([("D1", d, 1.0, 1.0, 0.0) for d in ("2026-12-24", "2026-12-25")])
        dca.create_plan(db, cfg, {"code": "D1", "amount": 100, "frequency": "daily", "start_date": "2026-12-24"}, today="2026-12-24")
        with patch.object(DbClass, "insert_dca_exec", side_effect=RuntimeError("simulated crash")):
            with self.assertRaises(RuntimeError):
                dca.apply_due_plans(db, cfg, today="2026-12-25")
        self.assertEqual(len(db.txns()), 0)
        self.assertEqual(len(db.dca_execs(1)), 0)
        r = dca.apply_due_plans(db, cfg, today="2026-12-25")
        self.assertEqual(len(r["created"]), 1)
        self.assertEqual(len(db.txns()), 1)
        self.assertEqual(len(db.dca_execs(1)), 1)
        row = db.txns()[0]
        self.assertEqual(row["source"], "dca")
        self.assertEqual(row["source_ref"], "dca:1:2026-12-25")
        # 再跑一次幂等
        r2 = dca.apply_due_plans(db, cfg, today="2026-12-25")
        self.assertEqual(len(r2["created"]), 0)
        self.assertEqual(len(db.txns()), 1)

    def test_removed_fund_with_history_does_not_break_replay(self):
        import yaml

        from backend.ledger import add_transaction, effective_holdings, list_transactions

        holdings = [{"code": "R1", "name": "待移除基金", "category": "a_satellite", "shares": 0, "cost": 0}]
        db, cfg = self._env(holdings, [], targets={"a_satellite": 1.0})
        add_transaction(db, cfg, {"code": "R1", "kind": "buy", "date": "2026-12-24", "amount": 100, "shares": 100}, today="2026-12-24")
        funds_doc = yaml.safe_load((self.tmp / "config" / "funds.yaml").read_text(encoding="utf-8"))
        funds_doc["holdings"] = []
        (self.tmp / "config" / "funds.yaml").write_text(yaml.safe_dump(funds_doc, allow_unicode=True), encoding="utf-8")
        cfg2 = load_config(self.tmp)
        self.assertEqual(effective_holdings(db, cfg2, today="2026-12-24"), [])
        txns = list_transactions(db, cfg2, limit=None, today="2026-12-24")
        self.assertEqual(len(txns), 1)
        self.assertEqual(txns[0]["code"], "R1")

    def test_corrupted_rule_state_is_sanitized(self):
        holdings = [{"code": "G3", "name": "网格状态测试", "category": "a_satellite", "shares": 100, "cost": 100}]
        strategy = {"funds": {"G3": {"role": "grid", "grid_budget": 1000, "grid_step": 0.10}}}
        rules = [{"id": "grid", "enabled": True}, {"id": "take_profit", "enabled": True, "categories": ["a_satellite"],
                  "tiers": [{"gain": 0.3, "sell_ratio": 0.5}], "cooldown_days": 7}]
        db, cfg = self._env(holdings, rules, targets={"a_satellite": 1.0}, strategy=strategy)
        db.upsert_nav([("G3", "2026-12-23", 1.0, 1.0, 0.0), ("G3", "2026-12-24", 0.89, 0.89, -0.11)])
        db.set_state("strategy_grid", "G3", {"anchor": 1.0, "anchor_date": "2026-12-23", "step": 0.1,
                                             "open_levels": [99, -3, "bad"], "last_zone": 99, "history": "bad"})
        db.set_state("take_profit", "G3", {"tier": 99, "last_fired": "2020-01-01"})
        sig = run_rules(db, cfg, "2026-12-24")  # 不应 IndexError
        self.assertTrue(isinstance(sig, list))
        state = db.get_state("strategy_grid", "G3")
        self.assertEqual(state["open_levels"], [])
        self.assertEqual(state["last_zone"], 1)

    def test_danjuan_dividend_and_cross_year(self):
        from backend.fetch.danjuan import _norm_date, _to_div_yield

        self.assertAlmostEqual(_to_div_yield(0.4), 0.004)
        self.assertAlmostEqual(_to_div_yield(3.4), 0.034)
        self.assertIsNone(_to_div_yield("--"))
        self.assertEqual(_norm_date("12-31", "2027-01-01"), "2026-12-31")
        self.assertEqual(_norm_date("1-5", "2026-12-24"), "2026-01-05")

    def test_eastmoney_multiline_and_bad_return_does_not_drop_nav(self):
        text = (
            'var fS_name = "测试基金";\nvar Data_netWorthTrend = [\n'
            '{"x":1797955200000,"y":1.5,"equityReturn":"--"},\n'
            '{"x":1797868800000,"y":1.47,"equityReturn":-1.5}\n];\n'
            'var Data_ACWorthTrend = [\n[1797955200000,2.0]\n];\n'
        )
        name, rows = parse_pingzhong(text)
        self.assertEqual(name, "测试基金")
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[0][3])
        self.assertAlmostEqual(rows[1][3], -0.015)

    def test_radar_table_handles_missing_values(self):
        from backend.radar import radar_table

        md = radar_table([{"name": "测试指数", "index_code": "TEST", "pe": None, "pb": None, "pe_pct": 0.1,
                           "pb_pct": None, "dividend_yield": None, "eva_type": "", "is_tracked": False}])
        self.assertNotIn("nan", md.lower())
        self.assertIn("—", md)

    def test_config_validation_rejects_duplicates_and_bad_values(self):
        import yaml

        from backend.config import ConfigError

        db, _ = self._env([{"code": "C1", "name": "宽基", "category": "a_core", "shares": 1, "cost": 1}],
                          [{"id": "valuation_dca", "enabled": True}], targets={"a_core": 1.0})
        funds_path = self.tmp / "config" / "funds.yaml"
        docs = yaml.safe_load(funds_path.read_text(encoding="utf-8"))
        docs["holdings"].append(dict(docs["holdings"][0]))
        funds_path.write_text(yaml.safe_dump(docs, allow_unicode=True), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.tmp)
        docs["holdings"].pop()
        docs["holdings"][0]["shares"] = -1
        funds_path.write_text(yaml.safe_dump(docs, allow_unicode=True), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.tmp)

    def test_legacy_rule_signals_hidden_and_archived(self):
        from backend.dashboard import build_dashboard_data
        from backend.presenters import KNOWN_RULE_IDS
        from backend.report import build_report

        holdings = [{"code": "S1", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100}]
        db, cfg = self._env(holdings, [], targets={"a_core": 1.0})
        db.upsert_nav([("S1", "2026-12-23", 1.2, 1.2, 0.0)])
        db.add_signal("2026-12-23", "drawdown_buy", "S1", "drawdown_buy", "旧规则回撤加仓 999 元")
        self.assertEqual(db.signals(date="2026-12-23", rule_ids=KNOWN_RULE_IDS), [])
        _, md = build_report(db, cfg, date="2026-12-23")
        self.assertNotIn("回撤加仓 999", md)
        data = build_dashboard_data(db, cfg, include_nav=False)
        self.assertEqual(data["signals"], [])
        db._migrate()
        db.conn.commit()
        self.assertEqual(db.signals(date="2026-12-23", include_inactive=False), [])

    def test_supersede_signals_removes_stale_current_text(self):
        holdings = [{"code": "S2", "name": "宽基C", "category": "a_core", "shares": 100, "cost": 100}]
        db, _ = self._env(holdings, [], targets={"a_core": 1.0})
        db.add_signal("2026-12-23", "grid", "S2", "grid_buy_l1", "旧金额 999 元")
        self.assertEqual(len(db.signals(date="2026-12-23")), 1)
        self.assertEqual(db.supersede_signals("2026-12-23"), 1)
        self.assertEqual(db.signals(date="2026-12-23"), [])


if __name__ == "__main__":
    unittest.main()