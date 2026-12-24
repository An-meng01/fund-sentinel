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
    kind TEXT NOT NULL,
    amount REAL NOT NULL DEFAULT 0,
    shares REAL NOT NULL DEFAULT 0,
    price REAL,
    note TEXT NOT NULL DEFAULT '',
    voided INTEGER NOT NULL DEFAULT 0,
    voided_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_txn_code_date ON txn(code, date);
"""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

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
        self.conn.commit()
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
        self.conn.commit()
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
        self.conn.commit()
        return cur.rowcount > 0

    def signals(self, date: str | None = None, limit: int = 50) -> list[sqlite3.Row]:
        if date:
            rows = self.conn.execute(
                "SELECT * FROM signal WHERE date=? ORDER BY id DESC LIMIT ?", (date, limit)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM signal ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return list(rows)

    def signal_dates(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT DISTINCT date FROM signal ORDER BY date DESC").fetchall()]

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
        self.conn.commit()

    # ---------- 交易流水 ----------
    def insert_txn(self, date: str, code: str, kind: str, amount: float, shares: float, price: float | None, note: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO txn(date,code,kind,amount,shares,price,note,voided,created_at) VALUES(?,?,?,?,?,?,?,0,?)",
            (date, code, kind, amount, shares, price, note, now_str()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def txns(self, active_only: bool = True) -> list[sqlite3.Row]:
        sql = "SELECT * FROM txn"
        if active_only:
            sql += " WHERE voided=0"
        sql += " ORDER BY date ASC, id ASC"
        return list(self.conn.execute(sql).fetchall())

    def void_txn(self, txn_id: int) -> bool:
        cur = self.conn.execute("UPDATE txn SET voided=1, voided_at=? WHERE id=? AND voided=0", (now_str(), txn_id))
        self.conn.commit()
        return cur.rowcount > 0

    def remove_txn(self, txn_id: int) -> None:
        """仅用于插入后自检失败时回滚新流水。"""
        self.conn.execute("DELETE FROM txn WHERE id=?", (txn_id,))
        self.conn.commit()

    # ---------- 运行日志 ----------
    def log_run(self, task: str, run_date: str, status: str, detail: str = "") -> None:
        self.conn.execute(
            "INSERT INTO run_log(task,run_date,status,detail,created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(task,run_date) DO UPDATE SET status=excluded.status, detail=excluded.detail, "
            "created_at=excluded.created_at",
            (task, run_date, status, detail[:2000], now_str()),
        )
        self.conn.commit()