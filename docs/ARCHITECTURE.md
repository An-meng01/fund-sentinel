# 技术架构（ARCHITECTURE）

> 当前版本：v0.8（交易流水 / 今日操作录入）
> 说明：在 v0.5（多平台持仓与在途金额）与 v0.6/v0.7（目录重构与 P1 技术债清理）基础上，新增交易账本与持仓重算
> 更新日期：2026-12-24
> 相关文档：`DATABASE.md`、`API.md`、`DECISIONS.md`、`ARCHITECTURE_REVIEW.md`

## 1. 架构总览

纯 Python 本地单体应用 + 单文件原生前端，无 Node 构建、无 Docker、无外部数据库服务：

```
┌──────────────────────────────┐        ┌──────────────────────────────┐
│ 天天基金 pingzhongdata       │        │ 蛋卷基金 index_eva/dj        │
│ 单位净值 / 累计净值 / 日涨跌  │        │ 指数 PE/PB/分位快照          │
└──────────────┬───────────────┘        └──────────────┬───────────────┘
               │ urllib (UA + Referer)                 │ urllib (UA)
               ▼                                       ▼
        backend/fetch/eastmoney.py             backend/fetch/danjuan.py
               │                                       │
               └──────────────┬────────────────────────┘
                              ▼
                     backend/db.py（SQLite: data/fundmon.db）
        nav / index_eva / signal / rule_state / run_log / txn
                              ▲
        config/*.yaml ──▶ backend/config.py ◀── backend/ledger.py（交易流水重放/校验/有效持仓）
                              │
        ┌─────────────────────┼─────────────────────────────┐
        ▼                     ▼                             ▼
   backend/calc.py      backend/rules.py              backend/radar.py
   组合快照/回撤/倍数    五类规则+冷却+状态机           全市场低位排序
        │                     │                             │
        └──────────┬──────────┴─────────────┬───────────────┘
                   ▼                        ▼
          backend/report.py          backend/web.py（视图数据组装 + HTTP 服务）
          Markdown 日报                     │             │
                   │                         │             ▼
          backend/notify.py          frontend/index.html（单页原生 HTML/CSS/JS，含「今日操作」录入与最近流水撤销）
          飞书 webhook（可选）               │
                   │                         ▼
          backend/cli.py  ──▶  update/check/report/radar/push/daily/serve/dashboard/status
```

**运行形态**

1. **CLI 批处理**：`python -m backend <cmd>`（`scripts/daily.bat` 每日 21:20 调 `daily`）。
2. **本地 Web 服务**：`python -m backend serve` 启动标准库 `ThreadingHTTPServer`（默认 `127.0.0.1:8765`），内存中按请求组装数据并托管 `frontend/index.html`。
3. **离线静态快照**：`python -m backend dashboard` 把数据嵌入 `frontend/index.html` 的占位符 `__BOOT_DATA__`，输出 `reports/dashboard.html`，双击可看。

## 2. 目录结构

