# 开发变更记录（CHANGELOG）

> 格式参考 Keep a Changelog；按版本倒序记录。提交哈希以 `git log` 为准。
> 更新日期：2026-12-24

## [v0.8] — 2026-12-24 — 交易流水 / 今日操作录入（手工 MVP）

### Added

- **交易账本**：`backend/ledger.py`（`KINDS / KIND_LABELS / LedgerError / HoldingState`、`replay`、`effective_holdings`、`add_transaction`、`list_transactions`、`void_transaction`）；支持加仓/买入、在途确认、止盈/卖出、现金分红、红利再投；移动加权平均成本、在途先计成本后转份额、卖出已实现盈亏、撤销软删除与级联校验。
- **数据库**：`txn` 表（流水、备注、`voided/voided_at` 软删除）与 `(code, date)` 索引；`Database` 增加 `insert_txn / txns / void_txn / remove_txn`。
- **HTTP API**：`GET /api/transactions?limit=`、`POST /api/transactions`、`DELETE /api/transactions/<id>`；`GET /api/overview` 新增最近 30 条 `transactions`；`web.py` 新增 `_read_json` 请求体校验；业务错误返回 400。
- **任务联动**：`tasks.apply_transaction / void_transaction` 在 `_TASK_LOCK` 内完成写入/撤销后自动执行 `run_check → run_report → write_dashboard_static`（不联网抓净值），返回结构化刷新结果与中文消息。
- **日报**：新增「二、最近操作记录」章节（最近 10 笔），原章节顺延；成本口径说明更新为移动加权平均。
- **看板**：实时模式主列顶部新增「今日操作」卡片（基金/操作类型/日期/金额/份额/确认净值/备注 + 动态份额与在途提示 + 校验 + 保存按钮）与「最近操作记录」表（在途标记、已实现盈亏、撤销确认）；保存/撤销后自动刷新总览与持仓；KPI「累计净投入」改为「持仓成本」；净值走势刷新时保留当前选中基金；离线快照隐藏交易录入与任务按钮。
- **测试**：`tests/test_core.py` 新增 `TestLedger` 3 个（全类型会计口径与快照/看板/日报联动、18 类非法输入、撤销级联保护）与 `TestWeb.test_transaction_http_flow` 1 个（GET/POST/DELETE 与 overview 联动、400 错误）；总用例 19 → 23。
- **文档**：同步 `API.md`、`DATABASE.md`、`ARCHITECTURE.md`、`PRODUCT.md`、`ROADMAP.md`、`ARCHITECTURE_REVIEW.md`、`README.md`；`DECISIONS.md` 新增 D012（交易账本口径），`ARCHITECTURE_REVIEW.md` 追加 v0.8 功能完成复查（0 P0 / 0 P1，前端 1,442 行接近阈值继续监控）。

### Fixed

- 账本预校验原使用 `id=0` 导致新流水排在已有同日流水之前，已修正为 `max(id)+1` 再重放。
- 卖出份额校验容差由 `1e-4` 收紧到 `1e-6`，避免 `100.0001 > 100` 被误判为全卖接受。
- `calc.total_ret` 仅在 `total_cost > 0` 时计算，避免现金分红使成本为负时收益率方向失真。

### Commits

- `53e6d74` feat(ledger): 新增交易流水账本与今日操作录入；保存后自动重算持仓并刷新规则/日报/看板
- `59f03ca` docs: 同步 v0.8 交易账本/交易接口/D012 决策与产品路线图
- 本记忆同步提交见 `git log`

### Verified

