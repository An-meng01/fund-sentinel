# 技术架构（ARCHITECTURE）

> 当前版本：v0.14.2（v0.14.0 触发词表/研究字段/lint/dossier；v0.14.1 dossier 有效持仓与 lint L12；v0.14.2 策略触发事件回补与实时评估按配置动态取足均线预热窗口）
> 说明：在 v0.12 组合分析/数据状态/备份/策略 what-if 与前端源拆分基础上，纯前端新增基金详情页并复用 `/api/overview` 与 `/api/nav`；2026-12-25 新增 `strategy_trigger_event` 表与 `strategy.sync_trigger_events`，在任务和打开看板时幂等回补最近 90 天自定义策略触发事件（不改净值/交易/信号/动作语义）；2026-12-26 v0.14.2 修复固定 260 条窗口对 `ma=250` 回补与长确认日评估预热不足的问题。
> 更新日期：2026-12-26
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
                              │                         ▲
                              │                 backend/dca.py（定投计划 CRUD + 到期写入流水）
                              │
        ┌─────────────────────┼───────────────────────────────┐
        ▼                     ▼                               ▼
   backend/calc.py      backend/strategy.py            backend/rules.py
   组合快照/综合估值分  逐只角色/网格锚点/金额元+占比   六类规则+冷却+网格状态机
        │                     │                               ▲
        └──────────┬──────────┴─────────────┬─────────────────┘
                   ▼                        ▼
          backend/report.py          backend/dashboard.py → backend/web.py
          Markdown 日报              看板数据/静态快照        HTTP 服务
```

**运行形态**

1. **CLI 批处理**：`python -m backend <cmd>`（`scripts/daily.bat` 每日 21:20 调 `daily`）。
2. **本地 Web 服务**：`python -m backend serve` 启动标准库 `ThreadingHTTPServer`（默认 `127.0.0.1:8765`），按请求组装数据并把 `frontend/{index.html,styles.css,app.js}` 内联渲染为单页 HTML。
3. **离线静态快照**：`python -m backend dashboard` 把数据嵌入渲染后单文件 HTML 的 `__BOOT_DATA__` 占位，输出 `reports/dashboard.html`，双击可看。

## 2. 目录结构

```
fund_platform/
├── AGENTS.md                     # AI/开发者必须遵守的项目规范（最高优先级）
├── README.md                     # 使用说明与快速开始
├── pyproject.toml                # 包元数据、依赖（仅 PyYAML）、fundmon 控制台入口
├── config/                       # 运行配置（YAML）
│   ├── settings.yaml             # 路径、抓取、报告、推送、日志配置
│   ├── rules.yaml                # 六类规则与阈值
│   ├── strategy.example.yaml     # 逐只策略/网格预算模板（入库）
│   ├── strategy.yaml             # 逐只角色与预算（.gitignore，禁止入库）
│   ├── funds.example.yaml        # 持仓模板（份额/成本/在途置 0，入库）
│   └── funds.yaml                # 真实持仓（.gitignore，禁止入库）
├── backend/                      # Python 后端包
│   ├── __init__.py               # 版本号
│   ├── __main__.py               # python -m backend 入口
│   ├── cli.py                    # 命令行参数解析、日志初始化与控制台输出
│   ├── config.py                 # YAML 加载、默认值合并、Config/Holding 模型
│   ├── db.py                     # SQLite 建表与读写（唯一数据访问层）
│   ├── ledger.py                 # 交易账本：流水校验/重放、有效持仓、最近记录与撤销
│   ├── dca.py                    # 定投计划：CRUD、交易日判定、到期自动写入在途流水
│   ├── strategy.py               # 逐只策略：角色、慢网格锚点/三档、风险预算、锚点复核/重设、what-if、触发词表（v0.14：ma_below/drawdown_below/rebound_above）
│   ├── dossier.py                # 单只基金研究证据包（v0.14）：净值/均线/回撤/波动/相关性/估值快照/当前策略与触发 → Markdown；v0.14.1 份额/成本统一取有效持仓并写明预算与执行口径
│   ├── lint.py                   # 策略配置静态检查（v0.14）：规则族/证据/失效条件/重复触发/预算/同质化/证据过期；v0.14.1 新增 L12 总成本预算校验（CLI 传 DB 取有效成本）
│   ├── analytics.py              # 组合分析：当前持仓回溯曲线、收益风险指标、集中度、账本 XIRR、四维体检
│   ├── status.py                 # 数据状态：净值/估值新鲜度、任务/报告/待确认/备份状态与问题列表
│   ├── backup.py                 # 备份与恢复：SQLite 一致性快照 + 配置 zip、manifest 校验、pre-restore
│   ├── fetch/
│   │   ├── __init__.py
│   │   ├── eastmoney.py          # 天天基金 pingzhongdata 抓取与解析
│   │   └── danjuan.py            # 蛋卷指数估值抓取与规范化
│   ├── calc.py                   # 组合快照、市值/盈亏、大类/平台汇总、回撤、综合估值分、再平衡带宽
│   ├── rules.py                  # 六类规则、去重、冷却期、止盈/慢网格状态机
│   ├── radar.py                  # 低位指数雷达
│   ├── presenters.py             # 信号展示唯一事实来源（规则名/动作文案/信号对象）
│   ├── report.py                 # Markdown 日报渲染与落盘
│   ├── notify.py                 # 飞书 webhook 推送（可选）
│   ├── dashboard.py              # 看板视图数据组装、HTML 渲染、静态快照
│   ├── tasks.py                  # 任务编排唯一实现（run_update/check/report/daily/run_task/apply_transaction/void_transaction）
│   └── web.py                    # HTTP 传输层（Handler 与 serve）
├── frontend/
│   ├── index.html                # 看板骨架（含 /*__STYLE__*/ 与 /*__APP__*/ 占位符、__BOOT_DATA__）
│   ├── styles.css                # 全部样式（深浅色、多展示页、分析页组件、响应式）
│   └── app.js                    # 全部原生 JS（hash 路由、渲染、图表、交易/定投/备份交互）
├── tests/
│   ├── test_core.py              # 离线单元测试（核心逻辑）
│   ├── test_trigger_events.py    # 触发事件回补/去重（v0.13.2 补充）
│   ├── test_v014.py              # v0.14.0 新增测试（触发词表扩展/迁移/lint/dossier，含 v0.14.1 L12/有效持仓与 v0.14.2 MA250 回补/动态窗口回归）
│   └── test_v012.py              # v0.12 新增测试（分析/状态/备份/策略 what-if/网格上限 18 个用例）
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
| 领域层 | `calc.py` `ledger.py` `dca.py` `strategy.py` `dossier.py` `lint.py` `rules.py` `radar.py` `analytics.py` `status.py` `backup.py` | 组合快照、交易账本重放与有效持仓、定投计划执行、逐只角色/网格锚点与金额/触发评估、证据包汇总、策略配置静态检查、指标、规则判定、低位排序、组合回溯/体检、数据状态、备份校验恢复 | 网络、HTML/Markdown 拼接、依赖 web/cli；领域模块只通过传入的 `Database` 读取，不直接拼 SQL；`backup.py` 仅负责文件/数据库快照与配置替换（`dossier.py` 负责证据包 Markdown 渲染与落盘，仅写 `reports/dossiers/`） |
| 展示层 | `presenters.py` `report.py` `notify.py` `dashboard.py` `web.py` | 信号文案、日报/推送、看板数据组装（含 `data_status/analytics`）与静态快照、HTTP 服务 | 反向定义领域规则；信号动作文案/对象描述只能经 `presenters.py`；`web.py` 不直接组装视图数据 |
| 编排层 | `tasks.py` `cli.py` `__main__.py` | 任务流水线、参数解析（含 backup/restore）、控制台输出 | 在参数解析里堆业务；同一流水线在 CLI 与 Web 各复制一份（统一调用 `tasks.py`） |
| 前端 | `frontend/index.html` `frontend/styles.css` `frontend/app.js` | 渲染、交互、图表、格式化 | 复制业务计算、外部 CDN/构建依赖；源文件拆分但 `render_dashboard` 输出仍须单文件离线可用 |