```
fund_platform/
├── AGENTS.md                     # AI/开发者必须遵守的项目规范（最高优先级）
├── README.md                     # 使用说明与快速开始
├── pyproject.toml                # 包元数据、依赖（仅 PyYAML）、fundmon 控制台入口
├── config/                       # 运行配置（YAML）
│   ├── settings.yaml             # 路径、抓取、报告、推送、日志配置
│   ├── rules.yaml                # 五类规则与阈值
│   ├── funds.example.yaml        # 持仓模板（份额/成本/在途置 0，入库）
│   └── funds.yaml                # 真实持仓（.gitignore，禁止入库）
├── backend/                      # Python 后端包
│   ├── __init__.py               # 版本号
│   ├── __main__.py               # python -m backend 入口
│   ├── cli.py                    # 命令行参数解析、日志初始化与控制台输出
│   ├── config.py                 # YAML 加载、默认值合并、Config/Holding 模型
│   ├── db.py                     # SQLite 建表与读写（唯一数据访问层）
│   ├── ledger.py                 # 交易账本：流水校验/重放、有效持仓、最近记录与撤销
│   ├── fetch/
│   │   ├── __init__.py
│   │   ├── eastmoney.py          # 天天基金 pingzhongdata 抓取与解析
│   │   └── danjuan.py            # 蛋卷指数估值抓取与规范化
│   ├── calc.py                   # 组合快照、市值/盈亏、大类/平台汇总、回撤、定投倍数
│   ├── rules.py                  # 五类规则、去重、冷却期、止盈状态机
│   ├── radar.py                  # 低位指数雷达
│   ├── presenters.py             # 信号展示唯一事实来源（规则名/动作文案/信号对象）
│   ├── report.py                 # Markdown 日报渲染与落盘
│   ├── notify.py                 # 飞书 webhook 推送（可选）
│   ├── dashboard.py              # 看板视图数据组装、HTML 渲染、静态快照
│   ├── tasks.py                  # 任务编排唯一实现（run_update/check/report/daily/run_task/apply_transaction/void_transaction）
│   └── web.py                    # HTTP 传输层（Handler 与 serve）
├── frontend/
│   └── index.html                # 单页看板（CSS/JS 全部内联，0 外部 URL）
├── tests/
│   └── test_core.py              # 离线单元测试（当前 23 个用例）
├── scripts/
│   ├── daily.bat                 # 每日任务入口（python -m backend daily）
│   ├── start_dashboard.bat       # 双击启动本地看板（python -m backend serve）
│   └── register_task.ps1         # 注册 Windows 计划任务 FundSentinel
├── docs/                         # 长期文档
│   ├── PRODUCT.md
│   ├── ARCHITECTURE.md
│   ├── DATABASE.md
│   ├── API.md
│   ├── DECISIONS.md
│   ├── ROADMAP.md
│   └── ARCHITECTURE_REVIEW.md
├── project-memory/               # AI 交接与过程记忆
│   ├── CURRENT_STATE.md
│   ├── TASKS.md
│   ├── CHANGELOG.md
│   └── HANDOFF.md
├── data/                         # 运行时 SQLite（忽略）
├── logs/                         # 运行日志（忽略）
└── reports/                      # 日报与静态看板（忽略）
```

## 3. 分层与依赖规则

依赖方向只能自上而下（详见 `ARCHITECTURE_REVIEW.md` 第 2 节硬约束）：

| 层 | 模块 | 职责 | 不允许 |
|---|---|---|---|
| 抓取层 | `backend/fetch/*` | HTTP 请求、解析、字段规范化、重试 | 读写 DB、依赖 config、写业务规则 |
| 存储层 | `backend/db.py` | 建表、UPSERT、查询、日志/状态存取 | 业务计算、网络 |
| 配置层 | `backend/config.py` | 合并默认配置、加载三份 YAML、提供路径/持仓/规则访问 | 业务规则、隐式写数据 |
| 领域层 | `calc.py` `ledger.py` `rules.py` `radar.py` | 组合快照、交易账本重放与有效持仓、指标、规则判定、低位排序 | 网络、HTML/Markdown 拼接、依赖 web/cli；`ledger.py` 只通过传入的 `Database` 读写流水，不直接拼 SQL |
| 展示层 | `presenters.py` `report.py` `notify.py` `dashboard.py` `web.py` | 信号文案、日报/推送、看板数据组装与静态快照、HTTP 服务 | 反向定义领域规则；信号动作文案/对象描述只能经 `presenters.py`；`web.py` 不直接组装视图数据 |
| 编排层 | `tasks.py` `cli.py` `__main__.py` | 任务流水线、参数解析、控制台输出 | 在参数解析里堆业务；同一流水线在 CLI 与 Web 各复制一份（统一调用 `tasks.py`） |
| 前端 | `frontend/index.html` | 渲染、交互、图表、格式化 | 复制业务计算、外部 CDN/构建依赖 |

**路径解析约定**

- 包内 `ROOT = Path(__file__).resolve().parent.parent`（`backend/config.py`），即仓库根目录 `E:\fund_platform`；CLI `--root` 可覆盖。
- `Config.path(key)` 把 `settings.yaml` 的 `paths.*` 相对路径解析到 `root` 下（`config/funds.yaml`、`config/rules.yaml`、`data/fundmon.db`、`reports`）；`log_dir` 默认 `logs`。
- 前端文件固定从仓库根 `frontend/index.html` 读取（`backend/dashboard.py: FRONTEND_DIR / "index.html"`）。
- 运行时不在仓库根以外写文件；`data/`、`logs/`、`reports/` 已 `.gitignore`。

