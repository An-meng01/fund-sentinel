# 数据库设计（DATABASE）

> 引擎：SQLite 3（Python 标准库 `sqlite3`）
> 默认路径：`data/fundmon.db`（可在 `config/settings.yaml` 的 `paths.database` 覆盖；已 `.gitignore`）
> 唯一访问层：`backend/db.py`（其他模块不得自行拼 SQL 直连）
> 更新日期：2026-12-25

## 1. 表总览

| 表 | 主键 / 唯一约束 | 用途 | 写入方 |
|---|---|---|---|
| `nav` | `PRIMARY KEY (code, date)` | 基金历史正式净值（单位/累计/日涨跌） | `tasks.run_update` → `upsert_nav` |
| `index_eva` | `PRIMARY KEY (index_code, date)` | 指数估值每日快照（蛋卷） | `tasks.run_update` → `upsert_index_eva` |
| `signal` | `id` 自增；`UNIQUE (date, rule_id, fund_code, action)` | 规则引擎触发的信号 | `run_rules` → `add_signal` |
| `rule_state` | `PRIMARY KEY (rule_id, key)` | 规则冷却期与状态机（如止盈档位） | `run_rules` → `set_state` |
| `run_log` | `PRIMARY KEY (task, run_date)` | 每次批处理任务的运行摘要 | `tasks.py`（CLI 与 Web 共用）→ `log_run` |
| `txn` | `id` 自增；索引 `(code, date)` | 交易流水账本（买入/卖出/分红/红利再投/在途确认与撤销） | `ledger.add_transaction` → `insert_txn`；`ledger.void_transaction` → `void_txn` |
| `dca_plan` | `id` 自增；索引 `(code)` | 定投计划（金额、频率、起止、启用状态、下次生效日） | `backend/dca.py` → `insert_dca_plan / update_dca_plan` |
| `dca_exec` | `id` 自增；`UNIQUE (plan_id, date)` | 定投到期执行记录（关联在途买入流水，防重复扣款） | `backend/dca.py:apply_due_plans` → `insert_dca_exec` |
| `strategy_trigger_event` | `id` 自增；`UNIQUE (code, trigger_key, triggered_date)` | 逐只策略自定义触发条件的触发事件（如“站上 MA20 站稳 3 日”的确认日），用于历史回补与后续推送 | `strategy.sync_trigger_events` → `insert_trigger_events`（幂等） |

期初持仓（`shares / cost / platform / in_transit / tracked_index ...`）与规则阈值**不存数据库**，分别来自 `config/funds.yaml` 和 `config/rules.yaml`，由 `backend/config.py` 加载为 `Holding` / dict。`config/funds.yaml` 作为**期初持仓基线**，交易流水不直接改写它；当前有效持仓 = 期初基线 + `txn` 表中未作废流水按 `(date, id)` 升序重放（`backend/ledger.py`）。这样既保留原始的配置可追溯，又能让多笔交易追加与撤销可回放。`txn` 表只存操作流水（不含个人配置快照），但 `data/*.db` 仍被 `.gitignore` 排除、不入库。

## 2. DDL（与 `backend/db.py: SCHEMA` 保持一致）

```sql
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
    amount REAL DEFAULT 0,
    shares REAL DEFAULT 0,
    price REAL,
    fee_rate REAL NOT NULL DEFAULT 0,
    note TEXT DEFAULT '',
    voided INTEGER DEFAULT 0,
    voided_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_txn_code_date ON txn(code, date);

CREATE TABLE IF NOT EXISTS dca_plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    amount REAL NOT NULL,
    frequency TEXT NOT NULL DEFAULT 'daily',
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
    UNIQUE (plan_id, date)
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
```

