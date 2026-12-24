# 技术决策记录（DECISIONS / ADR）

> 记录对整体架构、技术栈、数据口径有长期影响的决定。新决策追加编号；推翻旧决策时保留原记录并标注"已被 Dxxx 取代"。
> 更新日期：2026-12-24

---

## D001 自研轻量本地工具，而不是直接部署现成开源项目

- **状态**：已采纳（2026-12-23）
- **背景**：立项前调研了 ZFundPilot、asset-allocation-management、FundCombination、fund-smart-dca-monitor、valuation-monitor 等 GitHub 项目。功能最全的方案需要 FastAPI + React + Node 构建 + Docker + akshare 等重依赖，而本机 Docker daemon 不可用，且个人只需要 30 余只持仓的规则化提示。
- **决策**：吸收同类项目的设计思路（估值分位驱动定投、配置再平衡、止盈阶梯、状态机规则、低位雷达），用纯 Python 自研轻量版本，放在本地 `E:\fund_platform`。
- **备选**：直接 fork 重型项目并删改；纯 Excel 表格。
- **后果**：依赖极少（仅 PyYAML），能读懂改得动、离线可用；代价是前端与回测等能力需自己逐步补，不追求功能大而全。

## D002 纯 Python 标准库 + SQLite + PyYAML，不引入 Web 框架/ORM/前端构建链

- **状态**：已采纳（2026-12-23）
- **背景**：本地单用户、低频批处理、Windows 环境；需要长期稳定、少依赖漂移。
- **决策**：HTTP 用 `urllib.request`，存储用 `sqlite3`，配置用 PyYAML，前端为原生 HTML/CSS/JS 单页；`pyproject.toml` 仅声明 `PyYAML>=6.0`。
- **备选**：FastAPI + SQLAlchemy + React/Vite；Flask + SQLite。
- **后果**：零外部服务、启动快、部署简单；前端无组件化与类型检查，规模变大后需靠架构审查控制单文件膨胀（见 AR-20261224-4）。

## D003 配置即规则：持仓/目标/阈值放 YAML，代码只实现规则类型

- **状态**：已采纳（2026-12-23）
- **背景**：个人投资规则会频繁调整阈值和定投绑定；把阈值写进代码会导致每次改动都要改代码和测试。
- **决策**：`config/funds.yaml` 管持仓、大类、目标比例、平台显示名；`config/rules.yaml` 管五类规则开关、阈值、`valuation_dca.bindings`；`config/settings.yaml` 管路径、抓取、报告、推送。新增阈值只改 YAML，只有新增"规则类型"才写 Python 规则函数并注册到 `RULE_FUNCS`。
- **后果**：可玩性高、规则透明；配置错误只能在运行时发现，需要文档与配置模板保持同步。

## D004 单页前端由后端同源托管；本地 HTTP 无鉴权

- **状态**：已采纳（2026-12-24，v0.4/v0.5）
- **背景**：用户需要图形化看板且不想每次在终端命令；Node/Docker 已装但 Docker daemon 不可用，且引入构建链维护成本高。
- **决策**：用 Python 标准库 `ThreadingHTTPServer` 托管 `frontend/index.html`，JSON API 与页面同源；只监听 `127.0.0.1:8765`，无鉴权；同时支持把数据内嵌进 HTML 的离线快照（`reports/dashboard.html`）。
- **备选**：Vite/React 前端 + FastAPI；Streamlit/Gradio。
- **后果**：双击 bat 即可用、离线快照可分享给未来的自己看；无响应式组件框架，所有交互手写原生 JS。若未来需要独立前端工程或远程访问，再引入鉴权与 `/api/v1`（见 `API.md` 第 4 节）。

## D005 数据源选择与口径：天天基金正式净值 + 蛋卷指数估值快照

- **状态**：已采纳（2026-12-23）
- **背景**：需要免费公开、稳定可抓取的基金净值与指数 PE/PB 分位数据。
- **决策**：
  - 基金净值：天天基金 `pingzhongdata/{code}.js` 的 `Data_netWorthTrend`（单位净值、`equityReturn` 百分数 ÷100 入库）与 `Data_ACWorthTrend`（累计净值）。
  - 指数估值：蛋卷 `index_eva/dj` 当前快照（PE、PB、`pe_pct`、`pb_pct`、股息率、状态）；接口无历史分位序列，由本项目每日 `update` 自行沉淀。
  - **只使用基金正式净值，不引入盘中估值**；指数估值只代表指数，不代表基金自身，主动型/无对应指数基金保持 `tracked_index: null`，必要时用 `index_proxy: true` 明确标注代理。
- **后果**：免费、无需密钥；数据源是公开非官方接口，存在改版/限流风险，抓取层需保留超时、重试、失败隔离（已实现），分红导致单位净值台阶的回撤误报需人工核对公告。

## D006 真实持仓不入库：`funds.yaml` 忽略、仓库只留置零模板