## 4. 核心数据流

### 4.1 每日流水线（`python -m backend daily`，实现于 `backend/tasks.py`）

1. `tasks.run_update`：遍历 `cfg.holdings` 抓取净值 → `db.upsert_nav`；再抓蛋卷估值 → `db.upsert_index_eva`；记录 `run_log(update)`。单只失败仅记录，不中断。
2. `tasks.run_check`：`portfolio_snapshot(db, cfg)` 取最新快照 → 以快照最新净值日期为信号日期（默认）→ `run_rules` 按 `RULE_FUNCS` 顺序执行五类规则，写入 `signal`（`UNIQUE(date, rule_id, fund_code, action)` 去重）与 `rule_state`（冷却/档位）。返回 `{"date", "created", "new"}`。
3. `tasks.run_report`：`build_report` 读取快照、持仓、信号、估值、定投倍数、雷达，写入 `reports/daily-YYYY-MM-DD.md`。
4. 静态看板：`dashboard.write_dashboard_static` 生成 `reports/dashboard.html`（失败仅告警，不阻断 daily）。
5. `notify.push`：按 `settings.notify.channel` 发送当日信号（默认 `enabled: false`）。
6. 记录 `run_log(daily)`（detail 为 `signals=… report=… push=…`）并写日志到 `logs/fundmon.log` / `logs/daily.log`。

`tasks.run_daily` 是唯一完整流水线；CLI 的 `daily` 子命令与 Web `POST /api/run {"task":"daily"}` 共用它。

### 4.2 Web 看板（`serve`，`backend/web.py` 仅传输层）

- `GET /`：`dashboard.render_dashboard({"live": True})` 返回注入 boot 占位符的前端单页；前端启动后调用 `/api/overview` 获取实时数据。
- `GET /api/overview`：`dashboard.build_dashboard_data` 组装 `total / platforms / categories / signals / dca / positions / radar / transactions / nav_series?`（`include_nav=False`），信号展示字段来自 `presenters.py`。
- `GET /api/nav?code=&days=`：单只持仓基金近 N 个交易日净值序列（校验代码属于持仓，days 限 20~4000）。
- `GET /api/transactions` / `POST /api/transactions` / `DELETE /api/transactions/<id>`：最近流水、录入操作、撤销操作；写操作经 `tasks.apply_transaction / void_transaction` 串行执行。
- `POST /api/run`：`tasks.run_task` 串行执行 `update / check / report / daily`，并刷新静态快照（`tasks._TASK_LOCK` 防并发）。
- 只监听 `127.0.0.1`，无鉴权（本地个人工具定位）；关闭命令行窗口即停止。

### 4.3 交易流水与持仓重算（v0.8）

1. `config/funds.yaml` 是**期初持仓基线**（`shares / cost / in_transit`），账本不改写 YAML。
2. `ledger.add_transaction` 校验输入（基金在持仓中、类型合法、日期不晚于今天、金额/份额/净值非负且有限），归一化精度后把现有有效流水 + 新流水交给 `ledger.replay` 全量重放预校验；校验通过才 `db.insert_txn`，随后自检读取，异常时 `db.remove_txn` 回滚。
3. `ledger.replay` 按 `(date, id)` 升序模拟股票型基金账本：买入计入成本/份额或在途、在途确认转份额、卖出按移动加权平均成本扣减并算已实现盈亏、现金分红冲减成本、红利再投增加份额。任何导致份额/在途不足的序列都会抛 `LedgerError`。
4. `calc.portfolio_snapshot` 通过 `ledger.effective_holdings(db, cfg)` 取有效持仓（无流水时原样返回 `cfg.holdings`）；`dashboard`/`report` 自动反映最新市值、占比、信号与操作记录。
5. `tasks.apply_transaction / void_transaction` 在 `_TASK_LOCK` 内写入/撤销后，依次执行 `run_check → run_report → write_dashboard_static`（不联网抓净值），实现“录入后看板/日报/信号自动更新”。
6. 撤销是软删除（`voided=1`）；撤销前先模拟重放剩余流水，若会导致后续流水失效（如先卖超）则拒绝撤销并返回 400。