> 数据库初始化由 `Database.__init__` 执行 `executescript(SCHEMA)`，全部为 `IF NOT EXISTS`，可重复打开；`txn` 为 v0.8 新增表，`dca_plan / dca_exec` 为 v0.9 新增表，`strategy_trigger_event` 为 2026-12-25 新增表，旧库首次打开时自动建表。v0.10 为 `txn` 增加 `fee_rate` 列，`Database._migrate()` 通过 `PRAGMA table_info(...)` 检查并 `ALTER TABLE ADD COLUMN` 幂等补列（默认 0，不改写旧流水）；v0.14.0 为 `strategy_trigger_event` 增加 `lookback / pct` 两列（旧事件为 NULL），其余无破坏性迁移。`schema_migrations` 当前版本为 1、2、3、4。

## 3. 字段口径

### 3.1 `nav` 基金净值

| 字段 | 类型 | 口径 |
|---|---|---|
| `code` | TEXT | 基金代码，6 位字符串（如 `013309`、`021540`），与 `funds.yaml` 的 `holdings[].code` 对应 |
| `date` | TEXT | 净值日期 `YYYY-MM-DD`（东八区）；QDII 通常比 A 股基金晚一天 |
| `unit` | REAL | 单位净值（元）；计算市值用此字段 |
| `acc` | REAL | 累计净值（元），仅参考，不参与市值计算 |
| `daily_pct` | REAL | 日涨跌，**小数**（`0.02` = +2%；抓取时由百分数 ÷100）；缺失为 NULL |

- 仅存**基金公司正式披露的单位净值**，不存盘中估值/估算净值。
- 写入：`INSERT ... ON CONFLICT(code,date) DO UPDATE`，重复抓取幂等。
- 查询：`nav_history(code, limit)` 返回按日期升序的最近 N 条；`latest_nav_map()` 取每只基金各自最新一天（不是全表最大日期），适配 QDII 日期差。

### 3.2 `index_eva` 指数估值快照

| 字段 | 类型 | 口径 |
|---|---|---|
| `index_code` | TEXT | 蛋卷指数代码（如 `SH000300`、`HKHSTECH`、`SP500`、`NDX`） |
| `date` | TEXT | 估值日期 `YYYY-MM-DD`（蛋卷返回 `MM-DD` 时按当年补全，跨年回退） |
| `name` | TEXT | 指数名称 |
| `pe` / `pb` | REAL | 指数 PE / PB |
| `pe_pct` / `pb_pct` | REAL | 历史百分位，**0~1 小数**（`0.03` = 3% 分位） |
| `dividend_yield` | REAL | 股息率，**小数**（`0.02` = 2%）；缺失 NULL |
| `eva_type` | TEXT | 蛋卷估值状态标签（如 `low` / `normal` / `high`） |
| `source` | TEXT | 数据来源标识（默认 `danjuan`） |

- 这是**指数**的估值数据，不是基金自身估值；主动型基金/无对应指数基金在配置里 `tracked_index: null`，不得拿指数 PE/PB 硬套。
- 蛋卷只提供**当前快照**，无历史分位序列；本项目每日 `update` 逐日沉淀 `index_eva` 历史，后续可据此自建滚动分位。
- 写入：`ON CONFLICT(index_code,date) DO UPDATE`，幂等。

### 3.3 `signal` 规则信号

| 字段 | 类型 | 口径 |
|---|---|---|
| `date` | TEXT | 信号日期，默认取持仓基金最新净值日期的最大值；可用 `check --date` 覆盖 |
| `rule_id` | TEXT | 规则 ID：`valuation_dca` / `grid` / `active_review` / `take_profit` / `rebalance` / `position_cap` |
| `fund_code` | TEXT | 基金代码；大类再平衡信号用 `cat:<category>`（如 `cat:bond`） |
| `action` | TEXT | 动作码，如 `dca_1.5x`、`grid_buy_l1` / `grid_sell_l1`、`active_review_drawdown`、`active_cap_alert`（v0.13.2，超上限提醒；旧 `active_trim` 保留兼容）、`take_profit_t1`、`rebalance_buy`、`rebalance_sell`、`position_cap` |
| `message` | TEXT | 面向用户的中文提示语（含金额/比例/理由） |
| `status` | TEXT | 默认 `new`，当前未做已读/处理状态流转 |
| `created_at` | TEXT | 本地时间 `YYYY-MM-DD HH:MM:SS` |

