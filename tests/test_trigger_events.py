"""策略触发事件：历史回补、幂等去重与历史触发展示字段。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from backend.calc import portfolio_snapshot  # noqa: E402
from backend.config import load_config  # noqa: E402
from backend.dashboard import build_dashboard_data  # noqa: E402
from backend.strategy import (  # noqa: E402
    _trigger_events_in_series,
    _trigger_key,
    build_strategies,
    sync_trigger_events,
)
from backend.tasks import run_check  # noqa: E402
from test_core import close_dbs, make_env  # noqa: E402


def _dates(n: int, start: date = date(2026, 9, 1)) -> list[str]:
    return [(start + timedelta(days=i)).isoformat() for i in range(n)]


def _series_to_day32() -> list[tuple[str, float]]:
    """前 25 天下行（净值低于 MA20）、5 天低位、再连涨 3 天站上 MA20。

    第 30/31/32 条（索引 30/31/32）依次为连续站上第 1/2/3 日，
    第 32 条（索引 32，日期起点+32 天）应记为触发日。
    """
    units = [round(1.20 - i * 0.005, 4) for i in range(25)]
    units += [0.90] * 5
    units += [1.08, 1.10, 1.12]
    ds = _dates(len(units))
    return list(zip(ds, units))


class TestTriggerEvents(unittest.TestCase):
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
                    "triggers": [
                        {"side": "buy", "kind": "ma_above", "ma": 20, "days": 3, "amount_yuan": 100, "label": "站上MA20站稳3日"},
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
        self.cfg = load_config(self.tmp)

    def tearDown(self):
        close_dbs()
        self._tmp.cleanup()

    def _upsert(self, rows: list[tuple[str, float]]):
        self.db.upsert_nav([("EV", d, u, u, 0.0) for d, u in rows])

    def test_missed_trigger_is_backfilled_and_flagged_historical(self):
        rows = _series_to_day32()
        rows.append((_dates(len(rows) + 1)[-1], 1.14))  # 第 4 天仍在上方：已站稳（不追）
        self._upsert(rows)
        res = sync_trigger_events(self.db, self.cfg)
        self.assertEqual(res["inserted"], 1)
        events = self.db.trigger_events(codes=["EV"])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["triggered_date"], rows[32][0])
        self.assertEqual(events[0]["trigger_key"], "buy:ma_above:ma=20:days=3")
        self.assertAlmostEqual(float(events[0]["raw_amount_yuan"]), 100.0)

        snap = portfolio_snapshot(self.db, self.cfg)
        strat = build_strategies(self.db, self.cfg, snap, today=snap["date"])[0]
        self.assertEqual(strat["action_kind"], "hold")
        trig = strat["triggers"][0]
        self.assertFalse(trig["triggered"])
        self.assertIn("已站稳（不追）", trig["status"])
        self.assertEqual(trig["last_triggered_date"], rows[32][0])
        self.assertFalse(trig["last_triggered_today"])
        self.assertEqual(trig["event_count"], 1)
        self.assertFalse(trig["last_event"]["is_today"])
        self.assertEqual(strat["trigger_event_count"], 1)
        self.assertEqual(strat["trigger_events"][0]["triggered_date"], rows[32][0])
        self.assertFalse(strat["trigger_events"][0]["is_today"])

        data = build_dashboard_data(self.db, self.cfg, include_nav=False)
        s = next(x for x in data["strategies"] if x["code"] == "EV")
        self.assertEqual(s["triggers"][0]["last_triggered_date"], rows[32][0])

    def test_trigger_on_latest_nav_is_current_and_keeps_buy_action(self):
        rows = _series_to_day32()
        self._upsert(rows)
        res = sync_trigger_events(self.db, self.cfg)
        self.assertEqual(res["inserted"], 1)
        snap = portfolio_snapshot(self.db, self.cfg)
        strat = build_strategies(self.db, self.cfg, snap, today=snap["date"])[0]
        self.assertEqual(strat["action_kind"], "buy")
        self.assertEqual(strat["amount_yuan"], 100.0)
        trig = strat["triggers"][0]
        self.assertTrue(trig["triggered"])
        self.assertEqual(trig["status"], "已触发")
        self.assertTrue(trig["last_triggered_today"])
        self.assertTrue(trig["last_event"]["is_today"])

    def test_sync_is_idempotent_and_second_streak_adds_new_event(self):
        rows = _series_to_day32()
        self._upsert(rows)
        self.assertEqual(sync_trigger_events(self.db, self.cfg)["inserted"], 1)
        self.assertEqual(sync_trigger_events(self.db, self.cfg)["inserted"], 0)

        ds = _dates(len(rows) + 6)
        extra = [(ds[33], 1.14), (ds[34], 0.85), (ds[35], 1.10), (ds[36], 1.12), (ds[37], 1.15)]
        self._upsert(extra)
        res = sync_trigger_events(self.db, self.cfg)
        self.assertEqual(res["inserted"], 1)
        events = self.db.trigger_events(codes=["EV"])
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["triggered_date"], ds[37])
        self.assertEqual(events[1]["triggered_date"], rows[32][0])

    def test_backfill_lookback_excludes_old_trigger(self):
        rows = _series_to_day32()
        ds = _dates(len(rows) + 6)
        # 继续在上方横盘，不产生新触发；latest 与触发日相距 6 天
        rows += [(ds[i], 1.13) for i in range(33, 39)]
        self._upsert(rows)
        self.assertEqual(sync_trigger_events(self.db, self.cfg, lookback_days=3)["inserted"], 0)
        self.assertEqual(sync_trigger_events(self.db, self.cfg, lookback_days=7)["inserted"], 1)

    def test_run_check_syncs_events(self):
        self._upsert(_series_to_day32())
        res = run_check(self.db, self.cfg, date="2026-10-03")
        self.assertEqual(res["trigger_events"]["inserted"], 1)
        self.assertEqual(len(self.db.trigger_events(codes=["EV"])), 1)

    def test_nav_above_and_below_scan_crossings(self):
        dates = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"]
        above = {"side": "buy", "kind": "nav_above", "nav": 1.05}
        below = {"side": "sell", "kind": "nav_below", "nav": 0.95}
        self.assertNotEqual(_trigger_key(above), _trigger_key(below))
        ev_a = _trigger_events_in_series(above, dates, [1.00, 1.06, 1.08, 1.04, 1.07])
        self.assertEqual([x["triggered_date"] for x in ev_a], ["2026-12-02", "2026-12-05"])
        ev_b = _trigger_events_in_series(below, dates, [1.00, 0.94, 0.92, 0.97, 0.93])
        self.assertEqual([x["triggered_date"] for x in ev_b], ["2026-12-02", "2026-12-05"])

    def test_database_dedupes_same_event(self):
        row = {
            "code": "EV", "trigger_key": "buy:ma_above:ma=20:days=3", "trigger_idx": 0,
            "side": "buy", "kind": "ma_above", "label": "站上MA20站稳3日", "ma": 20, "days": 3,
            "triggered_date": "2026-10-03", "nav": 1.05, "threshold_nav": 0.99,
            "raw_amount_yuan": 100.0, "ratio": None,
        }
        self.assertEqual(self.db.insert_trigger_events([row]), 1)
        self.assertEqual(self.db.insert_trigger_events([row]), 0)
        self.assertEqual(len(self.db.trigger_events()), 1)


if __name__ == "__main__":
    unittest.main()