**路径解析约定**

- 包内 `ROOT = Path(__file__).resolve().parent.parent`（`backend/config.py`），即仓库根目录 `E:\fund_platform`；CLI `--root` 可覆盖。
- `Config.path(key)` 把 `settings.yaml` 的 `paths.*` 相对路径解析到 `root` 下（`config/funds.yaml`、`config/rules.yaml`、`data/fundmon.db`、`reports`）；`log_dir` 默认 `logs`。
- 前端文件固定从仓库根 `frontend/` 读取（`backend/dashboard.py: FRONTEND_DIR / {"index.html","styles.css","app.js"}`），渲染时内联为单文件 HTML。
- 运行时不在仓库根以外写文件；`data/`、`logs/`、`reports/` 已 `.gitignore`。

## 4. 核心数据流

### 4.1 每日流水线（`python -m backend daily`，实现于 `backend/tasks.py`）

1. `tasks.run_update`：遍历 `cfg.holdings` 抓取净值 → `db.upsert_nav`；再抓蛋卷估值 → `db.upsert_index_eva`；调用 `strategy.sync_trigger_events` 回补/写入最近策略触发事件；记录 `run_log(update)`。单只失败仅记录，不中断。
2. `tasks.run_dca`：`dca.apply_due_plans` 把所有启用中计划在到期交易日写入在途 `buy` 流水（`dca_exec` 幂等）并记录 `run_log(dca)`；在 `run_daily` 中随后统一跑规则/日报/看板，Web 单步任务 `dca` 则额外执行 `run_check → run_report → write_dashboard_static`。
3. `tasks.run_check`：`portfolio_snapshot(db, cfg)` 取最新快照 → 以快照最新净值日期为信号日期（默认）→ `run_rules` 按 `RULE_FUNCS` 顺序执行六类规则（`valuation_dca / grid / active_review / take_profit / rebalance / position_cap`），写入 `signal` 与 `rule_state`（冷却/止盈档位/网格锚点与未平仓档位）；调用 `strategy.sync_trigger_events` 幂等写入策略触发事件。返回 `{"date", "created", "new", "trigger_events"}`。
4. `tasks.run_report`：先 `sync_trigger_events`，再由 `build_report` 读取快照、持仓、信号、定投计划、逐只策略、估值、定投倍数、雷达，写入 `reports/daily-YYYY-MM-DD.md`。
5. 静态看板：`dashboard.write_dashboard_static` 先 `sync_trigger_events` 再生成 `reports/dashboard.html`（失败仅告警，不阻断 daily）。
6. `notify.push`：按 `settings.notify.channel` 发送当日信号（默认 `enabled: false`）。
7. 记录 `run_log(daily)`（detail 为 `signals=… report=… push=…`）并写日志到 `logs/fundmon.log` / `logs/daily.log`。