- **去重**：`UNIQUE (date, rule_id, fund_code, action)` + `INSERT OR IGNORE`；同一天重复跑 `daily` 不产生重复记录。`add_signal` 返回是否真正插入。
- 冷却期由 `rule_state.last_fired` + 规则 `cooldown_days` 控制，与 `signal` 去重互补（跨天频率控制）。

### 3.4 `rule_state` 规则状态

| 字段 | 类型 | 口径 |
|---|---|---|
| `rule_id` | TEXT | 规则 ID；慢网格状态使用固定键 `strategy_grid`（`key` 为基金代码） |
| `key` | TEXT | 状态键：冷却记录通常为基金代码 / `cat:<category>`；止盈状态机按基金代码保存档位 |
| `last_fired` | TEXT | 最近触发日期 `YYYY-MM-DD`（用于冷却计算） |
| `state_json` | TEXT | JSON 字符串，存放规则自定义状态：止盈 `{"tier": 1}`；慢网格 `{"anchor", "anchor_date", "step", "set_at", "last_review", "open_levels": [...], "last_zone", "history": [...]}`（`anchor` 为 P0，`open_levels` 记录各档已买入未卖出状态，`history` 保存自动/人工重设记录）；`last_fired` 不重复放入 |
| `updated_at` | TEXT | 更新时间 |

- `get_state` 返回 `{"last_fired": ..., **state_json}`；`state_json` 解析失败时仅忽略状态部分，不抛错。
- 维护提示：修改规则语义/清理测试数据时，可能需要同时清 `signal` 与 `rule_state` 后重跑 `check`，否则冷却期会阻止当日重算。

### 3.5 `run_log` 运行日志

| 字段 | 类型 | 口径 |
|---|---|---|
| `task` | TEXT | 任务名：`update` / `dca` / `check` / `report` / `daily`（Web 触发任务经 `tasks.run_task` 与 CLI 共用同一套 `run_log` 写入） |
| `run_date` | TEXT | 运行自然日 `YYYY-MM-DD` |
| `status` | TEXT | `ok`（全部成功）/ `partial`（部分基金失败）/ `failed` |
| `detail` | TEXT | 摘要，截断至 2000 字符（如 `nav_ok=33 nav_fail=0 eva=63 eva_err=None`） |
| `created_at` | TEXT | 本地时间 |

- 主键 `(task, run_date)`：同一天同一任务重复执行会**覆盖**为最后一次结果（不是追加审计日志）；需要逐次历史时看 `logs/` 文本日志。

### 3.6 `txn` 交易流水

| 字段 | 类型 | 口径 |
|---|---|---|
| `id` | INTEGER | 自增主键；重放顺序按 `(date, id)` 升序，同日按录入顺序 |
| `date` | TEXT | 交易日期 `YYYY-MM-DD`，默认今天，禁止晚于今天 |
| `code` | TEXT | 基金代码，必须存在于 `config/funds.yaml` 持仓 |
| `kind` | TEXT | `buy` 加仓/买入、`confirm` 在途确认、`sell` 止盈/卖出、`dividend` 现金分红、`reinvest` 红利再投 |
| `amount` | REAL | 金额（元，2 位小数）：买入实付（含费）/ 确认在途金额 / 卖出实际到手（可选，0 表示未知）/ 分红金额 / 再投金额（可选） |
| `shares` | REAL | 份额（4 位小数）：确认/卖出/再投份额；买入留空为 0（若同时给了 `price` 会在录入时按 `净申购金额/price` 估算后写入） |
| `price` | REAL | 确认净值（可选）；仅用于买入/确认/再投在未填份额时估算份额，卖出/分红为 NULL |
| `fee_rate` | REAL | 申购费率（小数，`0.0015` = 0.15%），仅 `buy` 使用，默认 0；按外扣法 `净申购金额 = amount / (1 + fee_rate)` 估算确认份额，成本仍记实付 `amount` |
| `note` | TEXT | 备注，最长 200 字，默认空串 |
| `voided` | INTEGER | 0 有效 / 1 已撤销（软删除，保留记录；查询只取 `voided=0`） |
| `voided_at` | TEXT | 撤销时间（本地时间），未撤销为 NULL |
| `created_at` | TEXT | 录入时间（本地时间 `YYYY-MM-DD HH:MM:SS`） |