- **状态**：已采纳（2026-12-23，提交 `3bdfdd7`）
- **背景**：GitHub 仓库公开，持仓份额、成本、平台金额属于个人隐私；早期曾误将真实配置纳入版本控制。
- **决策**：`config/funds.yaml` 加入 `.gitignore`，并从 git 历史中移除；仓库仅保留 `config/funds.example.yaml`（份额/成本/在途置 0 的模板）。运行日志、数据库、报表目录同样忽略。
- **后果**：克隆仓库不能直接运行出真实账户，需要用户自行填配置；AI 在任何提交前必须确认未把 `funds.yaml`、`data/fundmon.db`、`reports/`、日志带入暂存区。

## D007 信号去重 + 冷却期 + 止盈状态机

- **状态**：已采纳（2026-12-23）
- **背景**：每日定时任务会重复运行，且规则是"日频检查"而非"日频交易"；不加约束会重复轰炸同一信号。
- **决策**：
  - `signal` 表 `UNIQUE (date, rule_id, fund_code, action)` + `INSERT OR IGNORE` 保证同日幂等。
  - `rule_state.last_fired` + 各规则 `cooldown_days` 控制跨天触发频率；止盈用 `state.tier` 记录已触发档位，`gain < reset_below` 时重置，档位从低到高依次触发（先 30% 再 50%）。
  - 信号日期默认取持仓基金最新净值日期的最大值，避免周末/节假日生成空日期。
- **后果**：可重复跑 `daily` 不产生重复记录；但修改组合宇宙或规则后重算当日信号时需手工清理 `signal` / `rule_state`（`DATABASE.md` 第 6 节）。

## D008 多平台持仓与在途金额建模（v0.5）

- **状态**：已采纳（2026-12-24，提交 `351263b`）
- **背景**：用户持仓横跨支付宝与天天基金两个平台；天天基金截图含"在途金额"（已扣款未确认份额），且无份额列，需要反推份额并保证市值逐只与来源一致。
- **决策**：
  - `Holding` 增加 `platform`（默认 `alipay`，支持 `tiantian`，显示名由 `platform_labels` 映射）与 `in_transit`（在途金额，默认 0）。
  - 市值公式改为 `shares × 最新净值 + in_transit`；`portfolio_snapshot` 增加 `by_platform` 与 `total_in_transit`；日报/看板/API 按平台展示与筛选。
  - 由截图整理时：`cost = 资产 − 持仓收益`，`shares = (资产 − in_transit) ÷ 最新净值`；若某只资产全部在途则 `shares=0`、市值等于 `in_transit`（本地实际持仓中存在此情况）。
  - 蛋卷估值表无 CAC40 指数，不拿德国 DAX 冒充；6 只天天基金 `tracked_index` 均为 `null`。
- **后果**：在同一总账户视图中可分别查看两平台盈亏与配置；在途确认后最初需手工更新配置（份额与在途），该限制已由 v0.8 交易账本的手工录入部分解决（见 D012），CSV/截图批量导入仍留待后续。

## D009 仓库重构为 backend/frontend 分离 + docs/ + project-memory/ + AGENTS.md

- **状态**：已采纳（2026-12-24）
- **背景**：项目原先 `fundmon/` 同时放 Python 代码和 `web/index.html`，只有一份 `docs/DESIGN.md` 和 README，缺少给后续 AI 的产品/架构/数据库/API/决策/路线图文档与状态交接文件，新会话需要靠历史对话才能接手，且容易发生文档与代码漂移。
- **决策**：
  - 物理分离：Python 后端整体迁入 `backend/` 包（入口 `python -m backend ...`，`fundmon` 控制台脚本仍可用）；前端单页迁至 `frontend/index.html`，由 `backend/web.py` 从仓库根读取；`tests/`、`scripts/`、`config/` 保留在根目录。
  - `docs/` 按职责拆分：`PRODUCT.md`、`ARCHITECTURE.md`、`DATABASE.md`、`API.md`、`DECISIONS.md`、`ROADMAP.md`、`ARCHITECTURE_REVIEW.md`；旧 `docs/DESIGN.md` 内容拆入新文档后删除，避免双份事实来源。
  - 新增 `project-memory/`：`CURRENT_STATE.md`、`TASKS.md`、`CHANGELOG.md`、`HANDOFF.md`，每次任务完成后同步更新。
  - 新增根目录 `AGENTS.md` 作为最高优先级开发规范，并在 `docs/ARCHITECTURE_REVIEW.md` 固化定期架构劣化审查机制。
  - 同步更新 `scripts/*.bat`、`tests/test_core.py`、`pyproject.toml`、`README.md`，跑完测试与看板校验后分阶段提交推送。
- **备选**：只新增文档、不动目录；把前端继续放在 `backend/web/` 内；引入独立后端框架。
- **后果**：目录与概念一一对应，后续 AI 有明确入口；代价是旧命令 `python -m fundmon` 失效（文档/脚本已全部更新），桌面快捷方式与计划任务走的是 `.bat` 路径所以无需重新注册。