`tasks.run_daily` 是唯一完整流水线；CLI 的 `daily` 子命令与 Web `POST /api/run {"task":"daily"}` 共用它。

### 4.2 Web 看板（`serve`，`backend/web.py` 仅传输层）

- `GET /`：`dashboard.render_dashboard({"live": True})` 返回注入 boot 占位符的前端单页；前端启动后调用 `/api/overview` 获取实时数据。
- `GET /api/overview`：`dashboard.build_dashboard_data` 组装 `total / platforms / categories / signals / dca / dca_plans / strategies / strategy_summary / positions / radar / transactions / data_status / analytics / nav_series?`（`include_nav=False`），信号展示字段来自 `presenters.py`，策略由 `strategy.build_strategies` 纯读取计算，`data_status` 来自 `status.build_data_status`，`analytics` 来自 `analytics.build_analytics`（只读）。
- `GET /api/backup`（v0.12）：调用 `backup.create_backup(cfg)` 生成 zip（`backups/` 下的新文件），以 `application/zip` + `Content-Disposition: attachment` 返回；失败返回 JSON 错误。
- `GET /api/nav?code=&days=`：单只持仓基金近 N 个交易日净值序列（校验代码属于持仓，days 限 20~4000）。
- `GET /api/transactions` / `POST /api/transactions` / `DELETE /api/transactions/<id>`：最近流水、录入操作、撤销操作；写操作经 `tasks.apply_transaction / void_transaction` 串行执行。
- `GET/POST /api/dca-plans`、`PATCH/DELETE /api/dca-plans/<id>`：定投计划列表、新建、修改/暂停/恢复、软停用；经 `tasks.apply_dca_plan / update_dca_plan / disable_dca_plan` 串行执行并刷新分析。
- `POST /api/strategy/reset-anchor`：人工重设网格锚点（`tasks.reset_grid_anchor` → `strategy.reset_grid_anchor`，受下跌/高估值保护，保留历史）。
- `POST /api/run`：`tasks.run_task` 串行执行 `update / dca / check / report / daily`，并刷新静态快照（`tasks._TASK_LOCK` 防并发）。
- 只监听 `127.0.0.1`，无鉴权（本地个人工具定位）；关闭命令行窗口即停止。

### 4.3 交易流水与持仓重算（v0.8）

1. `config/funds.yaml` 是**期初持仓基线**（`shares / cost / in_transit`），账本不改写 YAML。
2. `ledger.add_transaction` 校验输入（基金在持仓中、类型合法、日期不晚于今天、金额/份额/净值非负且有限），归一化精度后把现有有效流水 + 新流水交给 `ledger.replay` 全量重放预校验；校验通过才 `db.insert_txn`，随后自检读取，异常时 `db.remove_txn` 回滚。
3. `ledger.replay` 按 `(date, id)` 升序模拟股票型基金账本：买入计入成本/份额或在途、在途确认转份额、卖出按移动加权平均成本扣减并算已实现盈亏、现金分红冲减成本、红利再投增加份额。任何导致份额/在途不足的序列都会抛 `LedgerError`。
4. `calc.portfolio_snapshot` 通过 `ledger.effective_holdings(db, cfg)` 取有效持仓（无流水时原样返回 `cfg.holdings`）；`dashboard`/`report` 自动反映最新市值、占比、信号与操作记录。
5. `tasks.apply_transaction / void_transaction` 在 `_TASK_LOCK` 内写入/撤销后，依次执行 `run_check → run_report → write_dashboard_static`（不联网抓净值），实现“录入后看板/日报/信号自动更新”。
6. 撤销是软删除（`voided=1`）；撤销前先模拟重放剩余流水，若会导致后续流水失效（如先卖超）则拒绝撤销并返回 400。
7. **自动确认（v0.10）**：`ledger._resolve_pending_buys` 在重放前把“日期早于今天、`shares=0`、且未受手动确认覆盖”的买入动态解析为确认份额：查询 `nav_on_or_after(code, date, today)` 取 T 日或之后首个有效单位净值（非交易日顺延、QDII 净值未出继续在途），按 `amount / (1 + fee_rate) / unit` 外扣法计算份额（4 位小数）。原始 `txn` 行不重写；`effective_holdings`、`list_transactions`、`add_transaction` 预校验、`void_transaction` 校验与报告统一走 `_resolved_replay`，保证持仓、流水、撤销口径一致。手动 `confirm` 按时间顺序优先消耗未确认批次，被触及批次不再自动确认，避免重复计份额。
8. **申购费率（v0.10）**：`txn.fee_rate` 存小数费率（默认 0），`Database._migrate()` 幂等补列；`fee = amount - amount / (1 + fee_rate)` 仅展示，买入成本仍按实付 `amount` 计入。前端表单费率按百分数输入（如 `0.15`），提交时转换为小数 `0.0015`。

### 4.3.1 前端多展示页（v0.10）