**会计口径**（实现于 `backend/ledger.py: replay`）：

- 初始状态来自 `funds.yaml`：`shares / cost / in_transit`；`cost` 包含在途金额。
- `buy`：`cost += amount`；有份额则 `shares += shares`，无份额则 `in_transit += amount`。
- **买入自动确认（v0.10）**：`ledger._resolve_pending_buys` 在每次重放前动态推导，不改写原始流水。未确认买入（`shares=0`）若 `date < today`，查询该基金 `date` 当日或之后首个有效单位净值（不超过 `today`；非交易日/节假日顺延，QDII 净值未出则继续在途），按 `round(amount / (1+fee_rate) / unit, 4)` 确认份额并退出在途；当天的买入始终保持在途。若后续存在手动 `confirm` 流水，则按 `(date, id)` 先进先出消耗在途买入批次，被手动确认触及的批次不再自动确认，避免重复计份额；手动确认可在自动确认前覆盖实际到账份额。
- `confirm`：`in_transit -= amount`，`shares += shares`，`cost` 不变；`amount` 不得超过在途余额（容差 0.01）。
- `sell`：按**移动加权平均成本** `avg = (cost - in_transit) / shares` 减少成本 `shares_sold × avg`；卖光后 `shares=0`、`cost=in_transit`；若填了到手金额，`realized_pnl = amount - shares_sold × avg`。
- `dividend`：`cost -= amount`（允许为负），份额不变。
- `reinvest`：`shares += shares`，`cost` 不变。
- 任意流水导致份额/在途为负都会在重放时抛 `LedgerError`；新增前用完整重放预校验，撤销前用剩余流水模拟重放，失败则拒绝撤销。
- 无任何有效流水时，`effective_holdings` 直接返回 `cfg.holdings` 原对象，保证期初份额小数位与历史快照完全一致。

### 3.7 `dca_plan` 与 `dca_exec` 定投计划

| 字段（`dca_plan`） | 类型 | 口径 |
|---|---|---|
| `id` | INTEGER | 自增主键 |
| `code` | TEXT | 基金代码，必须在持仓中；同一基金同时最多一个 `enabled=1` 计划 |
| `amount` | REAL | 每次定投金额（元，2 位小数，`>0`） |
| `frequency` | TEXT | `daily` 每交易日 / `weekly` 每周 / `monthly` 每月 |
| `day_of_week` / `day_of_month` | INTEGER | 周计划星期（0=周一…6=周日）/ 月计划日期（1~28）；不适用为 NULL |
| `weekdays_only` | INTEGER | 1=仅交易日执行（默认；周计划不能选周六/日）；0=按自然日判断，但库中已有净值时实际仍只在净值日期执行 |
| `start_date` | TEXT | 计划开始日期，不可早于创建当天 |
| `active_from` | TEXT | 首次自动执行起算日：创建时为 `max(start_date, 创建次日)`；暂停后恢复重置为恢复次日，避免补暂停期 |
| `end_date` | TEXT | 可空；不能早于 `start_date` |
| `enabled` | INTEGER | 1 启用 / 0 停用（暂停或删除均置 0，保留历史） |
| `note` | TEXT | 备注，最长 200 字 |
| `created_at` / `updated_at` | TEXT | 本地时间 |

