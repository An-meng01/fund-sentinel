# 当前项目状态（CURRENT_STATE）

> 最后更新：2026-12-24
> 对应最新提交：`4462550`（P1 文档同步）← `bca5291`（P1 整改代码与测试）← `1561771`（v0.6 记忆指针）← `e9d6632`（memory 交接文件）← `e744448`（文档脱敏）← `e473e3a`（docs 体系）← `29430cc`（backend/frontend 重构）（后续若有 memory 指针提交，见 `git log -1`）
> 维护要求：每次任务完成后更新本节状态、验证结果与最新提交。

## 1. 项目基本信息

| 项 | 值 |
|---|---|
| 项目名 | 基金哨兵 Fund Sentinel |
| 本地路径 | `E:\fund_platform` |
| GitHub 仓库 | `https://github.com/An-meng01/fund-sentinel`（public，main 分支） |
| Git 用户 | `An-meng01` / 邮箱见 git config |
| Python | Python 3.13.16（要求 ≥ 3.10） |
| 唯一第三方依赖 | `PyYAML>=6.0` |
| 版本号 | `backend/__init__.py: __version__ = "0.1.0"`（文档按 v0.5 / v0.6 迭代描述，尚未改包版本号） |
| 入口命令 | `python -m backend <command>`（`pip install -e .` 后另有 `fundmon` 控制台脚本） |
| 前端入口 | `frontend/index.html`（`backend/dashboard.py` 读取渲染，`backend/web.py` 提供 HTTP 服务） |
| 后端目录 | `backend/`（原 `fundmon/` 已整体迁移，旧目录已不存在） |
| 运行数据 | `data/fundmon.db`、`logs/`、`reports/`（均 `.gitignore`） |
| 真实持仓配置 | `config/funds.yaml`（`.gitignore`，未入库；模板 `config/funds.example.yaml`） |

## 2. 当前数据状态（2026-12-24 本地库）

> 隐私约定：本文件随仓库公开，**不记录个人账户金额、成本、盈亏、平台分布金额与具体持仓明细**；这些信息只在本地 `config/funds.yaml` 与本地数据库/日报中查看（`python -m backend status`）。

| 指标 | 值 |
|---|---|
| 持仓基金 | 33 只（多平台：支付宝 + 天天基金，明细见本地 `config/funds.yaml`） |
| 最新净值日期 | 2026-12-23（QDII 通常早一天，为 2026-12-22） |
| 已入库净值 | 33 / 33 只，43,398 条 |
| 指数估值快照 | 63 个指数，最新日期 2026-12-23 |
| 累计信号 | 13 条（最新信号日 2026-12-23，已按 33 只全量重算） |
| 总市值 / 成本 / 浮盈亏 | 本地 `python -m backend status` 查看（不入库） |
| 在途金额 | 存在若干笔在途（计入市值但不随净值波动，金额本地查看） |

大类占比（本机 2026-12-24 快照）：债券明显超配、A股卫星超配、海外QDII 在目标带内略低配、A股宽基低配、黄金低配；`category_targets` 仍为 40/20/8/22/10 草案，未改（具体数值见本地日报）。

当前 13 条信号构成：`rebalance` 4 条（债/卫星超配提示减、宽基/黄金低配提示补）、`drawdown_buy` 6 条、`valuation_dca` 3 条，无 `take_profit`/`position_cap`。

## 3. 架构与文档现状（v0.7 P1 整改完成）

- `AGENTS.md`：用户提供的完整项目开发规范 + 本项目文档/目录地图。
- `docs/`：`PRODUCT.md`、`ARCHITECTURE.md`、`DATABASE.md`、`API.md`、`DECISIONS.md`（D001–D011）、`ROADMAP.md`（v0.7 AR-1/AR-2 已勾选）、`ARCHITECTURE_REVIEW.md`（含 2026-12-24 基线与 P1 整改复查记录）。旧 `docs/DESIGN.md` 已迁移并删除。
- `project-memory/`：本文件、`TASKS.md`、`CHANGELOG.md`、`HANDOFF.md`。
- 代码结构（v0.7 新增三模块，展示与编排单一事实来源）：
  - `backend/presenters.py`：信号展示唯一来源（`rule_name / action_label / signal_object`）。
  - `backend/dashboard.py`：看板数据组装、HTML 渲染与 `reports/dashboard.html` 静态快照。
  - `backend/tasks.py`：任务编排唯一实现（`run_update / run_check / run_report / run_daily / run_task`、`_TASK_LOCK`）。
  - `backend/web.py` 只保留 HTTP 传输层（`make_handler / serve`）；`backend/cli.py` 只做参数解析、日志与控制台输出；`report.py` / `notify.py` 改为调用 `presenters.py`。
- 代码目录：`backend/`（17 个 .py，含 `fetch/`）、`frontend/index.html`（1,073 行，0 外部 URL）、`tests/test_core.py`（19 个用例）、`scripts/`（daily.bat / start_dashboard.bat / register_task.ps1）、`config/`。
- 计划任务 `FundSentinel`：每天 21:20 执行 `E:\fund_platform\scripts\daily.bat`（已改为 `python -m backend daily`，任务注册路径未变，无需重新注册）。
- 桌面快捷方式 `基金哨兵看板.lnk` → `scripts/start_dashboard.bat`（已改为 `python -m backend serve`）。
- 当前无常驻看板服务进程（按需双击启动）。

