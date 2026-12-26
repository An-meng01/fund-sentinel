"""v0.14：触发词表扩展（drawdown/rebound/ma_below）、策略研究字段 + lint、dossier 证据包。"""
from __future__ import annotations

import io
import math
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from backend.calc import portfolio_snapshot  # noqa: E402
from backend.cli import main as cli_main  # noqa: E402
from backend.config import ConfigError, _validate_strategy, load_config  # noqa: E402
from backend.db import Database  # noqa: E402
from backend.dossier import (  # noqa: E402
    DossierError,
    build_dossier,
    dossier_path,
    render_dossier_markdown,
    write_dossier,
)
from backend.lint import format_lint, lint_strategies, lint_summary  # noqa: E402
from backend.ledger import add_transaction  # noqa: E402
from backend.strategy import (  # noqa: E402
    _evaluate_trigger,
    _trigger_events_in_series,
    _trigger_key,
    build_strategies,
    sync_trigger_events,
)
from test_core import close_dbs, make_env  # noqa: E402


def _dates(n: int, start: date = date(2026, 9, 1)) -> list[str]:
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


def _rising_then_falling() -> list[float]:
    """前 20 根上涨到 1.19，随后下跌首次达到 -10% 回撤（1.07），反弹创新高 1.21 后再跌到 1.07。"""
    units = [round(1.00 + i * 0.01, 4) for i in range(20)]
    units += [1.18, 1.16, 1.14, 1.12, 1.10, 1.08, 1.07, 1.06, 1.05]
    units += [1.10, 1.15, 1.20, 1.21, 1.09, 1.07]
    return units


def _falling_then_rebounding() -> list[float]:
    """前 20 根下跌到 1.01，随后反弹首次达到 +8%（1.10），再创新低 0.99 后反弹到 1.08 再触发。"""
    units = [round(1.20 - i * 0.01, 4) for i in range(20)]
    units += [1.03, 1.05, 1.07, 1.09, 1.10, 1.11]
    units += [1.00, 0.99, 1.05, 1.08]
    return units


def _ma_below_series() -> list[float]:
    units = [1.0] * 10
    units += [0.90, 0.90, 0.90, 0.90, 0.90]
    units += [1.10, 1.10, 1.10, 1.10, 1.10]
    units += [0.90, 0.90, 0.90]
    return units


def _wavy(n: int = 80, phase: float = 0.0) -> list[float]:
    return [round(1.0 + 0.12 * math.sin(i / 6.0 + phase) + i * 0.001, 4) for i in range(n)]


def _drop_log_handlers() -> None:
    """cli.main 会 basicConfig 一个写文件 handler；Windows 下不关闭会锁住临时目录。"""
    import logging

    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass


class TestTriggerVocabulary(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.holdings = [
            {"code": "EV", "name": "事件测试混合C", "category": "a_satellite", "shares": 100, "cost": 100},
        ]
        self.strategy = {
            "anchor_date": "2026-09-01",
            "funds": {
                "EV": {
                    "role": "active",
                    "budget_yuan": 500,
                    "rule_family": "rebound_tranche",
                    "as_of": "2026-09-30",
                    "evidence": ["测试证据：来源为本地单测"],
                    "invalidation": ["测试失效条件"],
                    "review_triggers": ["季报发布后复核"],
                    "triggers": [
                        {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10, "amount_yuan": 100, "label": "近20日回撤10%买入"},
                        {"side": "sell", "kind": "rebound_above", "lookback": 20, "pct": 0.08, "ratio": 0.5, "label": "自低点反弹8%减半"},
                        {"side": "sell", "kind": "ma_below", "ma": 5, "days": 3, "ratio": 0.5, "label": "连续3日收于MA5下方"},
                    ],
                }
            },
        }
        self.db = make_env(self.tmp, self.holdings, [{"id": "grid", "enabled": False}], strategy=self.strategy)
        self.cfg = load_config(self.tmp)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def _upsert(self, units: list[float], code: str = "EV"):
        ds = _dates(len(units))
        self.db.upsert_nav([(code, d, u, u, 0.0) for d, u in zip(ds, units)])
        return ds

    # ---- 配置校验 ----
    def test_validate_accepts_new_kinds_and_rejects_bad_params(self):
        _validate_strategy(self.strategy)  # 合法配置不抛异常
        bad_cases = [
            {"side": "buy", "kind": "drawdown_below", "lookback": 5, "pct": 0.10, "amount_yuan": 100},
            {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.90, "amount_yuan": 100},
            {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10},  # 买入缺 amount_yuan
            {"side": "sell", "kind": "rebound_above", "lookback": "20", "pct": 0.08, "ratio": 0.5},
            {"side": "sell", "kind": "ma_below", "days": 3, "ratio": 0.5},  # 缺 ma
            {"side": "buy", "kind": "ma_below", "ma": 60, "days": 0, "amount_yuan": 100},
            {"side": "buy", "kind": "unknown_kind", "nav": 1.0, "amount_yuan": 100},
        ]
        for trig in bad_cases:
            with self.subTest(trig=trig):
                with self.assertRaises(ConfigError):
                    _validate_strategy({"funds": {"EV": {"triggers": [trig]}}})
        for field, val in (("as_of", "2026/09/30"), ("evidence", "不是列表"), ("rule_family", "  "), ("invalidation", [""])):
            with self.subTest(field=field):
                with self.assertRaises(ConfigError):
                    _validate_strategy({"funds": {"EV": {field: val}}})

    # ---- key 稳定性 ----
    def test_trigger_key_distinguishes_params(self):
        k20 = _trigger_key({"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10})
        k60 = _trigger_key({"side": "buy", "kind": "drawdown_below", "lookback": 60, "pct": 0.10})
        kp = _trigger_key({"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.12})
        self.assertNotEqual(k20, k60)
        self.assertNotEqual(k20, kp)
        self.assertEqual(k20, "buy:drawdown_below:lookback=20:pct=0.1000")
        self.assertEqual(
            _trigger_key({"side": "sell", "kind": "ma_below", "ma": 60, "days": 3}),
            "sell:ma_below:ma=60:days=3",
        )
        self.assertEqual(
            _trigger_key({"side": "sell", "kind": "rebound_above", "lookback": 120, "pct": 0.15}),
            "sell:rebound_above:lookback=120:pct=0.1500",
        )

    # ---- 历史序列识别 ----
    def test_drawdown_series_triggers_once_per_crossing(self):
        units = _rising_then_falling()
        ds = _dates(len(units))
        trig = {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10}
        ev = _trigger_events_in_series(trig, ds, units)
        self.assertEqual([x["triggered_date"] for x in ev], [ds[26], ds[34]])
        self.assertAlmostEqual(ev[0]["threshold_nav"], round(1.19 * 0.9, 4), places=4)
        self.assertAlmostEqual(ev[1]["threshold_nav"], round(1.21 * 0.9, 4), places=4)
        self.assertEqual(ev[0]["nav"], 1.07)

    def test_rebound_series_triggers_once_per_crossing(self):
        units = _falling_then_rebounding()
        ds = _dates(len(units))
        trig = {"side": "sell", "kind": "rebound_above", "lookback": 20, "pct": 0.08}
        ev = _trigger_events_in_series(trig, ds, units)
        self.assertEqual([x["triggered_date"] for x in ev], [ds[24], ds[29]])
        self.assertAlmostEqual(ev[0]["threshold_nav"], round(1.01 * 1.08, 4), places=4)
        self.assertAlmostEqual(ev[1]["threshold_nav"], round(0.99 * 1.08, 4), places=4)

    def test_ma_below_requires_consecutive_days(self):
        units = _ma_below_series()
        ds = _dates(len(units))
        trig = {"side": "sell", "kind": "ma_below", "ma": 5, "days": 3}
        ev = _trigger_events_in_series(trig, ds, units)
        self.assertEqual([x["triggered_date"] for x in ev], [ds[12], ds[22]])

    def test_window_kind_needs_min_bars(self):
        trig = {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10}
        ev = _trigger_events_in_series(trig, _dates(10), [1.0] * 10)
        self.assertEqual(ev, [])

    # ---- 实时评估 ----
    def test_drawdown_live_evaluation_and_status(self):
        units = _rising_then_falling()
        trig = {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10, "amount_yuan": 100, "label": "回撤买入"}
        crossed = _evaluate_trigger(trig, 0, units[:27], 1.07, 1000.0, 500.0)
        self.assertTrue(crossed["triggered"])
        self.assertEqual(crossed["status"], "已触发")
        self.assertEqual(crossed["extreme_nav"], 1.19)
        self.assertAlmostEqual(crossed["threshold_nav"], 1.071, places=4)
        self.assertAlmostEqual(crossed["distance_pct"], 1.071 / 1.07 - 1, places=4)  # 现价刚越过触发价
        self.assertIn("已自近20日高点回撤≥10%", crossed["plan_text"])
        self.assertIn("当前 1.0700", crossed["plan_text"])
        self.assertIn("买入约 100.00 元", crossed["plan_text"])
        self.assertEqual(crossed["lookback"], 20)
        self.assertEqual(crossed["pct"], 0.1)

        after = _evaluate_trigger(trig, 0, units[:28], 1.06, 1000.0, 500.0)
        self.assertFalse(after["triggered"])
        self.assertEqual(after["status"], "已回撤达标（不追）")
        self.assertAlmostEqual(after["distance_pct"], 1.071 / 1.06 - 1, places=4)  # 现价已跌破触发价
        self.assertGreater(after["distance_pct"], 0)
        self.assertTrue(after["plan_text"].startswith("已自近20日高点回撤≥10%"))

    def test_rebound_live_evaluation_sell_amount(self):
        units = _falling_then_rebounding()
        trig = {"side": "sell", "kind": "rebound_above", "lookback": 20, "pct": 0.08, "ratio": 0.5, "label": "反弹减半"}
        hit = _evaluate_trigger(trig, 0, units[:25], 1.10, 1000.0, float("inf"))
        self.assertTrue(hit["triggered"])
        self.assertEqual(hit["status"], "已触发")
        self.assertEqual(hit["extreme_nav"], 1.01)
        self.assertAlmostEqual(hit["threshold_nav"], 1.0908, places=4)
        self.assertEqual(hit["raw_amount_yuan"], 500.0)
        self.assertIn("卖出约 500.00 元", hit["plan_text"])
        after = _evaluate_trigger(trig, 0, units[:26], 1.11, 1000.0, float("inf"))
        self.assertFalse(after["triggered"])
        self.assertEqual(after["status"], "已反弹达标（不追）")

    def test_ma_below_live_status(self):
        units = _ma_below_series()
        trig = {"side": "sell", "kind": "ma_below", "ma": 5, "days": 3, "ratio": 0.5, "label": "跌破MA5"}
        self.assertEqual(_evaluate_trigger(trig, 0, units[:11], 0.90, 1000.0, float("inf"))["status"], "确认中 1/3 日")
        hit = _evaluate_trigger(trig, 0, units[:13], 0.90, 1000.0, float("inf"))
        self.assertTrue(hit["triggered"])
        self.assertEqual(hit["status"], "已触发")
        self.assertIn("连续3日收于MA5下方", hit["plan_text"])
        after = _evaluate_trigger(trig, 0, units[:14], 0.90, 1000.0, float("inf"))
        self.assertFalse(after["triggered"])
        self.assertEqual(after["status"], "已跌破（已触发过）")
        wait = _evaluate_trigger(trig, 0, units[:10], 1.0, 1000.0, float("inf"))
        self.assertEqual(wait["status"], "等待跌破MA5")
        short = _evaluate_trigger(trig, 0, units[:3], 1.0, 1000.0, float("inf"))
        self.assertEqual(short["status"], "数据不足")

    # ---- 事件落库 ----
    def test_sync_persists_lookback_pct_and_is_idempotent(self):
        units = _rising_then_falling() + [1.10] * 10
        self._upsert(units)
        res = sync_trigger_events(self.db, self.cfg)
        self.assertGreaterEqual(res["inserted"], 2)
        rows = self.db.trigger_events(codes=["EV"])
        dd_rows = [r for r in rows if r["kind"] == "drawdown_below"]
        self.assertEqual(len(dd_rows), 2)
        self.assertEqual(dd_rows[0]["trigger_key"], "buy:drawdown_below:lookback=20:pct=0.1000")
        self.assertEqual(dd_rows[0]["lookback"], 20)
        self.assertAlmostEqual(float(dd_rows[0]["pct"]), 0.10)
        self.assertEqual(sync_trigger_events(self.db, self.cfg)["inserted"], 0)

    def test_sync_multiple_holdings_does_not_leak_lookback(self):
        from backend.config import Holding

        self.cfg.holdings.append(Holding(code="EV2", name="第二只混合C", category="a_satellite", shares=100, cost=100))
        self.cfg.strategy["funds"]["EV2"] = {
            "role": "active",
            "triggers": [{"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10, "amount_yuan": 100}],
        }
        for code, phase in (("EV", 0.0), ("EV2", 1.0)):
            units = _wavy(50, phase)
            ds = _dates(len(units))
            self.db.upsert_nav([(code, d, u, u, 0.0) for d, u in zip(ds, units)])
        res = sync_trigger_events(self.db, self.cfg)  # 回归：上一只基金的 lookback 不能覆盖回看天数
        self.assertEqual(res["checked"], 4)  # EV 3 条 + EV2 1 条

    def test_sync_ma250_backfill_uses_full_warmup_window(self):
        # 前 300 天在 MA250 上方，随后连续跌破；真正触发日是第 305 根（索引 304）。
        # 若仍固定只取 260 条，MA250 无预热，会被误记为窗口内第 5 天（索引 373）。
        units = [1.0] * 300 + [0.80] * 80
        ds = _dates(len(units), start=date(2025, 1, 1))
        self.db.upsert_nav([("EV", d, u, u, 0.0) for d, u in zip(ds, units)])
        self.cfg.strategy["funds"]["EV"]["triggers"] = [
            {"side": "sell", "kind": "ma_below", "ma": 250, "days": 5, "ratio": 1.0, "label": "跌破MA250"}
        ]
        res = sync_trigger_events(self.db, self.cfg)
        self.assertEqual(res["inserted"], 1)
        rows = self.db.trigger_events(codes=["EV"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["triggered_date"], ds[304])
        self.assertEqual(rows[0]["nav"], 0.8)
        self.assertAlmostEqual(float(rows[0]["threshold_nav"]), 0.996, places=4)
        self.assertEqual(sync_trigger_events(self.db, self.cfg)["inserted"], 0)

    def test_ma250_long_confirmation_uses_dynamic_eval_window(self):
        # 先跌破再站上 MA250 并连续 60 日：260 条窗口最多只能数到 11 日，必须动态扩展窗口。
        units = [1.0] * 250 + [0.8] * 20 + [1.1] * 60
        ds = _dates(len(units), start=date(2025, 1, 1))
        self.db.upsert_nav([("EV", d, u, u, 0.0) for d, u in zip(ds, units)])
        self.cfg.strategy["funds"]["EV"]["triggers"] = [
            {"side": "buy", "kind": "ma_above", "ma": 250, "days": 60, "amount_yuan": 50, "label": "站上MA250满60日"}
        ]
        snap = portfolio_snapshot(self.db, self.cfg)
        strat = build_strategies(self.db, self.cfg, snap, today=snap["date"])[0]
        trig = strat["triggers"][0]
        self.assertTrue(trig["triggered"])
        self.assertEqual(trig["status"], "已触发")
        self.assertEqual(strat["action_kind"], "buy")
        self.assertEqual(strat["amount_yuan"], 50.0)

    def test_build_strategies_exposes_new_fields_and_research(self):
        units = _rising_then_falling()
        self._upsert(units)
        snap = portfolio_snapshot(self.db, self.cfg)
        strat = build_strategies(self.db, self.cfg, snap, today=snap["date"])[0]
        self.assertEqual(strat["rule_family"], "rebound_tranche")
        self.assertEqual(strat["as_of"], "2026-09-30")
        self.assertEqual(strat["evidence"], ["测试证据：来源为本地单测"])
        self.assertEqual(strat["invalidation"], ["测试失效条件"])
        self.assertEqual(strat["review_triggers"], ["季报发布后复核"])
        dd_trig = next(t for t in strat["triggers"] if t["kind"] == "drawdown_below")
        self.assertTrue(dd_trig["triggered"])
        self.assertEqual(dd_trig["lookback"], 20)
        self.assertEqual(dd_trig["pct"], 0.1)
        self.assertEqual(dd_trig["extreme_nav"], 1.21)
        self.assertAlmostEqual(dd_trig["threshold_nav"], 1.089, places=4)
        self.assertEqual(strat["action_kind"], "buy")
        self.assertEqual(strat["amount_yuan"], 100.0)
        # 其它新条件在当天未触发
        self.assertFalse(next(t for t in strat["triggers"] if t["kind"] == "rebound_above")["triggered"])
        self.assertEqual(next(t for t in strat["triggers"] if t["kind"] == "ma_below")["status"].split(" ")[0], "确认中")


class TestMigration(unittest.TestCase):
    def test_old_table_gets_lookback_and_pct_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "old.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE strategy_trigger_event (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL, trigger_key TEXT NOT NULL, trigger_idx INTEGER NOT NULL DEFAULT 0,
                    side TEXT NOT NULL, kind TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
                    ma INTEGER, days INTEGER, triggered_date TEXT NOT NULL, nav REAL NOT NULL,
                    threshold_nav REAL, raw_amount_yuan REAL NOT NULL DEFAULT 0, ratio REAL,
                    created_at TEXT NOT NULL, UNIQUE (code, trigger_key, triggered_date)
                );
                CREATE TABLE txn (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, code TEXT NOT NULL,
                    kind TEXT NOT NULL, amount REAL NOT NULL, shares REAL NOT NULL, price REAL,
                    note TEXT NOT NULL DEFAULT '', voided INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL, voided_at TEXT
                );
                INSERT INTO strategy_trigger_event(code,trigger_key,trigger_idx,side,kind,label,ma,days,triggered_date,nav,raw_amount_yuan,created_at)
                VALUES('EV','buy:ma_above:ma=20:days=3',0,'buy','ma_above','旧记录',20,3,'2026-10-01',1.05,100,'2026-10-01 00:00:00');
                """
            )
            conn.commit()
            conn.close()
            db = Database(db_path)
            try:
                cols = {str(r["name"]) for r in db.conn.execute("PRAGMA table_info(strategy_trigger_event)").fetchall()}
                self.assertIn("lookback", cols)
                self.assertIn("pct", cols)
                versions = {int(r[0]) for r in db.conn.execute("SELECT version FROM schema_migrations").fetchall()}
                self.assertTrue({1, 2, 3, 4}.issubset(versions))
                old = db.trigger_events(codes=["EV"])
                self.assertEqual(len(old), 1)
                self.assertIsNone(old[0]["lookback"])
                self.assertIsNone(old[0]["pct"])
            finally:
                db.close()


class TestLint(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def _cfg(self, holdings, funds, **strategy_extra):
        strategy = {"anchor_date": "2026-09-01", "funds": funds, **strategy_extra}
        make_env(self.tmp / "env", holdings, [{"id": "grid", "enabled": False}], strategy=strategy)
        return load_config(self.tmp / "env")

    def test_clean_strategy_returns_only_info(self):
        holdings = [{"code": "AAA", "name": "测试纯债A", "category": "bond", "shares": 100, "cost": 100}]
        cfg = self._cfg(
            holdings,
            {
                "AAA": {
                    "role": "bond",
                    "rule_family": "hold_carry",
                    "as_of": "2026-12-01",
                    "evidence": ["测试证据"],
                    "invalidation": ["测试失效条件"],
                    "review_triggers": ["季报后"],
                }
            },
        )
        items = lint_strategies(cfg, today="2026-12-25")
        self.assertEqual([i["code"] for i in items], ["L00"])
        self.assertEqual(lint_summary(items), {"error": 0, "warn": 0, "info": 1})
        self.assertIn("合计", format_lint(items))

    def test_detects_duplicate_missing_research_and_budget_overrun(self):
        holdings = [{"code": "AAA", "name": "测试混合A", "category": "a_satellite", "shares": 100, "cost": 100}]
        cfg = self._cfg(
            holdings,
            {
                "AAA": {
                    "role": "watch",
                    "budget_yuan": 150,
                    "triggers": [
                        {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10, "amount_yuan": 100},
                        {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10, "amount_yuan": 100},
                    ],
                },
                "ZZZ": {"role": "active", "grid_budget": 100, "buy_rule": "规则", "as_of": "2025-01-01"},
            },
        )
        items = lint_strategies(cfg, today="2026-12-25")
        codes = [(i["code"], i["fund"], i["level"]) for i in items]
        self.assertIn(("L02", "AAA", "error"), codes)
        self.assertIn(("L03", "AAA", "warn"), codes)
        self.assertIn(("L04", "AAA", "warn"), codes)
        self.assertIn(("L05", "AAA", "warn"), codes)
        self.assertIn(("L06", "AAA", "warn"), codes)
        self.assertIn(("L08", "AAA", "warn"), codes)
        self.assertIn(("L01", "ZZZ", "warn"), codes)  # 孤儿配置
        self.assertIn(("L07", "ZZZ", "warn"), codes)  # active 配了网格
        self.assertIn(("L10", "ZZZ", "warn"), codes)  # 证据过期
        self.assertGreaterEqual(lint_summary(items)["error"], 1)

    def test_homogeneity_warns_when_most_funds_share_same_kind(self):
        holdings = [
            {"code": f"F{i}", "name": f"测试混合{i}A", "category": "a_satellite", "shares": 100, "cost": 100}
            for i in range(5)
        ]
        funds = {
            f"F{i}": {
                "role": "active",
                "rule_family": "trend_confirm",
                "as_of": "2026-12-01",
                "evidence": ["测试证据"],
                "invalidation": ["测试失效"],
                "triggers": [{"side": "buy", "kind": "ma_above", "ma": 60, "days": 3, "amount_yuan": 100}],
            }
            for i in range(5)
        }
        cfg = self._cfg(holdings, funds)
        items = lint_strategies(cfg, today="2026-12-25")
        hom = [i for i in items if i["code"] == "L11"]
        self.assertEqual(len(hom), 1)
        self.assertIn("ma_above", hom[0]["message"])

    def test_too_many_triggers_warns(self):
        holdings = [{"code": "AAA", "name": "测试混合A", "category": "a_satellite", "shares": 100, "cost": 100}]
        triggers = [
            {"side": "buy", "kind": "drawdown_below", "lookback": 20 + i, "pct": 0.10, "amount_yuan": 100}
            for i in range(7)
        ]
        cfg = self._cfg(holdings, {"AAA": {"role": "active", "triggers": triggers}})
        items = lint_strategies(cfg, today="2026-12-25")
        self.assertIn("L09", [i["code"] for i in items if i["fund"] == "AAA"])

    def test_l12_budget_is_total_cost_budget_and_uses_effective_cost(self):
        holdings = [{"code": "AAA", "name": "测试混合A", "category": "a_satellite", "shares": 100, "cost": 100}]

        def fund(budget):
            return {
                "AAA": {
                    "role": "active",
                    "budget_yuan": budget,
                    "rule_family": "trend_confirm",
                    "as_of": "2026-12-01",
                    "evidence": ["测试证据"],
                    "invalidation": ["测试失效"],
                    "triggers": [{"side": "buy", "kind": "ma_above", "ma": 20, "days": 3, "amount_yuan": 100}],
                }
            }

        # budget <= 成本：全部买入被拦截 → error
        cfg = self._cfg(holdings, fund(50))
        l12 = [i for i in lint_strategies(cfg, today="2026-12-25") if i["code"] == "L12"]
        self.assertEqual(l12[0]["level"], "error")
        self.assertIn("总成本预算", l12[0]["message"])
        self.assertIn("剩余预算 0", l12[0]["message"])

        # 剩余预算不足 buy_sum：部分被截断 → warn
        cfg = self._cfg(holdings, fund(150))
        l12 = [i for i in lint_strategies(cfg, today="2026-12-25") if i["code"] == "L12"]
        self.assertEqual(l12[0]["level"], "warn")
        self.assertIn("剩余预算 50.00", l12[0]["message"])

        # 账本流水把有效成本从 100 抬到 200：budget=150 按原始成本看只是 warn，按有效成本应升级为 error
        cfg = self._cfg(holdings, fund(150))
        raw_items = lint_strategies(cfg, today="2026-12-25")
        self.assertEqual(next(i for i in raw_items if i["code"] == "L12")["level"], "warn")
        db = Database(cfg.db_path)
        try:
            add_transaction(
                db, cfg,
                {"code": "AAA", "kind": "buy", "date": "2026-09-01", "amount": 100, "shares": 100, "price": 1.0},
                today="2026-09-02",
            )
            l12 = [i for i in lint_strategies(cfg, today="2026-12-25", db=db) if i["code"] == "L12"]
            self.assertEqual(l12[0]["level"], "error")
            self.assertIn("当前有效持仓成本 200.00", l12[0]["message"])
        finally:
            db.close()


class TestDossier(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.holdings = [
            {"code": "EV", "name": "事件测试混合C", "category": "a_satellite", "shares": 100, "cost": 100, "tracked_index": "000300"},
            {"code": "EV2", "name": "宽基测试A", "category": "a_core", "shares": 200, "cost": 200},
        ]
        self.strategy = {
            "anchor_date": "2026-09-01",
            "funds": {
                "EV": {
                    "role": "active",
                    "max_weight": 0.05,
                    "budget_yuan": 500,
                    "rule_family": "rebound_tranche",
                    "thesis": "测试持仓逻辑",
                    "as_of": "2026-12-20",
                    "evidence": ["测试证据A"],
                    "invalidation": ["测试失效A"],
                    "review_triggers": ["季报后复核"],
                    "triggers": [
                        {"side": "buy", "kind": "drawdown_below", "lookback": 20, "pct": 0.10, "amount_yuan": 100, "label": "回撤10%买100"},
                        {"side": "sell", "kind": "rebound_above", "lookback": 60, "pct": 0.08, "ratio": 0.5, "label": "反弹8%减半"},
                    ],
                },
                "EV2": {
                    "role": "core_value",
                    "grid_budget": 0,
                    "triggers": [{"side": "buy", "kind": "ma_above", "ma": 20, "days": 3, "amount_yuan": 50, "label": "站稳MA20"}],
                },
            },
        }
        self.db = make_env(self.tmp, self.holdings, [{"id": "grid", "enabled": False}], strategy=self.strategy)
        self.cfg = load_config(self.tmp)
        for code, phase in (("EV", 0.0), ("EV2", 1.3)):
            units = _wavy(80, phase)
            ds = _dates(len(units))
            self.db.upsert_nav([(code, d, u, u, 0.0) for d, u in zip(ds, units)])
        self.db.upsert_index_eva(
            [
                {
                    "index_code": "000300", "date": "2026-11-19", "name": "沪深300", "pe": 12.5, "pb": 1.3,
                    "pe_pct": 0.42, "pb_pct": 0.38, "dividend_yield": 0.031, "eva_type": "index", "source": "test",
                }
            ]
        )

    def tearDown(self):
        _drop_log_handlers()
        close_dbs()
        self._tmp.cleanup()

    def test_build_and_render_dossier(self):
        d = build_dossier(self.db, self.cfg, "EV", today="2026-12-25")
        self.assertEqual(d["code"], "EV")
        self.assertEqual(d["price_stats"]["bars"], 80)
        self.assertEqual(d["price_stats"]["latest"], round(_wavy(80, 0.0)[-1], 4))
        self.assertIsNotNone(d["price_stats"]["ma"]["ma20"]["value"])
        self.assertEqual(len(d["current"]["triggers"]), 2)
        self.assertEqual(d["research"]["rule_family"], "rebound_tranche")
        self.assertEqual(d["research"]["as_of"], "2026-12-20")
        self.assertIsNotNone(d["valuation"]["index_eva"])
        self.assertEqual(d["valuation"]["index_eva"]["pe"], 12.5)
        self.assertEqual(d["valuation"]["index_eva"]["date"], "2026-11-19")
        corr_codes = [x["code"] for x in d["correlations"]["top_positive"] + d["correlations"]["top_negative"]]
        self.assertIn("EV2", corr_codes)
        self.assertEqual(d["category_context"]["target"], 0.08)
        self.assertEqual(d["portfolio"]["as_of"], d["holding"]["nav_date"])
        self.assertTrue(d["rule_family_hints"])
        md = render_dossier_markdown(d)
        for kw in ("事件测试混合C（EV）策略证据包", "## 0. 身份与角色", "## 2. 走势与风险指标", "指数估值快照", "沪深300",
                   "## 5. 当前策略配置", "drawdown_below", "## 8. 数据缺口", "## 9. 研究者待填", "rule_family", "EV2"):
            self.assertIn(kw, md)
        self.assertIn("数据日期 **2026-11-19**", md)

    def test_dossier_without_index_eva_reports_gap(self):
        d = build_dossier(self.db, self.cfg, "EV2", today="2026-12-25")
        self.assertIsNone(d["valuation"]["index_eva"])
        md = render_dossier_markdown(d)
        self.assertIn("未找到指数估值快照", md)
        self.assertIn("规则族候选", md)

    def test_write_dossier_and_cli(self):
        out = self.tmp / "dossiers_out"
        path = write_dossier(self.db, self.cfg, "EV", out_dir=out, today="2026-12-25")
        self.assertEqual(path.name, "EV-事件测试混合C.md")
        self.assertTrue(path.exists())
        self.assertIn("策略证据包", path.read_text(encoding="utf-8"))
        d = build_dossier(self.db, self.cfg, "EV", today="2026-12-25")
        self.assertEqual(dossier_path(self.cfg, d, out), path)

        cli_out = self.tmp / "cli_out"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--root", str(self.tmp), "dossier", "EV", "--out", str(cli_out)])
        self.assertEqual(rc, 0)
        self.assertIn("证据包已生成", buf.getvalue())
        self.assertTrue((cli_out / "EV-事件测试混合C.md").exists())

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--root", str(self.tmp), "dossier", "EV", "--stdout"])
        self.assertEqual(rc, 0)
        self.assertIn("# 事件测试混合C（EV）策略证据包", buf.getvalue())

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--root", str(self.tmp), "lint", "--json"])
        self.assertIn(rc, (0, 1))
        self.assertIn('"summary"', buf.getvalue())

    def test_unknown_code_raises(self):
        with self.assertRaises(DossierError):
            build_dossier(self.db, self.cfg, "NOPE", today="2026-12-25")

    def test_dossier_uses_effective_holding_and_documents_budget_and_gate_semantics(self):
        add_transaction(
            self.db, self.cfg,
            {"code": "EV", "kind": "buy", "date": "2026-09-01", "amount": 100, "shares": 100, "price": 1.0},
            today="2026-09-02",
        )
        d = build_dossier(self.db, self.cfg, "EV", today="2026-12-25")
        # 原始持仓 100 份 / 成本 100；叠加一笔买入后有效持仓 200 份 / 成本 200，盈亏口径必须一致
        self.assertEqual(d["holding"]["shares"], 200.0)
        self.assertEqual(d["holding"]["cost"], 200.0)
        self.assertAlmostEqual(
            d["holding"]["market_value"] - d["holding"]["cost"], d["holding"]["pnl"], places=2
        )
        md = render_dossier_markdown(d)
        for kw in ("预算口径", "总持仓成本预算", "执行口径", "不参与触发判断", "人工闸门"):
            self.assertIn(kw, md)
        # 未配置 budget_yuan 时不再显示容易误读的“已占用 市值”行
        d2 = build_dossier(self.db, self.cfg, "EV2", today="2026-12-25")
        self.assertIn("未配置 budget_yuan", render_dossier_markdown(d2))


if __name__ == "__main__":
    unittest.main()