| 字段（`dca_exec`） | 类型 | 口径 |
|---|---|---|
| `id` | INTEGER | 自增主键 |
| `plan_id` | INTEGER | 对应 `dca_plan.id` |
| `date` | TEXT | 执行日期（到期交易日/交易日） |
| `txn_id` | INTEGER | 由 `ledger.add_transaction` 生成的在途买入流水 ID（`kind='buy', shares=0`）；该流水被撤销时该执行记录视为未生效 |
| `amount` | REAL | 本次执行金额（元） |
| `created_at` | TEXT | 执行时间 |

- 唯一约束 `(plan_id, date)` 保证同一计划同一天只扣一次；停服后补跑只会写一次。
- 交易日判定：优先使用 `nav` 表中已有净值日期（若库中已有任意净值）；初始空库退化为周一至周五。周末/非交易日跳过，不自动顺延。
- 执行写入的流水计入 `txn`（在途与成本）；下一交易日净值入库后由账本自动按净值确认份额，若需按平台实际到账份额修正，可用「今日操作 → 在途确认」覆盖（手动确认优先，不会重复计份额）。

### 3.8 `strategy_trigger_event` 策略自定义触发事件

| 字段 | 类型 | 口径 |
|---|---|---|
| `id` | INTEGER | 自增主键 |
| `code` | TEXT | 基金代码 |
| `trigger_key` | TEXT | 条件稳定身份：`buy:ma_above:ma=20:days=3`、`sell:ma_below:ma=60:days=5`、`buy:nav_below:nav=0.9500`、`buy:drawdown_below:lookback=60:pct=0.1200`、`sell:rebound_above:lookback=60:pct=0.1000` 等；不随配置中触发条件排序变化，便于去重与事件归属 |
| `trigger_idx` | INTEGER | 识别时该条件在 `strategy.yaml` 中的下标（仅作快照参考，不参与唯一约束） |
| `side` / `kind` | TEXT | `buy` / `sell`；`nav_above` / `nav_below` / `ma_above` / `ma_below` / `drawdown_below` / `rebound_above` |
| `label` | TEXT | 触发时配置的标签快照（后续改名不影响历史记录） |
| `ma` / `days` | INTEGER | `ma_above` / `ma_below` 的均线窗口与确认天数（如 20/3、60/5）；其余条件为 NULL |
| `lookback` / `pct` | INTEGER / REAL | v0.14 新增：`drawdown_below` / `rebound_above` 的回看交易日数与回撤/反弹阈值（小数）；其余条件与旧事件为 NULL |
| `triggered_date` | TEXT | 触发确认日 `YYYY-MM-DD`（均线条件为连续第 N 日；静态价位与回撤/反弹条件为首次达标日） |
| `nav` | REAL | 触发确认日单位净值 |
| `threshold_nav` | REAL | 触发确认日的阈值：均线值 / 静态净值 / 区间高点×(1−pct) 或区间低点×(1+pct) |
| `raw_amount_yuan` | REAL | 配置的计划金额快照（卖出按比例配置时为 0） |
| `ratio` | REAL | 卖出比例快照（无则 NULL） |
| `created_at` | TEXT | 事件写入数据库的本地时间；与 `triggered_date` 可能相差数天，表示补记/回补 |