- 顶部 `.top-shell` 吸顶：品牌栏 + `<nav class="pagetabs">` 展示页，v0.10 为五页（总览 / 持仓 / 策略 / 交易 / 定投），v0.12 增加「分析」共六页；采用成熟看板常见的「顶部一级导航 + 当前页高亮下划线 + 数量徽标 + 每页独立 URL」模式（参考 Material Design Tabs / NN/g 标签规范）。
- 页内 hash 路由：`#/overview`、`#/analysis`、`#/holdings`、`#/strategy`、`#/trade`、`#/dca`，以及 v0.13 的基金详情子路由 `#/fund/<code>`；非法 hash 或离线快照访问交易/定投页会自动回退 `#/overview`；切换时同步 `body[data-page]`、页面标题、`aria-current` 与滚动位置。详情页为独立子路由（不属于顶部一级标签），记录来源页用于返回，默认回持仓。
- 卡片通过 `data-page` 归属展示页（CSS 按 `body[data-page]` 显隐），保留全部既有 DOM ID 与渲染函数；交易/定投页隐藏侧列占满整行，解决单页卡片堆叠与表格横向拥挤。切回总览时在下一帧重绘净值 canvas，避免隐藏期间 `clientWidth=0` 导致图表尺寸错误；移动端标签栏横向滚动。

### 4.3.2 技术审计修复（v0.10.1）

- **隐私**：`config/funds.example.yaml` 已替换为 5 只明显虚构的示例基金（代码 900001–900005，与真实配置零重叠）；旧 Git 历史中的历史版本需用户另行决定是否清理。
- **网格状态机（v0.10.1）**：`rule_grid` 只有在未被估值 ≥80%、同基金仓位上限等约束拦截且实际发出买入提示后，才把档位加入 `open_levels`；被拦截的档位不会产生“幽灵卖出”。策略页 `build_strategies` 读取 `last_zone/open_levels`，同一档已触发后输出“已买入，等待反弹/已触发，不重复买入”，不再每日重复喊买。（v0.11 起大类超配不再作为网格买入阻断项，见 4.3.3。）
- **定投原子性**：`Database.transaction()` 把 `ledger.add_transaction` 与 `insert_dca_exec` 包在同一 `BEGIN IMMEDIATE` 事务中；`txn` 增加 `source/source_ref` 与 `(source, source_ref)` 唯一幂等索引（`dca:{plan_id}:{date}`），崩溃回滚后重跑只产生一笔流水。
- **手动确认**：`_resolve_pending_buys` 按 FIFO 维护每笔买入剩余在途额，手动确认覆盖后更新派生 `pending`（全额确认后为 `False`，部分确认为剩余额对应的 `True`）。
- **移除持仓**：`ledger.replay` 遇到不在当前 `funds.yaml` 的历史流水代码时以零期初重放，不阻断 `status/check/report/dashboard`；该归档基金不计入当前持仓与信号。
- **旧规则与状态**：`Database._migrate()` 归档 `drawdown_buy` 信号并清理其 `rule_state`；`db.signals()` 只返回 `status='new'`，报告/看板/推送额外按 `presenters.KNOWN_RULE_IDS` 过滤。交易/撤销后 `_refresh_after_ledger` 先把当日旧信号标为 `superseded` 再重算，避免旧金额/旧文案残留。
- **状态与配置校验**：网格状态清洗/夹紧档位与步长，止盈 `tier` 夹紧；`load_config` 对重复基金代码、未知字段、非法数值/角色/档位、缺失路径抛出 `ConfigError`（兼容既有部分目标配置与测试合成代码）。
- **规则冲突与口径**：网格买入在合并仓位超 `position_cap` 上限时拦截；同日同时达到止盈与网格卖出线时优先止盈、网格档位保留待后续处理；`valuation_dca` 冷却键改为 `(指数, 基金)`；主动基金风险上限改用 A/C 合并仓位。
- **数据与 Web 加固**：蛋卷股息率固定按百分数转小数、MM-DD 跨年回退一年；东财净值解析支持多行与 `equityReturn="--"` 降级；雷达表缺失值输出 `—`；Web 限制请求体 1 MB、要求 JSON Content-Type、校验 Origin、500 只返回通用提示并写日志、非 loopback 启动警告；前端 KPI 副标题统一转义。
- **工程化**：SQLite 启用 WAL/busy_timeout/foreign_keys，新增 `schema_migrations` 与部分新表 CHECK/外键；`pyproject.toml` 版本改为从 `backend.__version__` 动态读取（0.10.1）；`serve` 不再提前持有数据库连接。
- **明确未做（保留为后续产品设计）**：建议/执行/成交三态分离与完整结构化信号重算、规则仲裁层、前端拆分为 `app.css/app.js` + 离线构建脚本；这些会改变交互与数据模型，已在路线图保留。

### 4.3.3 逐只策略 2.0：自定义触发与预算（v0.11）