- `python -m unittest discover -s tests -v`：23 个用例全部通过（约 3–4 秒，离线）。
- 临时隔离库（`--root` 指向 workspace 临时目录）+ `served` 实时看板 + `shot.py` 无头浏览器端到端：买入确认 120/100 → 在途 100 → 在途确认 50/50 → 分红 10 → 红利再投 5 → 逐笔撤销；KPI 总市值 184.20 → 293.20 → 393.20 → 184.20 正确回到基线；超卖校验提示 400 文案；`consoleErrors: 0`。
- 离线静态快照：`ledgerDisplay=none`、`actionsDisplay=none`、`staticNote=flex`，0 控制台报错。
- 真实库 `data/fundmon.db` 未写入任何测试流水；验证结束后临时目录已删除、8765 端口空闲（并清理了上一轮遗留的旧 `python -m backend serve` 进程）。

---

## [v0.7] — 2026-12-24 — P1 技术债清理：展示与编排单一事实来源

### Changed

- **信号展示收敛**：新增 `backend/presenters.py` 作为唯一事实来源（`RULE_NAMES / ACTION_LABELS / rule_name / action_label / signal_object`）；`report.py`、`dashboard.py`、`notify.py` 改为调用它，删除 `report.py` 的映射与行内分支、`web.py` 的 `_action_label/_signal_object`、`notify.py` 的 `RULE_NAMES` 副本。`take_profit_t*` 统一为 `分批止盈（第 N 档）`；大类对象统一为 `名称（大类）`。
- **任务编排收敛**：新增 `backend/tasks.py`（`run_update / run_check / run_report / run_daily / run_task`、`TASKS`、`_TASK_LOCK`）作为 CLI、Web API、计划任务共用的流水线；删除 `cli.py` 的 `cmd_update/cmd_check/cmd_report/cmd_daily` 与 `web.py` 内的 `run_task` 副本，CLI 与 Web 只做各自的展示/响应。
- **HTTP 与看板分离**：新增 `backend/dashboard.py`（`build_dashboard_data / render_dashboard / write_dashboard_static`、`FRONTEND_DIR/INDEX_FILE/BOOT_TOKEN/NAV_POINTS_STATIC`）；`backend/web.py` 只保留 `make_handler / serve` 传输层。
- **契约说明**：`tasks.run_check` 返回 `{"date", "created", "new"}`（原 CLI 内部 tuple 已无调用方）；Web `run_task("daily")` 的 `run_log(daily)` detail 统一与 CLI 一致为 `signals=… report=… push=…`。

### Added

- `tests/test_core.py` 新增 `TestPresenters`（2 个）、`TestTasks`（2 个，mock 网络/推送验证 `run_task("daily")` 共用流水线并写 `run_log`）、`TestWeb.test_signal_presentation_consistent_between_report_and_dashboard`（1 个）；测试数 14 → 19。
- `docs/DECISIONS.md` 新增 D011（信号展示与任务编排单一事实来源）；`docs/ARCHITECTURE_REVIEW.md` 追加 2026-12-24 复查记录并关闭 AR-20261224-1 / AR-20261224-2；同步更新 `ARCHITECTURE.md`、`API.md`、`DATABASE.md`、`ROADMAP.md`、`README.md` 与 `project-memory/`。

### Verified

- `python -m unittest discover -s tests -v`：19 个用例全部通过（约 2–4 秒，离线）。
- `python -m backend check` / `report` / `dashboard` 正常生成日报与静态看板。
- `python -m backend serve --no-open` + `/api/overview`（ok=true、live=true、33 只 / 13 条信号，信号文案来自 `presenters.py`）、未知任务 HTTP 400、`shot.py` 无头浏览器 consoleErrors 0、平台筛选 33 / 27 / 6；测试后服务已停止，8765 端口空闲。

### Fixed

- 关闭 AR-20261224-1（信号展示重复且 `take_profit_t1` 文案漂移）。
- 关闭 AR-20261224-2（`daily` 流水线在 CLI 与 Web 双实现）。

---

## [v0.6] — 2026-12-24 — 工程架构与协作文档体系

### Changed