- **唯一约束** `(code, trigger_key, triggered_date)` + `INSERT OR IGNORE`：同一基金同一条件同一次站稳周期只记一条；跌破均线后重新连续站稳 N 日，会产生新的 `triggered_date` 记录。
- **历史回补**：`strategy.sync_trigger_events(db, cfg)` 按该基金触发配置动态取足净值窗口（均线预热 `ma + days` / 区间回看 `lookback`，再加最近 `STRATEGY_EVENT_BACKFILL_DAYS = 90` 个自然日的保守缓冲；至少 260 条），识别最近 90 个自然日内所有历史触发日并幂等写入；打开看板（`GET /api/overview`）、`write_dashboard_static`、`run_update`、`run_check`、`run_report` 都会调用。首次升级 / 长时间未跑任务后，也能补记“当时确实触发过”的日期；v0.14.2 修复固定 260 条窗口导致 `ma=250` 预热不足、把窗口边界误记为触发日的问题。
- **不重写动作语义**：只有触发日等于最新净值日（`is_today`）才视为当日触发，继续由 `build_strategies` 给出 `action_kind=buy/sell`；更早的触发只展示为“历史触发（已过当时买点，不追）”，不会伪装成今天可追的买入建议。`build_strategies` 本身仍为只读，仅读取事件并附加到 `triggers[].events/last_event` 与 `strategies[].trigger_events`。

## 4. 读写路径与事务

| 操作 | 方法 | 说明 |
|---|---|---|
| 初始化 | `Database(path)` | 建目录、WAL/busy_timeout/foreign_keys、`executescript(SCHEMA)`（10 表，含 `schema_migrations`、`strategy_trigger_event`）、`_migrate()` 幂等补列（`txn.fee_rate/source/source_ref`、`strategy_trigger_event.lookback/pct`）与唯一幂等索引、归档 `drawdown_buy` 信号/状态、记录迁移版本（1–4） |
| 净值写入 | `upsert_nav(rows)` | 批量 `executemany` + 单次 `commit`；空列表返回 0 |
| 净值读取 | `nav_history / latest_nav / latest_nav_map / nav_on_or_before / nav_on_or_after` | 只读；`nav_on_or_after(code, date, end)` 取当日或之后首个有效单位净值，用于 T 日买入自动确认 |
| 估值写入 | `upsert_index_eva(rows)` | 批量 `executemany` + `commit` |
| 估值读取 | `latest_eva_map / latest_eva` | 每指数最新快照 |
| 信号写入 | `add_signal(...) / supersede_signals(date)` | `INSERT OR IGNORE` 返回是否新增；`supersede_signals` 把当日 `status='new'` 标为 `superseded`（账本变化重算前调用） |
| 信号读取 | `signals(date=None, limit=50, rule_ids=None, include_inactive=False) / signal_dates()` | 默认只返回 `status='new'`；报告/看板/推送传 `KNOWN_RULE_IDS` 过滤旧规则 |
| 状态读写 | `get_state / set_state` | UPSERT，`state_json` 自动 JSON 序列化 |
| 运行日志 | `log_run` | UPSERT，`detail[:2000]` |
| 流水写入 | `insert_txn(..., fee_rate=0, source='manual', source_ref=None)` → `id`；`txn_by_source_ref(source, source_ref)` | 单条 `INSERT`；`(source, source_ref)` 唯一部分索引保证 DCA 幂等 |
| 流水读取 | `txns(active_only=True)` | 默认只取 `voided=0`，按 `date ASC, id ASC`（重放顺序）；`ledger.list_transactions` 再按倒序取最近 N 条 |
| 事务上下文 | `with db.transaction():` | 最外层 `BEGIN IMMEDIATE`，内部 `_commit()` 延后到最外层提交；异常整体回滚（DCA 写入 `txn` + `dca_exec` 使用） |
| 流水撤销 | `void_txn(id)`、`remove_txn(id)` | `void_txn` 置 `voided=1` + `voided_at`（软删除）；`remove_txn` 仅用于插入后自检失败回滚，不对外 |
| 定投计划 | `insert_dca_plan / get_dca_plan / dca_plans / update_dca_plan` | 计划 CRUD（`enabled_only` 可选） |
| 定投执行 | `insert_dca_exec / dca_execs / dca_exec(plan_id, date)` | `(plan_id, date)` 唯一；查询执行记录并关联流水 `voided` 状态 |
| 触发事件写入 | `insert_trigger_events(events)` | 批量 `INSERT OR IGNORE`，按基金/条件/触发日幂等，返回实际新增条数 |
| 触发事件读取 | `trigger_events(codes=None, limit=None)` | 按 `triggered_date DESC, id DESC` 返回，可按基金代码过滤 |