### 4.4 离线快照（`dashboard` / `daily`）

`dashboard.write_dashboard_static` 调用 `build_dashboard_data(include_nav=True)`，序列化为 JSON 替换 `frontend/index.html` 中的 `__BOOT_DATA__`，生成自包含 `reports/dashboard.html`。离线快照不提供写操作：前端依据 `live=false` 隐藏任务按钮与「今日操作」卡片，且不发请求。数据中虽携带 `transactions` 字段，仅作快照内容的一部分，不在离线页展示入口。

## 5. 模块关键实现说明

- **`config.py`**：`_deep_merge(DEFAULTS, user_settings)`；`Holding` dataclass 字段包含 `platform`（默认 `alipay`）、`in_transit`（默认 0）、`note`；`Config` 提供 `db_path/reports_dir/log_dir/holding_map/category_labels/platform_labels/category_targets/tracked_codes/tracked_indices/rule`。
- **`db.py`**：`SCHEMA` 六张表（`nav / index_eva / signal / rule_state / run_log / txn`）；`Database` 支持上下文管理器；`nav`/`index_eva` UPSERT；`signal` 唯一约束去重；`rule_state` 存 `last_fired` 与 `state_json`；`txn` 提供 `insert_txn / txns / void_txn / remove_txn`。
- **`ledger.py`**：交易账本领域模块；`KINDS / KIND_LABELS / LedgerError / HoldingState`、`replay(holdings, txns)`、`effective_holdings(db, cfg)`、`add_transaction / list_transactions / void_transaction`。所有会计口径（移动加权成本、在途、已实现盈亏）集中在这里，其他模块不重复计算。
- **`calc.py`**：`portfolio_snapshot` 的持仓来源改为 `effective_holdings(db, cfg)`；`Position` 含 `market_value = shares × unit + in_transit`；`total_ret` 仅在 `total_cost > 0` 时计算，避免成本为负时收益率方向失真。
- **`rules.py`**：五个规则函数统一签名 `rule_xxx(db, cfg, rule, today, snap, out)`，注册在 `RULE_FUNCS`；内置冷却期检查与 `signal` 去重；止盈为状态机（`state.tier` 向上推进，`gain < reset_below` 重置）。
- **`radar.py`**：读取最新 `index_eva` 快照，按 `pe_pct` 升序；标记是否被持仓 `tracked_index` 引用；可过滤 `max_percentile` 与 `exclude_types`。
- **`presenters.py`**：纯展示辅助模块，无内部依赖；`RULE_NAMES` / `ACTION_LABELS` / `rule_name()` / `action_label()` / `signal_object()`。`report.py`、`dashboard.py`、`notify.py` 对规则名、动作文案、信号对象（基金名（代码）或大类名（大类））只调用它。
- **`report.py`**：生成中文 Markdown 日报；包含账户概览（平台分布、在途金额、最好/最差）、最近操作记录（最近 10 笔）、今日信号、大类配置表、估值定投倍数、持仓明细（平台/在途）、低位雷达、口径说明与免责声明。
- **`notify.py`**：仅当 `notify.enabled` 且 `webhook` 非空时发送；无信号默认不打扰（可配 `send_when_no_signal`）。
- **`dashboard.py`**：`build_dashboard_data(db, cfg, include_nav=False)`、`render_dashboard(boot)`、`write_dashboard_static(db, cfg)`；持有 `FRONTEND_DIR / INDEX_FILE / BOOT_TOKEN / NAV_POINTS_STATIC`，依赖 `presenters.py` 与 `frontend/index.html`；总览数据包含最近 30 条 `transactions`。
- **`tasks.py`**：`TASKS`、`_TASK_LOCK`、`run_update`、`run_check`、`run_report`、`run_daily`、`run_task`、`apply_transaction`、`void_transaction`；CLI、Web API、计划任务共用的唯一流水线实现，只返回结构化结果，不打印。
- **`web.py`**：仅 HTTP 传输层：`make_handler(root)` 与 `serve(...)`；路由调用 `dashboard` 与 `tasks`，不承担视图组装与任务编排；新增 `GET/POST /api/transactions`、`DELETE /api/transactions/<id>` 与 `_read_json` 校验。
- **`cli.py`**：9 个子命令：`update / report / check / radar / push / daily / serve / dashboard / status`；只做参数解析、日志初始化与调用 `tasks`/`dashboard`/`radar`，并负责控制台输出。