- **自下而上优先**：每只基金在 `strategy.funds[code]` 中可写 `strategy / profile / thesis / indicators / buy_rule / sell_rule / exit_rule / budget_yuan / max_weight / triggers`；组合大类和 `category_targets` 只作为风险提示与再平衡参考，不再把单只基金预算清零。`rules.rule_grid` 只受估值与止盈冲突约束；`max_weight` 仅由独立仓位提醒使用，不阻断网格或自定义买入。
- **触发引擎**：`_evaluate_trigger(s)` 支持 `nav_below`（回踩/跌破）、`nav_above`（站上）、`ma_above`（连续 `days` 日收盘价不低于 `ma` 日均线）。采用穿越/首次达标语义：静态净值条件只在穿越当天触发；均线条件只在连续站稳天数恰好等于 `days` 的当天触发，之后显示“已站稳（不追）”；避免每日重复建议。触发输出包含当前净值、参考位、距离、原始金额、预算约束后金额、`budget_blocked / budget_limited` 状态。
- **预算与上限（v0.13.2 / v0.14.1）**：只有显式配置 `budget_yuan` 时才按持仓成本占用预算（`budget_basis="cost"`）；未配置时 `strategy_budget_yuan=None`、`budget_basis="none"`、`budget_remaining_yuan=None`，不再用 `max_weight` 推导预算，买入触发不因仓位上限被截断或阻断。`budget_yuan` 是**总成本预算**（已占用 = 叠加账本流水后的有效持仓成本，不是新增资金），只想新增 N 元应设为“当前有效成本 + N”；`lint` L12 用同一口径检查（`budget_yuan ≤ 成本` 报 error，剩余 < 买入合计报 warn）。同基金 A/C 合并权重超过 `max_weight` 时只输出独立 `position_alert`（当前仓位、上限、超出权重与参考金额），不覆盖主动作、不自动卖出、也不等于减仓指令。
- **分角色落地**：`active` 先判断自定义卖/买触发，再看深回撤复核，最后是等待策略触发/季度复核；超上限只做独立提醒，不再插到最前面覆盖计划。`core_value / grid / gold` 有网格预算时保留慢网格；自定义卖出不覆盖网格卖出，自定义买入可覆盖持有/估值定投/暂停。`watch` 支持自定义买入触发（补至上限）。`bond` / `dca_limited` 仍不设网格，限购 QDII 只定投。
- **展示**：策略卡显示策略预算/已用/剩余、触发条件 chip（买/卖、参考位、金额、状态、预算限制），并提供 `<details>` 展示基金画像、持仓逻辑、观察指标、买入/加仓、止盈/减仓、退出规则；日报也输出预算与剩余，并说明自定义触发口径。

### 4.3.4 组合分析、数据状态、备份与前端源拆分（v0.12）

- **借鉴边界**：参考 ZFundPilot 的 XIRR 二分法、最大回撤/波动/集中度、四维体检、数据状态、备份恢复、策略 what-if 与可解释卡片；**不照搬** pandas/numpy 重依赖、AI 自动交易、把短期收益当组合质量分、伪基准与过度评分。全部只用 Python 标准库 + 本地 SQLite。
- **`analytics.py`**：
  - `xirr()` 二分法（区间 -0.9999~100%，极端场景候选区间兜底；现金流方向单一/无解返回 `None`）。
  - `build_concentration(snap)`：按当前持仓单只权重计算 `top1/top5/hhi/effective_n`、碎片仓（<1.5%）；同基金 A/C 通过 `strategy.family_key` 合并并标出 `families_duplicated`；平台分布、大类 vs 目标及 5/25 再平衡带宽观察。
  - `_period_metrics`：以当前持仓权重每日再平衡模拟回溯，剔除在途现金，覆盖率 ≥80% 起算（避免早期单只基金失真），缺失日沿用前值，`_downsample` 最多 120 点；至少 20 个交易日才出指标；计算区间收益、年化（自然日折算/不足 30 天按交易日）、日收益标准差×√252 波动、最大回撤与峰谷日期、夏普（默认无风险 1.5%）、卡玛。
  - `build_account_summary`：持仓收益率/浮盈亏/已实现盈亏/流水数；XIRR 仅覆盖账本区间，期初持仓成本计入首笔流水日，记录不足 30 天不硬算并给出原因。
  - `build_health`：规则化四维体检（配置分散 30% / 波动风险 30% / 流动性 20% / 纪律与数据 20%），每项列扣分依据；目标偏离只进 `observations` 不扣分、不冻结单只策略；输出 `overall_score/tier/tier_label/headline/flags/observations/disclaimer`。
  - `build_analytics(db, cfg, snap=None, today=None, strategies=None, status=None)` 是分析页唯一入口（纯只读）；`method` 明示模拟曲线不是实际账户历史。
- **`status.py`**：`build_data_status(db, cfg, snap, today=None)` 汇总净值/估值新鲜度、最近任务、报告/待确认/备份；阈值来自 `settings.analysis.{nav_stale_days,eva_stale_days,task_stale_days,backup_stale_days}`；输出 `overall`（ok/warn/stale/empty）、`items`（顶部状态条 5 项）、`issues`（error/warn/info 问题列表）与明细；备份缺失/过旧只提示不降级整体状态，今日在途不扣分。
- **`backup.py`**：`create_backup(cfg, output=None, label="auto")` 用 SQLite backup API 做一致性快照并检查 `PRAGMA integrity_check`，连同 `config/{funds,strategy,rules,settings}.yaml` 打包 zip；`manifest.json` 含格式/版本/时间/label/文件 sha256+大小/表计数；`inspect_backup(archive)` 只校验不改动；`restore_backup(archive, cfg, create_safety_backup=True)` 先校验路径穿越/符号链接/体积/清单外文件/校验和/数据库完整性与必要表，验证通过才创建 `pre-restore` 备份并通过同目录临时文件 + `os.replace` 原子替换 DB 与配置（清理 -wal/-shm）。备份含个人数据，`backups/` 与 WAL/SHM 已加入 `.gitignore`。
- **策略 what-if 与仓位上限（`strategy.py` / `rules.py`）**：`max_weight` 只生成独立 `position_alert`，不截断、不阻断、不自动卖出；买入金额只受显式 `budget_yuan` 的剩余成本预算限制（未配置预算时触发金额不会因仓位上限被削减）。每只基金仍输出 `what_if`（`actionable/delta_pct/weight_before|after/group_weight_before|after/max_weight/cap_room_after/budget_remaining_before|after/will_exceed_cap`），用于展示“如果执行会变成多少仓位/是否越过提醒线”；未配置预算时预算字段为 `null`。`rule_grid` 不再按 `max_weight` 拦截或削减档位，超上限由 `position_cap` 规则单独提醒。
- **前端源拆分与分析页**：`frontend/index.html` 只保留结构、`/*__STYLE__*/`、`/*__APP__*/` 与 `window.__BOOT__ = __BOOT_DATA__;`；`dashboard.render_dashboard` 读取 `styles.css` 与 `app.js` 内联替换，离线快照仍是单文件。新增分析页四张卡片（组合体检、收益与风险回溯 canvas + 6m/1y/3y 切换 + 悬停、集中度与配置观察、数据状态与备份）、跨页顶部 `#dataStatusBar`、策略卡执行后 `what-if` 行；`IS_LIVE=false` 时隐藏备份下载按钮。图表在切页/切周期/主题变化/窗口 resize 时重绘。

