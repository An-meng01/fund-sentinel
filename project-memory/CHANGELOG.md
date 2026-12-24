# 开发变更记录（CHANGELOG）

> 格式参考 Keep a Changelog；按版本倒序记录。提交哈希以 `git log` 为准。
> 更新日期：2026-12-24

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

### Known debt（基线审查登记，未在本版本修复）

- AR-20261224-1（P1）：信号展示在 `report.py` / `web.py` 重复且 `take_profit` 文案已不一致。
- AR-20261224-2（P1）：每日流水线在 `cli.py` / `web.py` 重复实现。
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