## 6. 配置与运维

- `config/settings.yaml`：`paths`、`valuation`（low/high 阈值）、`fetch`（timeout/retry/sleep/user_agent）、`radar`、`report`、`notify`、`log_dir`。
- `config/rules.yaml`：五类规则开关、阈值、绑定关系（`valuation_dca.bindings` 把指数映射到主定投基金）。
- `config/funds.yaml`：`category_labels`、`platform_labels`、`category_targets`、`holdings`、`watch_indices`。
- 定时任务：Windows 计划任务 `FundSentinel` 每天 21:20 运行 `scripts/daily.bat`；注册脚本 `scripts/register_task.ps1`（UTF-8 BOM，避免 PowerShell 5.1 中文乱码）。
- 看板入口：桌面快捷方式 `基金哨兵看板.lnk` → `scripts/start_dashboard.bat` → `python -m backend serve`。

## 7. 错误处理与日志

- 抓取层对 HTTP/解析错误抛 `FetchError`（或 `urllib` 异常），带代码与原因；`tasks.run_update` 捕获后记录失败列表，不阻断其他基金。
- 估值抓取失败记录 `eva_err`，仍完成净值部分并把运行状态记为 `partial`。
- Web API 捕获异常返回 `{"ok": false, "message": ...}` 与对应 HTTP 状态码（400/404/500）；`tasks._TASK_LOCK` 串行锁避免并发写库。
- 日志：`logs/fundmon.log`（CLI 全部输出）与 `logs/daily.log`（计划任务重定向，UTF-8 环境变量 `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`）。
- 数据源为公开非官方接口，改版/限流风险已记录在 README 已知限制。

## 8. 扩展点

| 需求 | 扩展方式 |
|---|---|
| 新增规则类型 | `backend/rules.py` 写 `rule_xxx(...)` → 注册 `RULE_FUNCS` → `config/rules.yaml` 加条目 → 补测试与 `PRODUCT.md`/`API.md` 说明 |
| 新增数据源 | `backend/fetch/` 新模块，返回与 `nav`/`index_eva` 一致字段并在 `tasks.run_update` 调用（保持抓取层不碰 DB） |
| 新增信号展示文案 | 只改 `backend/presenters.py`；`report.py`、`dashboard.py`、`notify.py` 自动同步 |
| 新增任务类型 | 在 `backend/tasks.py` 定义 `run_xxx` 并登记 `TASKS` / `run_task`；CLI 仅加参数与输出 |
| 新增推送渠道 | `backend/notify.py` 实现 `send_xxx` 并在 `push()` 按 `channel` 分发 |
| 新增平台 | `config/funds.yaml` 的 `platform_labels` 增名称；前端标签样式在 `frontend/index.html` 按需扩展 |
| 新增子命令 | `backend/cli.py` 参数 + 处理函数；业务逻辑放对应层，不写进 parser |
| 回测 | 规则只依赖 `nav` / `index_eva` / `rule_state`，可按交易日向前重放 `run_rules` |

## 9. 当前技术债与架构审查

架构审查机制见 `docs/ARCHITECTURE_REVIEW.md`（每完成独立功能 / 每 10 提交 / 每 14 天必查）。截至 2026-12-24 v0.8 复查：
- 已关闭：AR-20261224-1（信号展示重复，现统一由 `presenters.py` 提供）、AR-20261224-2（流水线重复，现统一由 `tasks.py` 提供）。
- 仍保留 P2：AR-20261224-3（测试覆盖空白：config/db/notify/fetch/CLI 细项；交易账本与 HTTP 交易流程已补 4 个用例）、AR-20261224-4（前端单文件体量监控，当前 `frontend/index.html` 约 1,442 行，接近 1,500 行阈值，下一次大改前需评估拆分）。
- v0.8 新增检查项：交易账本口径只在 `ledger.py` 实现、写操作统一走 `tasks._TASK_LOCK`、撤销/异常路径有回滚或前置校验、无真实交易数据进入测试或仓库。