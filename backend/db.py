"""SQLite 存储层：净值、指数估值快照、信号、规则状态、运行日志。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS nav (
    code TEXT NOT NULL,
    date TEXT NOT NULL,
    unit REAL,
    acc REAL,
    daily_pct REAL,
    PRIMARY KEY (code, date)
);
CREATE TABLE IF NOT EXISTS index_eva (
    index_code TEXT NOT NULL,
    date TEXT NOT NULL,
    name TEXT,
    pe REAL,
    pb REAL,
    pe_pct REAL,
    pb_pct REAL,
    dividend_yield REAL,
    eva_type TEXT,
    source TEXT,
    PRIMARY KEY (index_code, date)
);
CREATE TABLE IF NOT EXISTS signal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    fund_code TEXT NOT NULL,
    action TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    created_at TEXT NOT NULL,
    UNIQUE (date, rule_id, fund_code, action)
);
CREATE TABLE IF NOT EXISTS rule_state (
    rule_id TEXT NOT NULL,
    key TEXT NOT NULL,
    last_fired TEXT,
    state_json TEXT,
    updated_at TEXT,
    PRIMARY KEY (rule_id, key)
);
CREATE TABLE IF NOT EXISTS run_log (
    task TEXT NOT NULL,
    run_date TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT,
    created_at TEXT,
    PRIMARY KEY (task, run_date)
);
CREATE TABLE IF NOT EXISTS txn (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    code TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('buy','confirm','sell','dividend','reinvest')),
    amount REAL NOT NULL DEFAULT 0,
    shares REAL NOT NULL DEFAULT 0,
    price REAL,
    fee_rate REAL NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    source_ref TEXT,
    note TEXT NOT NULL DEFAULT '',
    voided INTEGER NOT NULL DEFAULT 0,
    voided_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_txn_code_date ON txn(code, date);

CREATE TABLE IF NOT EXISTS dca_plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    amount REAL NOT NULL,
    frequency TEXT NOT NULL DEFAULT 'daily'
        CHECK (frequency IN ('daily','weekly','biweekly','monthly')),
    day_of_week INTEGER,
    day_of_month INTEGER,
    weekdays_only INTEGER NOT NULL DEFAULT 1,
    start_date TEXT NOT NULL,
    active_from TEXT NOT NULL,
    end_date TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dca_plan_code ON dca_plan(code);

CREATE TABLE IF NOT EXISTS dca_exec (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    txn_id INTEGER NOT NULL,
    amount REAL NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (plan_id, date),
    FOREIGN KEY (txn_id) REFERENCES txn(id)
);
CREATE INDEX IF NOT EXISTS idx_dca_exec_plan ON dca_exec(plan_id, date);

CREATE TABLE IF NOT EXISTS strategy_trigger_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    trigger_key TEXT NOT NULL,
    trigger_idx INTEGER NOT NULL DEFAULT 0,
    side TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    ma INTEGER,
    days INTEGER,
    lookback INTEGER,
    pct REAL,
    triggered_date TEXT NOT NULL,
    nav REAL NOT NULL,
    threshold_nav REAL,
    raw_amount_yuan REAL NOT NULL DEFAULT 0,
    ratio REAL,
    created_at TEXT NOT NULL,
    UNIQUE (code, trigger_key, triggered_date)
);
CREATE INDEX IF NOT EXISTS idx_trigger_event_code_date ON strategy_trigger_event(code, triggered_date);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
"""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA foreign_keys=ON")
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        self._txn_depth = 0
        self.conn.executescript(SCHEMA)
        self._migrate()
        self._commit()

    def _commit(self) -> None:
        if self._txn_depth == 0:
            self.conn.commit()

    @contextmanager
    def transaction(self):
        """把多表写入放进同一事务：任一异常整体回滚，提交只在最外层发生。"""
        outer = self._txn_depth == 0
        if outer:
            self.conn.execute("BEGIN IMMEDIATE")
        self._txn_depth += 1
        try:
            yield self
        except BaseException:
            self._txn_depth -= 1
            if outer:
                self.conn.rollback()
            raise
        else:
            self._txn_depth -= 1
            if outer:
                self.conn.commit()

    def _migrate(self) -> None:
        """幂等增量迁移：补列/索引，并归档已删除旧规则留下的展示记录。"""
        cols = {str(r["name"]) for r in self.conn.execute("PRAGMA table_info(txn)").fetchall()}
        if "fee_rate" not in cols:
            self.conn.execute("ALTER TABLE txn ADD COLUMN fee_rate REAL NOT NULL DEFAULT 0")
        if "source" not in cols:
            self.conn.execute("ALTER TABLE txn ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
        if "source_ref" not in cols:
            self.conn.execute("ALTER TABLE txn ADD COLUMN source_ref TEXT")
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_txn_source_ref "
            "ON txn(source, source_ref) WHERE source_ref IS NOT NULL AND source_ref <> ''"
        )
        # drawdown_buy 已在 v0.9 删除；旧信号不再作为当前建议展示，旧状态不再参与计算。
        self.conn.execute("UPDATE signal SET status='archived' WHERE rule_id='drawdown_buy' AND status='new'")
        self.conn.execute("DELETE FROM rule_state WHERE rule_id='drawdown_buy'")
        # 已应用迁移版本号（后续加列/数据迁移按增量版本追加，幂等记录）。
        for version in (1, 2, 3, 4):
            self.conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES(?, ?)",
                (version, now_str()),
            )
        ev_cols = {str(r["name"]) for r in self.conn.execute("PRAGMA table_info(strategy_trigger_event)").fetchall()}
        for col, decl in (("lookback", "INTEGER"), ("pct", "REAL")):
            if col not in ev_cols:
                self.conn.execute(f"ALTER TABLE strategy_trigger_event ADD COLUMN {col} {decl}")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---------- 净值 ----------
    def upsert_nav(self, rows: list[tuple[str, str, float | None, float | None, float | None]]) -> int:
        if not rows:
            return 0
        self.conn.executemany(
            "INSERT INTO nav(code,date,unit,acc,daily_pct) VALUES(?,?,?,?,?) "
            "ON CONFLICT(code,date) DO UPDATE SET unit=excluded.unit, acc=excluded.acc, daily_pct=excluded.daily_pct",
            rows,
        )
        self._commit()
        return len(rows)

    def nav_history(self, code: str, limit: int | None = None) -> list[sqlite3.Row]:
        sql = "SELECT * FROM nav WHERE code=? ORDER BY date DESC"
        params: list = [code]
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        return list(reversed(rows))

    def latest_nav(self, code: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM nav WHERE code=? ORDER BY date DESC LIMIT 1", (code,)
        ).fetchone()

    def latest_nav_map(self) -> dict[str, sqlite3.Row]:
        rows = self.conn.execute(
            "SELECT n.* FROM nav n JOIN (SELECT code, MAX(date) md FROM nav GROUP BY code) m "
            "ON n.code=m.code AND n.date=m.md"
        ).fetchall()
        return {r["code"]: r for r in rows}

    # ---------- 净值 / 交易日 ----------
    def nav_on_or_before(self, code: str, date: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM nav WHERE code=? AND unit IS NOT NULL AND date<=? ORDER BY date DESC LIMIT 1",
            (code, date),
        ).fetchone()

    def nav_on_or_after(self, code: str, date: str, end: str | None = None) -> sqlite3.Row | None:
        """返回 date 当日或之后首个有效单位净值（可限制不超过 end），用于 T 日买入确认。"""
        sql = "SELECT * FROM nav WHERE code=? AND unit IS NOT NULL AND unit>0 AND date>=?"
        params: list = [code, date]
        if end is not None:
            sql += " AND date<=?"
            params.append(end)
        sql += " ORDER BY date ASC LIMIT 1"
        return self.conn.execute(sql, params).fetchone()

    def nav_dates_between(self, start: str, end: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT date FROM nav WHERE date>=? AND date<=? ORDER BY date", (start, end)
        ).fetchall()
        return {str(r["date"]) for r in rows}

    def has_any_nav(self) -> bool:
        return self.conn.execute("SELECT 1 FROM nav LIMIT 1").fetchone() is not None

    # ---------- 估值 ----------
    def upsert_index_eva(self, rows: list[dict]) -> int:
        if not rows:
            return 0
        self.conn.executemany(
            "INSERT INTO index_eva(index_code,date,name,pe,pb,pe_pct,pb_pct,dividend_yield,eva_type,source) "
            "VALUES(:index_code,:date,:name,:pe,:pb,:pe_pct,:pb_pct,:dividend_yield,:eva_type,:source) "
            "ON CONFLICT(index_code,date) DO UPDATE SET name=excluded.name, pe=excluded.pe, pb=excluded.pb, "
            "pe_pct=excluded.pe_pct, pb_pct=excluded.pb_pct, dividend_yield=excluded.dividend_yield, "
            "eva_type=excluded.eva_type, source=excluded.source",
            rows,
        )
        self._commit()
        return len(rows)

    def latest_eva_map(self) -> dict[str, sqlite3.Row]:
        rows = self.conn.execute(
            "SELECT e.* FROM index_eva e JOIN (SELECT index_code, MAX(date) md FROM index_eva GROUP BY index_code) m "
            "ON e.index_code=m.index_code AND e.date=m.md"
        ).fetchall()
        return {r["index_code"]: r for r in rows}

    def latest_eva(self, index_code: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM index_eva WHERE index_code=? ORDER BY date DESC LIMIT 1", (index_code,)
        ).fetchone()

    # ---------- 信号 ----------
    def add_signal(self, date: str, rule_id: str, fund_code: str, action: str, message: str) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO signal(date,rule_id,fund_code,action,message,status,created_at) VALUES(?,?,?,?,?,?,?)",
            (date, rule_id, fund_code, action, message, "new", now_str()),
        )
        self._commit()
        return cur.rowcount > 0

    def signals(
        self,
        date: str | None = None,
        limit: int = 50,
        rule_ids: set[str] | list[str] | tuple[str, ...] | None = None,
        include_inactive: bool = False,
    ) -> list[sqlite3.Row]:
        where: list[str] = []
        params: list = []
        if date:
            where.append("date=?")
            params.append(date)
        if not include_inactive:
            where.append("status='new'")
        if rule_ids is not None:
            ids = [str(x) for x in rule_ids]
            if not ids:
                return []
            where.append(f"rule_id IN ({','.join('?' for _ in ids)})")
            params.extend(ids)
        sql = "SELECT * FROM signal"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        return list(self.conn.execute(sql, params).fetchall())

    def supersede_signals(self, date: str) -> int:
        """把某评估日已有的当前建议标记为 superseded（账本/配置变化后重建前调用）。"""
        cur = self.conn.execute("UPDATE signal SET status='superseded' WHERE date=? AND status='new'", (date,))
        self._commit()
        return cur.rowcount

    def signal_dates(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT DISTINCT date FROM signal ORDER BY date DESC").fetchall()]

    # ---------- 策略自定义触发事件 ----------
    def insert_trigger_events(self, events: list[dict]) -> int:
        """批量幂等写入策略触发事件；同一基金/条件/触发日只记一次。返回新增条数。"""
        if not events:
            return 0
        before = int(self.conn.execute("SELECT COUNT(*) FROM strategy_trigger_event").fetchone()[0])
        self.conn.executemany(
            "INSERT OR IGNORE INTO strategy_trigger_event("
            "code, trigger_key, trigger_idx, side, kind, label, ma, days, lookback, pct, triggered_date, "
            "nav, threshold_nav, raw_amount_yuan, ratio, created_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    e["code"], e["trigger_key"], int(e.get("trigger_idx") or 0), e["side"], e["kind"],
                    str(e.get("label") or ""), e.get("ma"), e.get("days"),
                    e.get("lookback"), e.get("pct"), e["triggered_date"],
                    float(e["nav"]), e.get("threshold_nav"),
                    float(e.get("raw_amount_yuan") or 0.0), e.get("ratio"), now_str(),
                )
                for e in events
            ],
        )
        self._commit()
        after = int(self.conn.execute("SELECT COUNT(*) FROM strategy_trigger_event").fetchone()[0])
        return after - before

    def trigger_events(
        self,
        codes: list[str] | set[str] | None = None,
        limit: int | None = None,
    ) -> list[sqlite3.Row]:
        """按触发日倒序返回策略触发事件，可按基金代码过滤。"""
        sql = "SELECT * FROM strategy_trigger_event"
        params: list = []
        if codes is not None:
            ids = sorted({str(x) for x in codes})
            if not ids:
                return []
            sql += f" WHERE code IN ({','.join('?' for _ in ids)})"
            params.extend(ids)
        sql += " ORDER BY triggered_date DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return list(self.conn.execute(sql, params).fetchall())

    # ---------- 规则状态 ----------
    def get_state(self, rule_id: str, key: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM rule_state WHERE rule_id=? AND key=?", (rule_id, key)
        ).fetchone()
        if not row:
            return None
        st = {"last_fired": row["last_fired"]}
        try:
            st.update(json.loads(row["state_json"] or "{}"))
        except json.JSONDecodeError:
            pass
        return st

    def set_state(self, rule_id: str, key: str, state: dict) -> None:
        last = state.get("last_fired")
        payload = {k: v for k, v in state.items() if k != "last_fired"}
        self.conn.execute(
            "INSERT INTO rule_state(rule_id,key,last_fired,state_json,updated_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(rule_id,key) DO UPDATE SET last_fired=excluded.last_fired, "
            "state_json=excluded.state_json, updated_at=excluded.updated_at",
            (rule_id, key, last, json.dumps(payload, ensure_ascii=False), now_str()),
        )
        self._commit()

    # ---------- 交易流水 ----------
    def insert_txn(
        self,
        date: str,
        code: str,
        kind: str,
        amount: float,
        shares: float,
        price: float | None,
        note: str,
        fee_rate: float = 0.0,
        source: str = "manual",
        source_ref: str | None = None,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO txn(date,code,kind,amount,shares,price,fee_rate,source,source_ref,note,voided,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,0,?)",
            (date, code, kind, amount, shares, price, fee_rate, source, source_ref, note, now_str()),
        )
        self._commit()
        return int(cur.lastrowid)

    def txn_by_source_ref(self, source: str, source_ref: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM txn WHERE source=? AND source_ref=? ORDER BY id LIMIT 1",
            (source, source_ref),
        ).fetchone()

    def txns(self, active_only: bool = True) -> list[sqlite3.Row]:
        sql = "SELECT * FROM txn"
        if active_only:
            sql += " WHERE voided=0"
        sql += " ORDER BY date ASC, id ASC"
        return list(self.conn.execute(sql).fetchall())

    def void_txn(self, txn_id: int) -> bool:
        cur = self.conn.execute("UPDATE txn SET voided=1, voided_at=? WHERE id=? AND voided=0", (now_str(), txn_id))
        self._commit()
        return cur.rowcount > 0

    def remove_txn(self, txn_id: int) -> None:
        """仅用于插入后自检失败时回滚新流水。"""
        self.conn.execute("DELETE FROM txn WHERE id=?", (txn_id,))
        self._commit()

    # ---------- 定投计划 / 执行 ----------
    def insert_dca_plan(
        self,
        code: str,
        amount: float,
        frequency: str,
        day_of_week: int | None,
        day_of_month: int | None,
        weekdays_only: bool,
        start_date: str,
        active_from: str,
        end_date: str | None,
        note: str,
    ) -> int:
        ts = now_str()
        cur = self.conn.execute(
            "INSERT INTO dca_plan(code,amount,frequency,day_of_week,day_of_month,weekdays_only,"
            "start_date,active_from,end_date,enabled,note,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,1,?,?,?)",
            (code, amount, frequency, day_of_week, day_of_month, 1 if weekdays_only else 0,
             start_date, active_from, end_date, note, ts, ts),
        )
        self._commit()
        return int(cur.lastrowid)

    def dca_plans(self, enabled_only: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM dca_plan"
        if enabled_only:
            sql += " WHERE enabled=1"
        sql += " ORDER BY id ASC"
        return list(self.conn.execute(sql).fetchall())

    def get_dca_plan(self, plan_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM dca_plan WHERE id=?", (plan_id,)).fetchone()

    def update_dca_plan(self, plan_id: int, fields: dict) -> bool:
        allowed = {
            "amount", "frequency", "day_of_week", "day_of_month", "weekdays_only",
            "start_date", "active_from", "end_date", "enabled", "note",
        }
        cols = [k for k in fields if k in allowed]
        if not cols:
            return False
        vals = []
        for k in cols:
            v = fields[k]
            if k in ("weekdays_only", "enabled"):
                v = 1 if v else 0
            vals.append(v)
        vals.extend([now_str(), plan_id])
        cur = self.conn.execute(
            f"UPDATE dca_plan SET {', '.join(f'{k}=?' for k in cols)}, updated_at=? WHERE id=?",
            vals,
        )
        self._commit()
        return cur.rowcount > 0

    def dca_execs(self, plan_id: int | None = None) -> list[sqlite3.Row]:
        sql = (
            "SELECT e.*, t.voided AS txn_voided FROM dca_exec e "
            "LEFT JOIN txn t ON t.id=e.txn_id"
        )
        params: list = []
        if plan_id is not None:
            sql += " WHERE e.plan_id=?"
            params.append(plan_id)
        sql += " ORDER BY e.date ASC, e.id ASC"
        return list(self.conn.execute(sql, params).fetchall())

    def dca_exec_dates(self, plan_id: int) -> set[str]:
        rows = self.conn.execute("SELECT date FROM dca_exec WHERE plan_id=?", (plan_id,)).fetchall()
        return {str(r["date"]) for r in rows}

    def insert_dca_exec(self, plan_id: int, date: str, txn_id: int, amount: float) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO dca_exec(plan_id,date,txn_id,amount,created_at) VALUES(?,?,?,?,?)",
            (plan_id, date, txn_id, amount, now_str()),
        )
        self._commit()
        return cur.rowcount > 0

    # ---------- 运行日志 ----------
    def log_run(self, task: str, run_date: str, status: str, detail: str = "") -> None:
        self.conn.execute(
            "INSERT INTO run_log(task,run_date,status,detail,created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(task,run_date) DO UPDATE SET status=excluded.status, detail=excluded.detail, "
            "created_at=excluded.created_at",
            (task, run_date, status, detail[:2000], now_str()),
        )
        self._commit()