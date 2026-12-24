# 对话交接（HANDOFF）

> 用途：新会话 / 下一个 AI 从这里快速接手，不必回读历史对话。
> 最后更新：2026-12-24
> 交接时仓库状态：v0.8 交易流水 / 今日操作录入（手工 MVP）已完成（提交链：`feat` 代码/测试 → `docs` 文档 → `memory` 记忆，最新提交见 `git log --oneline -5`）；上一版本基线为 v0.7 P1 技术债清理（`2b8f3bf`）。

## 1. 一句话现状

基金哨兵是本地 Python 3.13 + SQLite + 单页原生前端的个人基金监控工具，已支持 33 只多平台持仓（支付宝 + 天天基金，含在途金额）、五类规则、日报、低位指数雷达与本地 Web 看板；v0.7 关闭两项 P1 技术债（信号展示与任务编排各收敛为单一事实来源）；v0.8 新增交易账本 `backend/ledger.py`、`txn` 表、交易 API 与看板「今日操作」表单，支持加仓/在途确认/止盈/现金分红/红利再投与撤销，保存后自动重算持仓并刷新规则/日报/看板；交易批量导入仍是下一步。

## 2. 接手必读（按顺序）

1. `AGENTS.md` —— 开发规范与文档地图（最高优先级）。
2. `project-memory/CURRENT_STATE.md` —— 当前状态、数据规模、命令、已知债务。
3. `project-memory/TASKS.md` —— 当前待办与待用户确认事项。
4. 与任务相关的 `docs/`：架构看 `ARCHITECTURE.md`，表结构看 `DATABASE.md`，接口/命令看 `API.md`，决策背景看 `DECISIONS.md`，排期看 `ROADMAP.md`，架构审查看 `ARCHITECTURE_REVIEW.md`。

## 3. 本轮完成了什么（v0.8 交易流水 / 今日操作录入，2026-12-24）

- **账本**：新增 `backend/ledger.py`（`KINDS / KIND_LABELS / LedgerError / HoldingState`、`replay`、`effective_holdings`、`add_transaction`、`list_transactions`、`void_transaction`）。`config/funds.yaml` 保持期初持仓基线不被直接改写；有效持仓 = 期初 + 有效流水按 `(date, id)` 重放；移动加权平均成本，在途先计成本后转份额，卖出按均价扣减并计算已实现盈亏，现金分红冲减成本，红利再投只增份额；撤销软删除，若导致后续流水失效则拒绝。
- **存储**：`backend/db.py` 新增 `txn` 表与索引、`insert_txn / txns / void_txn / remove_txn`。
- **快照与报告**：`calc.portfolio_snapshot` 通过 `effective_holdings` 取持仓，`total_ret` 仅在 `total_cost > 0` 时计算；`report.py` 新增「二、最近操作记录」（最近 10 笔）并顺延章节；`dashboard.py` 总览新增 `transactions`（最近 30 条）。
- **任务与 HTTP**：`tasks.apply_transaction / void_transaction` 统一 `_TASK_LOCK`，写入/撤销后自动 `run_check → run_report → write_dashboard_static`（不联网抓净值）；`web.py` 新增 `GET /api/transactions?limit=`、`POST /api/transactions`、`DELETE /api/transactions/<id>` 与 `_read_json` 校验（业务错误 400）。
- **前端**：`frontend/index.html` 实时模式主列顶部新增「今日操作」表单（基金/操作类型/日期/金额/份额/确认净值/备注 + 动态当前份额/在途提示 + 前端校验 + 保存并更新分析）与「最近操作记录」表（在途标记、已实现盈亏、撤销确认弹窗）；保存/撤销后 `refreshLive()` 自动刷新；净值走势刷新保留当前选中基金；KPI 标签「累计净投入」改为「持仓成本」；离线快照隐藏录入与任务按钮。
- **测试**：`tests/test_core.py` 新增 `TestLedger` 3 个 + `TestWeb.test_transaction_http_flow` 1 个，总用例 19 → 23；覆盖五类操作、非法输入、撤销级联、HTTP 全流程与日报/看板联动。
- **文档与记忆**：`docs/DECISIONS.md` 新增 D012；同步 `PRODUCT / ARCHITECTURE / DATABASE / API / ROADMAP / ARCHITECTURE_REVIEW / README` 与 `project-memory/` 四件套。提交历史（本轮）：`feat` 代码/测试 → `docs` → `memory`（哈希见 `git log`）。

### v0.7 已完成（背景，保留备查）