### 4.3.5 基金详情页（v0.13）

- **入口与路由**：持仓表整行（`tr[data-fund-code]` 委托点击，内嵌基金名链接保留键盘可达）、策略卡基金名、交易流水与定投计划基金名均为 `#/fund/<code>`；hash 解析拆出 `{page:'fund', code}`，`fundReturn` 记录进入前页面，返回链接回到来源页（直接打开或刷新默认回持仓），顶部标签保持来源页高亮；非法/不存在代码在详情页内显示空态与返回按钮。
- **数据复用**：不新增后端接口与表结构。详情页直接使用 `/api/overview` 已下发的 `positions`、`strategies`、`dca_plans`、`signals`、`transactions`；净值走势通过 `/api/nav?code=<code>&days=250` 获取（离线快照取 boot 中 `nav_series[code]` 末 250 点），展示区间涨跌/最高/最低/距高点与 SVG 折线。`策略卡 what-if / 触发条件 / 网格档位 / 锚点` 复用 `strategyWhatIfHtml / strategyTriggerHtml / strategyLevelsHtml / strategyAnchorHtml`，避免列表与详情两套口径。
- **页面结构**：头部 identity（名称、代码、大类、平台、策略角色、跟踪/参考指数、在途标签）与当前动作/金额；6 项 KPI；左侧“投资策略”完整规则（当前理由、what-if、画像、持仓逻辑、观察指标、买入/加仓、止盈/减仓、退出规则、估值口径、触发条件表、网格档位、锚点）+ “净值走势”；右侧“基本信息” + “持仓与预算” + “计划、信号与记录”。缺失策略/缺失估值时有明确空态；主动/债券/黄金分别说明不适用 PE 估值的原因。
- **样式与可达性**：`body[data-page="fund"]` 隐藏 `.grid` 并显示 `#fundDetailPage`；触发条件以表格化三列卡片显示方向、规则/参考位/距离/约束、金额与状态；移动端单列、KPI 两列、触发行右列换行；详情页事件委托处理“在总览查看完整走势”（设置下拉值、`loadNav` 后跳 `#/overview`）与锚点重设。
- **测试**：`tests/test_v013.py` 2 例（渲染壳/入口/处理函数标记；详情所需 boot 字段与触发状态）；无头 Chrome 实测实时与离线详情渲染、持仓/策略进入与返回、跳总览选中同一基金、移动端无横向溢出、0 控制台错误。

### 4.4 离线快照（`dashboard` / `daily`）

`dashboard.write_dashboard_static` 调用 `build_dashboard_data(include_nav=True)`，序列化为 JSON 替换 `render_dashboard` 输出中的 `__BOOT_DATA__`，生成自包含 `reports/dashboard.html`（`render_dashboard` 同时内联 `styles.css` 与 `app.js`）。离线快照不提供写操作：前端依据 `live=false` 隐藏任务按钮、「今日操作」「定投计划」卡片与对应顶部标签，并隐藏分析页「下载备份」按钮，且不发请求；若 hash 指向交易/定投页会回退总览，分析页仍可查看。

## 5. 模块关键实现说明