- **目录重构**：Python 后端从 `fundmon/` 整体迁移到 `backend/` 包；单页前端从 `backend/web/index.html` 移至 `frontend/index.html`；`backend/web.py` 改为从仓库根解析 `frontend/index.html`（提交 `29430cc`）。
- **命令统一**：所有文档、脚本（`scripts/daily.bat`、`scripts/start_dashboard.bat`）、测试 import、`pyproject.toml` 控制台入口改为 `python -m backend ...` / `backend.cli:main`；日志/数据库文件名 `fundmon.log`、`fundmon.db` 保持不变（仅名称，不影响运行）。
- **文档拆分**：删除旧 `docs/DESIGN.md`，内容迁移并扩充为 `docs/PRODUCT.md`、`ARCHITECTURE.md`、`DATABASE.md`、`API.md`、`DECISIONS.md`、`ROADMAP.md`；新增 `docs/ARCHITECTURE_REVIEW.md`（提交 `e473e3a`）。
- **README**：更新快速开始命令、项目结构树、测试数量（14）、文档入口与路线图（提交 `29430cc`）。
- **隐私脱敏**：`docs/API.md` 示例改为占位数值；`docs/ROADMAP.md`、`docs/DECISIONS.md` 去掉个人真实金额与具体比例；`project-memory/` 仅记录结构/日期/只数，不写个人资产数字。

### Added

- `AGENTS.md`：用户提供的完整开发规范（长期技术负责人理念、禁止屎山、鼓励重构、编码质量、工作流程、架构审查机制、基金项目特别要求）+ 本项目文档与目录地图。
- `docs/ARCHITECTURE_REVIEW.md`：架构劣化审查触发条件、分层硬约束、9 类检查清单、P0/P1/P2 分级与去向规则、证据采集命令、审查记录模板与 2026-12-24 基线审查记录。
- `project-memory/`：`CURRENT_STATE.md`、`TASKS.md`、`CHANGELOG.md`、`HANDOFF.md`。

### Verified

- `python -m unittest discover -s tests`：14 个用例全部通过。
- `python -m backend status`：持仓/净值/估值/信号数量与重构前一致（金额不写入仓库文档）。
- `python -m backend dashboard`：静态快照生成成功。
- `python -m backend serve --no-open` + `shot.py` 无头浏览器：实时模式接口与页面正常，consoleErrors 0，平台筛选 6 / 33 行。
- `cmd /c scripts\daily.bat`：退出码 0，33/33 净值、63 指数、0 新信号（幂等）、日报与静态看板刷新成功。
- 重构后无 `python -m fundmon` / `fundmon/web` 残留（除历史兼容名 `fundmon.db`、`fundmon.log` 与 `fundmon` 控制台脚本名）。
- `project-memory/` 四件套写入并随文档提交（提交哈希见 `git log`）。

### Fixed

- 清理遗留的旧 `python -m fundmon serve` 进程与迁移带入的旧 `__pycache__`，避免实时接口加载旧 `Holding` 定义报错。

### Known debt（基线审查登记；AR-1/AR-2 已在 v0.7 关闭）

- AR-20261224-1（P1）：信号展示在 `report.py` / `web.py` 重复且 `take_profit` 文案已不一致（v0.7 已关闭）。
- AR-20261224-2（P1）：每日流水线在 `cli.py` / `web.py` 重复实现（v0.7 已关闭）。
- AR-20261224-3（P2）：测试覆盖空白（config/db/notify/fetch 异常/CLI）。
- AR-20261224-4（P2）：`frontend/index.html` 1,073 行，持续监控。

---

## [v0.5] — 2026-12-24 — 多平台持仓与在途金额

### Added

- `Holding` 新增 `platform`（默认 `alipay`，支持 `tiantian`，显示名由 `platform_labels` 映射）与 `in_transit`（在途金额）；`Config.platform_labels()`。
- `calc.py`：市值 = `shares × 最新净值 + in_transit`；快照新增 `by_platform` 与 `total_in_transit`；`Position` 增加平台与在途字段。
- 日报：账户概览增加"平台分布""其中在途金额"两行；持仓明细增加"平台"列，在途显示为 `平台（在途 X）`。
- 看板：KPI 总市值副标题显示各平台只数；标题显示各平台市值；持仓表新增平台筛选（全部 / 支付宝 / 天天基金）、平台标签、在途标记；`web.py` 数据增加 `platforms` 与持仓平台字段。
- 同步天天基金 6 只持仓到本地 `config/funds.yaml`（不涉及具体金额写入仓库）；更新 `config/funds.example.yaml` 模板。
- 单测新增 `test_multi_platform_and_in_transit`（总用例 13 → 14）。