- 新增 `backend/presenters.py`：`RULE_NAMES / ACTION_LABELS / rule_name / action_label / signal_object` 成为信号展示唯一事实来源；`report.py`、`dashboard.py`、`notify.py` 共用，删除旧的重复映射与行内分支；`take_profit_t*` 统一 `分批止盈（第 N 档）`，大类对象统一 `名称（大类）`。
- 新增 `backend/tasks.py`：`run_update / run_check / run_report / run_daily / run_task`、`TASKS`、`_TASK_LOCK` 成为任务编排唯一实现；删除 `cli.py` 的 `cmd_update/check/report/daily` 与 `web.py` 的 `run_task` 副本；CLI 与 Web 共用 `run_daily`，`run_log(daily)` detail 统一 `signals=… report=… push=…`。
- 新增 `backend/dashboard.py`：从 `web.py` 拆出 `build_dashboard_data / render_dashboard / write_dashboard_static` 与前端路径常量；`web.py` 只保留 `make_handler / serve` 传输层。
- `tests/test_core.py`：原 `TestWeb` 改为从 `backend.dashboard` 导入；新增 `TestPresenters`（2）、`TestTasks`（2）、`TestWeb.test_signal_presentation_consistent_between_report_and_dashboard`（1），共 19 个用例。
- 文档与记忆：`docs/ARCHITECTURE_REVIEW.md` 追加复查记录并关闭 AR-20261224-1/2；同步 `ARCHITECTURE.md`、`API.md`、`DATABASE.md`、`DECISIONS.md`（新增 D011）、`ROADMAP.md`、`README.md` 与 `project-memory/` 四件套。
- 提交历史（本轮）：`bca5291`（代码与测试）→ 本 memory/文档同步提交（见 `git log -1`）；上一轮 v0.6 为 `29430cc → e473e3a → e744448 → e9d6632 → 1561771`。

### v0.6 已完成（背景，保留备查）

- 目录迁移：`fundmon/` → `backend/`（入口 `python -m backend`）；`fundmon/web/index.html` → `frontend/index.html`。旧 `fundmon/` 与 `backend/web/` 目录已不存在。
- 同步修改：`scripts/daily.bat`、`scripts/start_dashboard.bat`、`tests/test_core.py` import、`pyproject.toml`、`README.md`。
- 删除 `docs/DESIGN.md`，拆分为 `PRODUCT / ARCHITECTURE / DATABASE / API / DECISIONS / ROADMAP` 六份，并新增 `ARCHITECTURE_REVIEW.md`；写入根目录 `AGENTS.md`；建立 `project-memory/` 四件套；完成首次基线架构审查（2 项 P1、3 项 P2）。

## 4. 已验证（2026-12-24 全部通过）

- `python -m unittest discover -s tests -v`：23 个用例全部通过（离线，约 3–4 秒）；新增交易账本 3 个、HTTP 交易流程 1 个。
- 临时隔离库（workspace `tmp_ui_v08`，`--root` 启动 `serve --no-open --port 8765`）+ `shot.py` 无头浏览器端到端：
  - 买入确认 120 元/100 份 → 市值 293.20；在途加仓 100 元 → 393.20；撤销两笔回到 184.20；超卖 999 份报错不写库；
  - 在途确认 50 元按净值 1.0 估算 50 份、现金分红 10 元（份额/净值禁用）、红利再投 5 份、逐笔撤销均正常；`consoleErrors: 0`。
  - 离线快照：交易卡片与任务按钮 `display:none`、静态提示可见、`consoleErrors: 0`；真实库 `data/fundmon.db` 未写入测试流水；临时目录已删除、8765 空闲（清理了上一轮遗留的旧 `python -m backend serve` PID 19904）。
- 上一轮 v0.7：19 个用例、`check/report/dashboard` 与 `serve` 冒烟均通过；33 只 / 43,398 条净值 / 63 指数 / 13 信号基线未被本轮改动（`txn` 表初始 0 条，期初持仓仍来自 `funds.yaml`）。

> 踩坑：
> 1. 迁移时旧 `__pycache__` 与旧 `python -m fundmon serve` 进程曾导致接口报旧字段缺失；本轮又发现**上一轮遗留的旧 `python -m backend serve`（PID 19904）仍占着 8765**，因 Windows `SO_REUSEADDR` 新旧进程可同时绑定，请求被旧进程接走（首页是新代码的静态文件，但 `/api/overview` 不含 `transactions`、`/api/transactions` 404）。以后启动看板验证前先查 `Get-CimInstance Win32_Process -Filter "Name='python.exe'"` 与 `Get-NetTCPConnection -LocalPort 8765`，先清理旧服务；验证结束确认端口空闲。
> 2. `shot.py` CLI 的 `--eval` 测试脚本在远端 URL 下最多等待约 10 秒；多步端到端脚本拆成两个 eval 文件、或单次控制在 3–4 秒内。`Start-Process` 子进程在部分工具调用间隔可能被回收，验证时把“启动服务 → 跑 shot → finally 停止服务”放在同一条 PowerShell 命令里最稳。
> 3. 账本预校验候选流水 id 必须用 `max(现有 id)+1`，不能用 0，否则同日会排到已有流水前面；卖出容差用 1e-6 防止 `100.0001 > 100` 被当作全卖。

## 5. 下一步建议（按优先级）