- **`config.py`**：`_deep_merge(DEFAULTS, user_settings)`；`Holding` dataclass 字段包含 `platform`（默认 `alipay`）、`in_transit`（默认 0）、`note`；`Config` 提供 `db_path/reports_dir/log_dir/holding_map/category_labels/platform_labels/category_targets/tracked_codes/tracked_indices/rule`。
- **`db.py`**：`SCHEMA` 十张表（`nav / index_eva / signal / rule_state / run_log / txn / dca_plan / dca_exec / strategy_trigger_event / schema_migrations`）；新增 `insert_trigger_events / trigger_events`；`Database` 支持上下文管理器、`transaction()` 事务上下文、WAL/busy_timeout 与 `_migrate()` 幂等补列（v0.10 `fee_rate`；v0.10.1 `txn.source/source_ref` + 唯一幂等索引与 `schema_migrations` 版本 1–3）；`nav`/`index_eva` UPSERT；`signal` 唯一约束去重，`status='new'` 为当前有效，`superseded/archived` 不再展示；`rule_state` 存 `last_fired` 与 `state_json`；`txn` 提供 `insert_txn(..., fee_rate=0, source='manual', source_ref=None) / txn_by_source_ref / txns / void_txn / remove_txn`；`dca_plan / dca_exec` 提供计划 CRUD、执行记录与幂等查询；只读查询含 `nav_on_or_before / nav_on_or_after / nav_dates_between / has_any_nav`。
- **`ledger.py`**：交易账本领域模块；`KINDS / KIND_LABELS / LedgerError / HoldingState`、`replay(holdings, txns)`、`_resolve_pending_buys`、`_resolved_replay`、`effective_holdings(db, cfg, today=None)`、`add_transaction(..., today=None) / list_transactions(limit, today) / void_transaction`。所有会计口径（移动加权成本、在途、自动确认、外扣法费率、已实现盈亏）集中在这里，其他模块不重复计算。
- **`dca.py`**：定投计划领域模块；`FREQUENCIES / FREQUENCY_LABELS / DcaError / create_plan / update_plan / disable_plan / list_plans / plan_detail / apply_due_plans / active_daily_amounts`。到期写入一律调用 `ledger.add_transaction`（`shares=0` 的在途 `buy`），`dca_exec` 唯一约束保证幂等；交易日优先取库内净值日期，空库退化为周一至周五。
- **`strategy.py`**：逐只策略领域模块（纯读取组装建议）；`ROLE_META / GRID_STATE_RULE / StrategyError / annualized_vol / fund_spec / holding_role / ref_date / new_grid_state / grid_step / zone_for / sell_trigger_nav / family_key / reset_grid_anchor / build_strategies`；v0.11 新增 `_unit_series / _ma_at / _evaluate_trigger / _evaluate_triggers`，输出逐只 `strategy_budget_yuan / budget_used_yuan / budget_remaining_yuan / budget_basis / profile / thesis / indicators / buy_rule / sell_rule / exit_rule / triggers`。v0.12 输出逐只 `what_if`。v0.13.2 将 `max_weight` 降级为独立 `position_alert`，取消超限自动减仓与买入截断；只有显式 `budget_yuan` 才走成本预算（`budget_basis="cost"`），未配置时为 `budget_basis="none"`。网格锚点 `P0` 取 `anchor_date` 当日或之前最近净值，三档买入预算 20/30/50%，每档独立卖出；锚点复核需满 `review_days` 且上涨且估值不贵。`dca_limited` 强制不生成网格。2026-12-25 新增 `_trigger_key / _nav_bars / _trigger_events_in_series / sync_trigger_events / _event_out`：以与 `_evaluate_trigger` 相同语义扫描净值并回补最近 90 个自然日内触发日；v0.14.2 通过 `_required_trigger_bars / _trigger_eval_limit / _event_backfill_limit` 按配置动态取足预热窗口（均线 `ma + days + 1`、区间 `lookback + 1`，回补再加 90 自然日保守缓冲），避免固定 260 条导致 MA250 预热不足误记事件或长确认日失效；`build_strategies` 仍纯读取，给 `triggers[]` 附加 `events / event_count / last_event / last_triggered_date / last_triggered_today`，给策略附加 `trigger_events / trigger_event_count`（更早触发只展示为历史，不改变 `action_kind`）。
- **`analytics.py`**：组合分析领域模块（纯只读）；`PERIODS / xirr / build_concentration / build_account_summary / build_health / build_analytics`；只用本地净值与账本，不联网、不引入 pandas/numpy；输出 `as_of / method / periods / account / concentration / health / data_status / risk_asset_weight`。
- **`status.py`**：数据状态领域模块（纯只读）；`build_data_status(db, cfg, snap, today=None)`；检查净值/估值新鲜度、最近任务、报告/待确认/备份，输出 `overall / items / issues / latest_run / latest_backup / ...`；不写文件。
- **`backup.py`**：备份恢复领域模块；`BackupError / create_backup / inspect_backup / restore_backup / read_backup_bytes`；zip 校验清单与 `manifest.json` 格式常量；恢复前自动 `pre-restore` 备份并原子替换数据库/配置。
- **`calc.py`**：`portfolio_snapshot` 的持仓来源改为 `effective_holdings(db, cfg)`；`Position` 含 `market_value = shares × unit + in_transit`；`total_ret` 仅在 `total_cost > 0` 时计算，避免成本为负时收益率方向失真；新增 `valuation_score`（PE/PB 分位综合分）与 `rebalance_band`（5/25 带宽）。
- **`rules.py`**：六个规则函数统一签名 `rule_xxx(db, cfg, rule, today, snap, out)`，注册在 `RULE_FUNCS`（`valuation_dca / grid / active_review / take_profit / rebalance / position_cap`）；内置冷却期检查与 `signal` 去重；止盈为状态机；`rule_grid` 维护 `rule_state.strategy_grid`（锚点、步长、未平仓档位、自动复核/重设历史）并生成 `grid_buy_lN / grid_sell_lN / grid_rebase` 信号；v0.13.2 起网格买入只受估值与止盈冲突约束，不再因 `max_weight` 或大类超配被阻断/削减；`position_cap` 按同基金 A/C 合并只发独立提醒；`active_review` 超上限动作码改为 `active_cap_alert`（提醒，不等于减仓）；`rebalance` 使用 `calc.rebalance_band`。
- **`radar.py`**：读取最新 `index_eva` 快照，按 `pe_pct` 升序；标记是否被持仓 `tracked_index` 引用；可过滤 `max_percentile` 与 `exclude_types`。
- **`presenters.py`**：纯展示辅助模块，无内部依赖；`RULE_NAMES / ACTION_LABELS / rule_name() / action_label() / signal_object()`；新增 `grid / active_review` 规则名与 `grid_buy_lN / grid_sell_lN / grid_rebase / active_review_drawdown / active_cap_alert` 动作文案（保留旧 `active_trim` 兼容历史信号）。`report.py`、`dashboard.py`、`notify.py` 对规则名、动作文案、信号对象只调用它。
- **`report.py`**：生成中文 Markdown 日报（十章）：账户概览、最近操作记录、定投计划、今日信号、大类配置（5/25 带宽）、估值定投倍数（PE/PB 综合分）、逐只策略建议、持仓明细、低位雷达、口径说明与免责声明。
- **`notify.py`**：仅当 `notify.enabled` 且 `webhook` 非空时发送；无信号默认不打扰（可配 `send_when_no_signal`）。
- **`dashboard.py`**：`build_dashboard_data(db, cfg, include_nav=False)`、`render_dashboard(boot)`、`write_dashboard_static(db, cfg)`（先幂等 `sync_trigger_events`）；持有 `FRONTEND_DIR / INDEX_FILE / STYLE_FILE / APP_FILE / BOOT_TOKEN / NAV_POINTS_STATIC`，依赖 `presenters.py`、`strategy.py`、`status.py`、`analytics.py` 与 `frontend/{index.html,styles.css,app.js}`；总览数据包含 `transactions / dca_plans / strategies / strategy_summary / data_status / analytics`；渲染时把 CSS/JS 内联进 `index.html` 占位符。`web.py GET /api/overview` 同样在组装前调用 `sync_trigger_events`。
- **`tasks.py`**：`TASKS=("update","check","report","dca","daily")`、`_TASK_LOCK`、`run_update`、`run_dca`、`run_check`、`run_report`、`run_daily`、`run_task`、`apply_transaction`、`void_transaction`、`apply_dca_plan`、`update_dca_plan`、`disable_dca_plan`、`reset_grid_anchor`；CLI、Web API、计划任务共用的唯一流水线实现，只返回结构化结果，不打印。
- **`web.py`**：仅 HTTP 传输层：`make_handler(root)` 与 `serve(...)`；路由调用 `dashboard`、`dca`、`strategy`、`backup`、`tasks`；支持 `GET/POST/PATCH/DELETE` 定投接口、`reset-anchor` 与 `GET /api/backup`，`_read_json` 校验请求体。
- **`frontend/`**：`index.html`（页面骨架/导航/各展示页与基金详情页结构 + 占位符）、`styles.css`（全部样式）、`app.js`（原生 JS：hash 路由、渲染、canvas 图表、净值 SVG、交易/定投/备份交互）；顶部吸顶导航切换总览/分析/持仓/策略/交易/定投六页，基金详情为 `#/fund/<code>` 子路由，卡片以 `data-page` 归属页面并由 CSS 显隐；分析页包含体检、回溯、集中度、数据状态与备份；策略卡显示预算、触发 chip、`trigger-event-hint`（最近触发/历史提示）、what-if 与可展开规则；详情页复用策略渲染辅助函数并支持返回来源页，触发卡显示 `fd-trigger-event` 历史触发提示，右栏“策略触发记录”列出最近 5 条；策略页支持基金类型 × 操作筛选，持仓页支持类型筛选，网格基金顶部按档展示买卖线；离线快照按 `live=false` 隐藏写入口、交易/定投标签与备份按钮，源文件由 `render_dashboard` 内联后仍为单文件。
- **`cli.py`**：12 个子命令：`update / report / check / dca / radar / push / daily / serve / dashboard / status / backup / restore`；只做参数解析、日志初始化与调用 `tasks`/`dashboard`/`radar`/`backup`，并负责控制台输出。