- 未处于 `transaction()` 时每次写操作立即提交；处于事务上下文时统一在最外层提交/回滚。SQLite 单文件并启用 WAL/busy_timeout，写入并发仍由 CLI 单进程 + Web `_TASK_LOCK` 串行保证。
- `Database` 实现 `__enter__/__exit__`，CLI 与 Web 都使用 `with Database(cfg.db_path) as db:`。

## 5. 当前数据规模（2026-12-24 快照）

| 项 | 值 |
|---|---|
| 数据库文件 | `data/fundmon.db`（约 3.5 MB） |
| 持仓基金 | 33 只（支付宝 27 + 天天基金 6） |
| `nav` 行数 | 43,398 条（33 只基金全部入库，最新净值 2026-12-23） |
| `index_eva` | 63 个指数（最新估值日 2026-12-23） |
| `signal` | 13 条（最新信号日 2026-12-23） |
| `txn` | 条数随用户本地操作变化（真实流水不入库、不在文档记录明细）；表结构新增 `fee_rate` 列 |
| `dca_plan` / `dca_exec` | 0 条（尚未在真实库登记定投计划；需用户自行在实时看板录入每日限额） |

> 以上为本地运行态数据，会随每次 `update` 变化，仅作健康检查参考。

## 6. 变更与迁移约定（重要）

1. **禁止**在没有迁移方案与用户确认的情况下删除表/字段或改写历史数据。
2. 已新增 `schema_migrations(version, applied_at)` 记录已应用版本（当前 1、2、3）；新增表可用 `CREATE TABLE IF NOT EXISTS`。若需变更既有表结构（加列/改约束），必须先补一个幂等的轻量迁移函数（例如 `PRAGMA table_info(...)` 检查后再 `ALTER TABLE`），并在 `CHANGELOG.md` 与 `DATABASE.md` 记录；涉及数据回填时先备份 `data/fundmon.db`。
3. 排查/刷新当日信号时可执行（确认影响后再操作）：
   ```sql
   DELETE FROM signal WHERE date = 'YYYY-MM-DD';
   DELETE FROM rule_state WHERE rule_id = '...';
   ```
   修改组合宇宙（增删持仓）后若需重算当日再平衡信号，通常需要清理 `signal` 与 `rule_state` 后重跑 `python -m backend check`。
4. 测试必须使用临时目录的独立数据库（`tests/test_core.py: make_env`），严禁触碰 `data/fundmon.db`。
5. 真实持仓只存在 `config/funds.yaml`（已忽略）；数据库与报告虽也在忽略目录，仍需避免把个人金额贴到 issue/日志/仓库。

## 7. v0.10.1 技术审计迁移说明

- 新增列：`txn.source TEXT NOT NULL DEFAULT 'manual'`、`txn.source_ref TEXT`；新增唯一部分索引 `idx_txn_source_ref(source, source_ref) WHERE source_ref IS NOT NULL AND source_ref <> ''`。
- 新库 `txn.kind`、`dca_plan.frequency` 带 CHECK，`dca_exec.txn_id` 带外键 `REFERENCES txn(id)`；旧库通过幂等加列/索引迁移，不重建表。
- `_migrate()` 将 `rule_id='drawdown_buy'` 的 `status='new'` 信号标记为 `archived`，并删除该旧规则的 `rule_state`；其他历史行不改写。
- `txn.pending` 不是数据库列：由 `ledger._resolve_pending_buys` 结合自动确认/手动确认 FIFO 动态派生，手动确认覆盖后原买入不再标记在途。