1. **先让用户试用 v0.8**：真实交易由用户自己在实时看板「今日操作」录入；不要向真实库写测试数据，也不要替用户猜在途确认份额。可在下次会话询问用户真实使用反馈（字段是否顺手、是否需要编辑/删除更多类型）。
2. **P2 技术债**（详见 `TASKS.md`）：
   - AR-20261224-3：补 config/db/notify/fetch 异常/CLI 的离线单测（交易账本/HTTP 已覆盖）；
   - AR-20261224-4：`frontend/index.html` 1,442 行接近 1,500 行阈值，下次加独立页面或大改前先评估拆分并记录 ADR；
   - 评估轻量分层自检脚本（`docs/ARCHITECTURE.md` vs 实际 import）。
3. **向用户确认**（不要擅自改用户配置）：
   - `category_targets` 是否调整（合并天天基金后债券/卫星超配、宽基/黄金低配）；
   - 在途持仓确认份额（用户可用新表单录入，仍需本人核对确认单）；
   - 公开仓库是否要改为 private。
4. 之后按 `ROADMAP.md`：v0.8 后续交易明细批量导入（CSV/结构化文件 → 预览 → 确认，脱敏流水回放对账）→ v0.9 回测与自建分位 → v0.10 预算分配器/报表增强。

## 6. 关键路径与运行方式

```powershell
Set-Location E:\fund_platform
python -m unittest discover -s tests -v
python -m backend status
python -m backend update      # 抓净值 + 估值，约 40 秒，需外网
python -m backend check
python -m backend report
python -m backend dashboard
python -m backend serve       # http://127.0.0.1:8765/
```

- 真实持仓：`E:\fund_platform\config\funds.yaml`（已忽略，绝不提交）；模板 `config/funds.example.yaml`。
- 本地数据：`data/fundmon.db`；日志：`logs/`；日报/看板：`reports/`（均忽略）。
- 计划任务：`FundSentinel` 每天 21:20 → `E:\fund_platform\scripts\daily.bat` → `python -m backend daily`。
- 桌面快捷方式：`基金哨兵看板.lnk` → `scripts/start_dashboard.bat` → `python -m backend serve`。
- GitHub：`https://github.com/An-meng01/fund-sentinel`（public，main）。`gh` CLI 不可用，`git push` 可直接用 Windows 凭据。

## 7. 环境与踩坑记录（Windows）

- 当前环境为本地 Windows，Shell 用 **PowerShell**（Bash 工具不可用）。PowerShell 里避免多行 `python -c "..."`（会触发 ScriptBlock 错误），用 here-string 写临时 `.py` 再执行。
- `.bat` 中注释只用 ASCII；设置 `set PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`；`register_task.ps1` 需要 UTF-8 BOM（Windows PowerShell 5.1）。
- 无头校验脚本：`C:\Users\zengyue\AppData\Local\Doubao\User Data\Profile 2\.doubao\agent_mode\workspace\.skills\html\scripts\shot.py`，CLI 用法 `python shot.py <src> [out.png] --eval "<js>"`（或 `--eval-file <file>`）；本机 `python playwright` 未安装，只能走 CLI 模式；可传 URL 或本地 HTML。
- 实时验证必须用临时隔离 root：`python -m backend --root <临时目录> serve --no-open --port 8765`，临时目录需含 `config/settings.yaml`（database 指向临时 `data/test.db`）、`funds.yaml`、`rules.yaml`，可用 `tests.test_core.make_env` 生成再 seed `upsert_nav` / `upsert_index_eva`；绝不对真实 root 发 POST/DELETE 交易。验证前清理旧 8765 进程，验证后停止服务并确认端口空闲。
- 本地 `docker` CLI 存在但 daemon 不可用（npipe 不存在），项目运行时也不需要它。
- 修改组合宇宙（增删持仓）后重算当日信号：旧 `signal`/`rule_state` 会使冷却期阻止新结论，需按 `DATABASE.md` 第 6 节清理后重跑 `check`（注意影响范围）。
- 隐私红线：`config/funds.yaml`、`data/*.db`、`logs/`、`reports/` 绝不提交；`docs/` 与 `project-memory/` 里不写个人金额/份额；提交前必看 `git status`。
- 每个改进完成后提交并推送（用户明确要求）；commit message 用中文 `feat/test/docs/fix/refactor` 前缀。

## 8. 与用户的沟通约定

- 用户是武汉大学计算机学院学生，希望从基础学投资、规则透明；涉及投资建议要区分事实/推测，不保证收益。
- 用户强调：没有明确指令不要创建/写入文件；本轮是用户明确要求建立该架构，所以已落盘。
- 用户要求“每过一次改进就要提交仓库”。
- 不连接支付宝/天天基金账户，不自动交易；本项目只读公开数据，所有买卖由用户手动操作并自行在前端「今日操作」录入，系统不自动抓净值或自动改 `funds.yaml`。
- 隐私红线：`config/funds.yaml`、`data/*.db`（含 `txn` 交易流水）、`logs/`、`reports/` 绝不提交或写入文档/记忆。
- 回答用中文，重要数字注明数据日期与来源；需要用户拍板的事项先问清楚再改配置。