## 6. 配置与运维

- `config/settings.yaml`：`paths`、`valuation`（low/high 阈值）、`fetch`（timeout/retry/sleep/user_agent）、`radar`、`report`、`notify`、`log_dir`。
- `config/rules.yaml`：六类规则开关、阈值、绑定关系（`valuation_dca.bindings` 把指数映射到主定投基金；`rebalance` 带宽由 5/25 算法计算）。
- **`config/strategy.yaml`**：逐只角色、网格预算/步长、逐只 `strategy / profile / thesis / indicators / buy_rule / sell_rule / exit_rule / budget_yuan / max_weight / triggers`、`anchor_date / review_days / risk_budget / limited_dca_codes`（模板 `config/strategy.example.yaml` 入库，真实配置忽略）；`config.py` 对新增字段与 trigger（`side/kind/ma/days/nav/amount_yuan/ratio/label`）做白名单与合法性校验。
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
- 仍保留 P2：AR-20261224-3（测试覆盖空白：config/db/notify/fetch/CLI 细项；v0.13 总测试已 71 例）；AR-20261224-4 已关闭（v0.12 前端拆为 `index.html + styles.css + app.js`）。
- v0.13 新增检查项：详情页不新增后端接口/数据表，只复用 `/api/overview` 与 `/api/nav`；策略规则/触发/网格/what-if 渲染函数与策略列表共用；离线快照支持 `#/fund/<code>` 且不发起网络请求；详情页不落个人金额到公开文档/记忆。
- v0.10 新增检查项：自动确认只通过 `ledger._resolve_pending_buys` 动态推导、不重写流水；手动确认优先且不重复计量；`fee_rate` 仅影响估算份额，成本按实付；`txn.fee_rate` 迁移幂等；前端交易/定投页隐藏侧列，切回总览重绘 canvas；真实流水与费率不在文档记录明细。
- v0.9 新增检查项：逐只角色/金额只在 `strategy.py` 计算；定投到期写入只走 `dca.py → ledger.add_transaction` 且 `dca_exec` 幂等；限购基金 `dca_limited` 强制无网格；网格锚点人工/自动重设均受保护并保留历史；真实预算 `config/strategy.yaml` 不入库。