## D010 架构审查作为固定流程而非一次性设计

- **状态**：已采纳（2026-12-24）
- **背景**：项目会由不同 AI 会话持续迭代，容易在赶需求时复制代码、混层、留下过时文档。
- **决策**：在 `docs/ARCHITECTURE_REVIEW.md` 定义触发条件（每个独立功能后、每 10 提交、每 14 天）、分层硬约束、审查清单、P0/P1/P2 分级与去向规则、证据采集命令、审查记录表；首次基线审查发现的 2 个 P1（信号展示重复、流水线双实现）登记到 `TASKS.md`，不阻塞当前功能。
- **后果**：架构问题可见、可追踪，不会只停留在对话里；审查记录本身也成为交接材料的一部分。执行程度依赖每次任务后按 `AGENTS.md` 更新记忆文件。

## D011 信号展示与任务编排各收敛为单一事实来源

- **状态**：已采纳（2026-12-24，关闭 AR-20261224-1 / AR-20261224-2）
- **背景**：基线架构审查发现两处典型劣化：`report.py` 与 `web.py` 各自拼接信号动作文案/对象，`take_profit_t1` 已出现两套格式；`cli.py` 的 `cmd_update/check/report/daily` 与 `web.py` 的 `run_task` 各写一遍流水线，日志与消息格式开始分叉。
- **决策**：
  - `backend/presenters.py` 作为信号展示唯一事实来源（`rule_name / action_label / signal_object`），`report.py`、`dashboard.py`、`notify.py` 只调用，不允许再保留本地映射表或行内分支。
  - `backend/tasks.py` 作为任务编排唯一实现（`run_update / run_check / run_report / run_daily / run_task`），返回结构化 dict；`cli.py` 只做参数解析与控制台格式化，Web 层只调用 `run_task`。
  - 原 `web.py` 的看板数据组装、HTML 渲染与静态快照拆到 `backend/dashboard.py`；`web.py` 只保留 `make_handler / serve` 传输层。
  - 补 `TestPresenters`、`TestTasks` 与 report/dashboard 同信号文案一致性测试（测试数 14 → 19）。
- **备选**：只在 `report.py` 保留一份并让 `web.py` import 它（展示层耦合，方向不对）；保留 `cli.cmd_*` 让 `web` 调用 `cli`（CLI 参数解析与 Web 请求生命周期耦合）。
- **后果**：信号文案与流水线各只有一处定义，修改点清晰；代价是 `tasks.run_check` 返回结构由旧 tuple 改为 dict（内部调用方已全部迁移，无外部契约）。

## D012 交易流水作为独立账本叠加在期初持仓上（v0.8）

- **状态**：已采纳（2026-12-24）
- **背景**：用户希望在前端直接记录「今日操作」（加仓、止盈、在途确认、分红、红利再投），保存后自动更新持仓、规则、日报与看板，而不是每次人工口述数据让 AI 手改 `config/funds.yaml`；同时要求正确性优先、不能污染真实库。
- **决策**：
  - 新增 `txn` 表保存不可变流水（撤销采用软删除 `voided=1`），`config/funds.yaml` 作为**期初持仓基线**不被交易直接改写；当前持仓 = 期初持仓 + 有效流水按 `(date, id)` 重放，统一由 `backend/ledger.py` 计算，`calc.portfolio_snapshot` 通过 `effective_holdings(db, cfg)` 获取。
  - 手工表单 MVP：支持 `buy / confirm / sell / dividend / reinvest` 五类；字段为基金、操作类型、日期、金额、份额、确认净值、备注；先做手工录入，CSV/截图批量导入留作下一步。
  - 会计口径：移动加权平均成本；在途先计入成本（`cost` 包含 `in_transit`），确认后从在途转份额且成本不变；卖出只扣已确认份额对应成本；现金分红冲减成本；红利再投只增份额；卖出填了到手金额时计算已实现盈亏。
  - 校验与安全：新增/撤销前都完整重放模拟，任何超卖、在途不足、未知代码、非法日期/数值直接拒绝；插入后自检失败回滚；撤销若导致后续流水失效则拒绝；写操作统一经 `tasks._TASK_LOCK` 串行执行，自动触发 `run_check → run_report → write_dashboard_static`，不自动联网抓净值。
  - 前端实时看板新增「今日操作」表单与最近流水表（含撤销确认）；离线静态快照隐藏录入入口。
- **备选**：让 AI 每次手改 `funds.yaml`（不可追溯、易错、用户明确否决）；直接引入完整记账/交易导入系统（超出当前个人工具复杂度，且 CSV 格式未确认）。
- **后果**：操作可追溯、可撤销、自动联动分析，且保留期初配置作为对账基线；代价是需要用户自己保证录入金额/份额真实准确，`funds.yaml` 与账本并存的期初口径需在文档中持续说明，真实库未回放验证前不写测试流水。