## 4. 运行与验证命令

```powershell
Set-Location E:\fund_platform
python -m unittest discover -s tests -v    # 19 个离线测试
python -m backend status                   # 配置/数据库/持仓概况
python -m backend update                   # 抓净值 + 估值（约 40 秒，需外网）
python -m backend check                    # 跑规则
python -m backend report                   # 生成日报
python -m backend dashboard                # 生成 reports/dashboard.html
python -m backend serve                    # 本地看板 127.0.0.1:8765
```

本轮 P1 整改后实际验证（2026-12-24）：
- `python -m unittest discover -s tests -v`：19 个用例全部通过（约 2–4 秒）：新增 `TestPresenters` 2 个、`TestTasks` 2 个、report/dashboard 同信号文案一致性 1 个，原 14 个全部保持通过。
- `python -m backend check` / `report` / `dashboard`：正常输出（规则检查 0 新信号、日报与静态看板刷新）。
- `python -m backend serve --no-open` 实时冒烟：`/api/overview` ok=true、live=true、33 只 / 13 条信号；首条信号展示 `易方达恒生科技ETF联接（QDII）C（013309）`；未知任务 HTTP 400；`shot.py` 无头浏览器 `consoleErrors: 0`、平台筛选 33 / 27 / 6、持仓表 33 行。验证后已停止服务，8765 端口空闲。

v0.6 重构后验证记录（同一数据基线，2026-12-24）：
- `python -m unittest discover -s tests`：14 个用例全部通过（约 2–5 秒）。
- `python -m backend status`：33 只持仓 / 43,398 条净值 / 63 指数 / 13 信号，总市值、成本、浮盈亏与重构前完全一致。
- `python -m backend dashboard`：成功生成 `reports/dashboard.html`。
- `python -m backend serve --no-open` 实时模式冒烟：`/api/overview` ok=true、live=true、33 只、2 个平台；`/api/nav?code=006848&days=30` 返回 30 个点；非法任务返回 400。无头浏览器（shot.py）访问 `http://127.0.0.1:8765/`：consoleErrors 0、平台筛选 6 行（天天基金）、页面显示「支付宝 27 / 天天基金 6」与正确 KPI。测试后已停止服务，端口 8765 空闲。
- `cmd /c scripts\daily.bat` 实跑成功退出码 0：净值成功 33 只 / 失败 0 只、估值 63 个指数、检查 0 条新信号（既有幂等）、日报与静态看板刷新、push skipped。
- 处理了一个历史遗留：13:50 启动的旧 `python -m fundmon serve` 进程（旧代码）仍占用 8765，且迁移时带入了旧 `backend/__pycache__/*.cpython-314.pyc`，导致第一次实时接口报 `Holding.__init__() got an unexpected keyword argument 'platform'`。已停止残留进程、清理全部 `__pycache__` 后重启验证通过。

## 5. 已知技术债与风险

| 编号 | 级别 | 摘要 | 状态 |
|---|---|---|---|
| AR-20261224-1 | P1 | 信号动作文案/对象描述在 `backend/report.py` 与 `backend/web.py` 重复，`take_profit_t1` 文案已出现两套 | 已关闭（2026-12-24，`presenters.py`，复查通过） |
| AR-20261224-2 | P1 | `daily` 等任务流水线在 `backend/cli.py` 与 `backend/web.py` 各实现一遍 | 已关闭（2026-12-24，`tasks.py`，复查通过） |
| AR-20261224-3 | P2 | 测试覆盖空白：config 合并/路径、db 幂等细节、notify、fetch 失败重试、CLI 参数 | 待补充 |
| AR-20261224-4 | P2 | `frontend/index.html` 单文件 1,073 行（超 ~1500 行再评估拆分） | 监控 |
| AR-20261224-5 | P2 | 旧命令/路径文档漂移 | 本次重构已清理 |

其他已知限制：蛋卷无历史分位序列；部分长尾指数/NASDAQ 等主动或海外基金无对应估值指数（`tracked_index: null`）；分红导致单位净值台阶可能触发回撤误报；数据源为非官方公开接口，存在改版/限流风险；`funds.yaml` 仍靠手工维护（交易导入尚未实现）。

## 6. 待用户确认事项

1. **大类目标比例是否调整**：合并天天基金后债券、卫星超配，宽基、黄金低配，偏离原目标草案；用户尚未拍板维持原目标或改 `category_targets`。
2. **在途份额确认**：部分天天基金持仓有在途金额（其中一只全部在途、`shares=0`）；确认份额后需更新 `config/funds.yaml` 的 `shares`、`in_transit` 并核对 `cost`。
3. **仓库可见性**：GitHub 仓库当前 public；`funds.yaml`、数据库、报告已本地忽略；是否改 private 由用户决定。

## 7. 隐私红线（每次提交前必查）

- 禁止 `git add -f config/funds.yaml`；提交前 `git status` 确认无 `config/funds.yaml`、`data/*.db`、`logs/`、`reports/`。
- 随仓库提交的 `docs/` 与 `project-memory/` 不得写入个人账户金额、成本、盈亏、平台金额、具体持仓份额/成本；只记录结构、日期、只数、流程与不敏感的汇总状态。个人数字留在本地配置/数据库/日报中。
- 示例、测试、截图不得使用真实持仓金额；如需举例使用占位数字。