### Changed

- 大类配置随新持仓变化：债券、A 股卫星由均衡转为超配，A 股宽基低配加深，黄金仍低配（具体数值见本地日报）。
- 重算 2026-12-23 信号（清理旧 `signal`/`rule_state` 后重跑 `check`，共 13 条）。

### Commits

- `351263b` feat: 支持多平台持仓与在途金额（支付宝/天天基金）
- `4a896f0` test: 补充多平台分组与在途金额单元测试
- `20ec928` docs: 补充平台、在途字段说明与口径

---

## [v0.4] — 2026-12-24 — 本地 Web 看板

### Added

- `backend/web.py`（原 `fundmon/web.py`）：`ThreadingHTTPServer` 本地服务；`build_dashboard_data`、`render_dashboard`、`write_dashboard_static`、`run_task`、`make_handler`、`serve`。
- HTTP 接口：`GET /`、`GET /api/overview`、`GET /api/nav`、`POST /api/run`。
- 单页前端（原 `fundmon/web/index.html`）：KPI、配置环形图、信号卡片、持仓表（搜索/排序）、净值走势、定投倍数、低位雷达、任务按钮、深浅色主题；无外部 CDN。
- CLI：`serve`、`dashboard`；`daily` 自动刷新 `reports/dashboard.html`。
- `scripts/start_dashboard.bat` 与桌面快捷方式；Windows 计划任务 `FundSentinel` 每天 21:20 执行 `scripts/daily.bat`。
- 测试：`TestWeb`（数据组装、静态快照、HTTP 接口），总用例 11 → 13。

### Fixed

- `scripts/register_task.ps1` 使用 UTF-8 BOM，`daily.bat` 统一 UTF-8 输出，避免中文乱码导致命令解析失败（`586f0e0`）。

### Commits

- `1529c76` feat(web): 新增本地 Web 看板
- `0bab5a1` test(web): 补充看板数据组装、静态快照与 HTTP 接口测试
- `586f0e0` fix: 定时脚本编码修复
- `f5a9922` docs: README 增加 Web 看板说明

---

## [v0.1] — 2026-12-23 — 首个可用版本

### Added

- 天天基金 `pingzhongdata` 历史净值抓取（单位净值/累计净值/日涨跌，日涨跌百分数转小数）与蛋卷指数估值快照抓取。
- SQLite 存储：`nav / index_eva / signal / rule_state / run_log`；UPSERT 幂等与信号唯一约束。
- 组合快照（市值/成本/盈亏/占比/大类配置/平台汇总基础）与五类规则：`valuation_dca`、`take_profit`（状态机）、`rebalance`、`drawdown_buy`、`position_cap`；冷却期与信号日期约定。
- Markdown 日报 `reports/daily-YYYY-MM-DD.md`、低位指数雷达、飞书 webhook 推送（可选）。
- CLI：`update / check / report / radar / push / daily / status`。
- 11 个离线单元测试；回撤窗口修正为含最新日的 N 个交易日。
- `funds.yaml` 不入库并从 git 历史移除，仅保留 `funds.example.yaml` 模板。
- README、pyproject、MIT 许可、每日定时脚本与任务注册脚本。

### Commits

- `ad1f28b` feat: 基金哨兵 v0.1 首个可用版本
- `8535771` test: 新增 11 个离线单元测试；修正回撤窗口口径
- `3bdfdd7` chore: 个人持仓配置 funds.yaml 不入库
- `3652230` docs: README、设计文档、pyproject、MIT 许可与定时脚本